"""LLM battle loop: battle state -> short summary -> model JSON orders -> battle_bridge.

    python -m ai_agent.battle_ai.run_battle --agent claude --model haiku --launch battle_bridge/specs/romans_vs_vandals.json

Each round: optionally slow/pause the battle, summarise battle_state.json, ask the model
(one persistent TurnSession), validate orders (orders.py), send them, restore speed, wait.
Stops when the Battle Results event arrives, the round limit is hit, or Attila exits.
Log: battle_bridge/runtime/battle_ai_log.jsonl (one line per round).
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from ai_agent.battle_ai.orders import SIEGE_ACTIONS, to_commands, visible_to  # noqa: E402
from ai_agent.faction_ai.planner import TurnSession, extract_json_object  # noqa: E402
from battle_bridge import client  # noqa: E402

RT = client.RUNTIME_DIR
LOG_PATH = RT / "battle_ai_log.jsonl"

SYSTEM_PROMPT = (
    "You command one army in a real-time Total War: ATTILA battle. "
    "Each round you get the battlefield and reply with ONLY a JSON object of orders."
)

RULES = """Coordinates: metres, map centre (0,0), x = left/right, z = north/south. Your army started near z={own_z}, the enemy near z={enemy_z}.
Reply with ONLY this JSON (no prose):
{{"orders":[{{"units":["{ex1}","{ex2}"] or "all","action":"move","x":0,"z":0,"run":true}}, ...],"note":"one-line plan"}}
Actions: move(x,z,run) | attack(target=visible enemy id,run) | attack_location(x,z) | halt | withdraw |
 fire_at_will(on) | rotate(degrees) | formation(formation in single_line, double_line_land, column, crescent, skirmish, simplex_acies, triplex_acies)
 | breach_gate(target) | assault_wall(target) (sieges only, see below).
Fog of war: you only see enemy units your troops can see; attack needs a visible target. If you see no enemy,
scout: send fast cavalry in different directions (the enemy may have moved anywhere on the map).
Only order units that need a new order; units keep their last order. Max 16 orders. Use only ids listed below."""
SIEGE_RULES = """Siege: breach_gate(units=[one crew id of YOUR ram], target=gate index) drives the ram to the gate
and keeps hitting it; assault_wall(units=[one ladder or tower crew id], target=wall index) takes the engine to the wall.
The game picks the attack point itself and refuses units that are not clearly an engine's crew. Send infantry
through a gate only after it shows health 0."""
# Alliance 1 deploys at z=-250, alliance 2 at z=+250 (battle_builder layout).
START_Z = {1: -250, 2: 250}


def _short_type(t: str | None) -> str:
    t = t or "?"
    for p in ("att_rom_", "att_ger_", "att_nor_", "att_merc_", "att_"):
        if t.startswith(p):
            return t[len(p):]
    return t


def _role(u: dict[str, Any]) -> str:
    if u.get("cav"):
        return "cav"
    if u.get("art"):
        return "art"
    return "missile" if (u.get("ammo") or 0) > 0 else "inf"


def _status(u: dict[str, Any]) -> str:
    flags = [label for key, label in (("routing", "ROUTING"), ("shattered", "SHATTERED"),
                                      ("under_missile", "under_fire")) if u.get(key)]
    flags.append("moving" if u.get("moving") else "idle" if u.get("idle") else "engaged")
    return ",".join(flags)


def update_last_seen(state: dict[str, Any], own_alliance: int, memory: dict[str, dict[str, Any]]) -> None:
    """Remember where each enemy unit was last visible (what a player would remember)."""
    for u in client.units(state):
        if u["id"].startswith(f"{own_alliance}."):
            continue
        if visible_to(u, own_alliance) and (u.get("men") or 0) > 0:
            memory[u["id"]] = {"x": u["pos"]["x"], "z": u["pos"]["z"], "tick": state.get("tick"),
                               "type": _short_type(u.get("type"))}


def summarize(state: dict[str, Any], own_alliance: int = 1,
              last_seen: dict[str, dict[str, Any]] | None = None, own_army: int | None = None) -> str:
    lines = [f"Battle tick {state.get('tick')} s, phase {state.get('phase')}."]
    for a in state.get("alliances", []):
        own = a.get("index") == own_alliance
        side = "OUR" if own else "ENEMY"
        units = [u for r in a.get("armies", []) for u in r.get("units", [])]
        alive = [u for u in units if (u.get("men") or 0) > 0]
        if own:
            if own_army is not None:  # other armies of our alliance are friends, not ours to command
                prefix = f"{own_alliance}.{own_army}."
                friends = [u for u in alive if not u["id"].startswith(prefix)]
                units = [u for u in units if u["id"].startswith(prefix)]
                alive = [u for u in alive if u["id"].startswith(prefix)]
                if friends:
                    lines.append("ALLIED units (not yours to command): " + ", ".join(
                        f"{u['id']} {_short_type(u.get('type'))} at ({u['pos']['x']:.0f},{u['pos']['z']:.0f})"
                        for u in friends))
            men = sum(u.get("men") or 0 for u in units)
            start = sum(u.get("men_start") or 0 for u in units)
            lines.append(f"{side} units ({len(alive)} alive, {men:.0f}/{start:.0f} men):")
        else:
            # Fog of war: only enemy units our side can see are described.
            seen = [u for u in alive if visible_to(u, own_alliance)]
            lines.append(f"{side} units visible to us ({len(seen)} of {len(alive)} still fighting or fleeing):")
            hidden_ids = {u["id"] for u in alive} - {u["id"] for u in seen}
            hidden = [(i, m) for i, m in (last_seen or {}).items() if i in hidden_ids]
            if hidden:
                lines.append("  not visible now, last seen:")
                for i, m in hidden:
                    lines.append(f"  {i} {m['type']} at ({m['x']:.0f},{m['z']:.0f}) {state.get('tick', 0) - (m['tick'] or 0):.0f}s ago")
            alive = seen
        for u in alive:
            p = u.get("pos") or {}
            ammo = f" ammo={u['ammo']:.0f}" if (u.get("ammo") or 0) > 0 else ""
            lines.append(
                f"  {u['id']} {_short_type(u.get('type'))} [{_role(u)}] men={u.get('men'):.0f}/{u.get('men_start'):.0f}"
                f" pos=({p.get('x', 0):.0f},{p.get('z', 0):.0f}) facing={u.get('bearing') or 0:.0f}{ammo} {_status(u)}"
            )
    return "\n".join(lines)


def siege_summary(state: dict[str, Any], own_alliance: int, desk: Any = None, max_walls: int = 8) -> str:
    """Gates (all) and the walls nearest our siege engines; empty outside sieges."""
    vehicles = state.get("vehicles") or []
    forts = [b for b in state.get("buildings") or [] if b.get("pos")]
    if not vehicles or not forts:
        return ""
    def near(b: dict[str, Any]) -> float:
        return min(math.hypot(b["pos"]["x"] - v["pos"]["x"], b["pos"]["z"] - v["pos"]["z"]) for v in vehicles)
    gates = [b for b in forts if "gate" in b["name"]]
    walls = sorted((b for b in forts if "gate" not in b["name"] and "straight" in b["name"]), key=near)[:max_walls]
    fmt = lambda b: f"{int(b['i'])} {b['name']} health={b.get('health') or 0:.2f} at ({b['pos']['x']:.0f},{b['pos']['z']:.0f})"
    lines = ["Siege engines (positions only): " + ", ".join(f"({v['pos']['x']:.0f},{v['pos']['z']:.0f})" for v in vehicles),
             "Gates: " + "; ".join(fmt(b) for b in gates), "Walls nearest the engines: " + "; ".join(fmt(b) for b in walls)]
    if desk is not None:
        lines += ["Siege tasks: " + "; ".join(desk.status())] if desk.status() else []
    return "\n".join(lines)


def _nearest_pairs(state: dict[str, Any], own_alliance: int = 1) -> str:
    own = [u for u in client.units(state, own_alliance) if (u.get("men") or 0) > 0]
    own_ids = {u["id"] for u in own}
    enemies = [u for u in client.units(state) if u["id"] not in own_ids and (u.get("men") or 0) > 0
               and visible_to(u, own_alliance)]
    out = []
    for u in own:
        if not enemies:
            break
        e = min(enemies, key=lambda e: math.hypot(u["pos"]["x"] - e["pos"]["x"], u["pos"]["z"] - e["pos"]["z"]))
        d = math.hypot(u["pos"]["x"] - e["pos"]["x"], u["pos"]["z"] - e["pos"]["z"])
        out.append(f"{u['id']}->{e['id']} {d:.0f}m")
    return "Nearest enemy: " + ", ".join(out) if out else ""


def build_prompt(state: dict[str, Any], round_no: int, last_note: str | None, last_result: str | None,
                 own_alliance: int = 1, last_seen: dict[str, dict[str, Any]] | None = None,
                 own_army: int | None = None, desk: Any = None) -> str:
    parts = []
    siege = siege_summary(state, own_alliance, desk)
    if round_no == 1 and siege:
        parts.append(SIEGE_RULES)
    if round_no == 1:
        enemy = 2 if own_alliance == 1 else 1
        army = own_army or 1
        parts.append(RULES.format(ex1=f"{own_alliance}.{army}.1", ex2=f"{own_alliance}.{army}.2",
                                  own_z=START_Z.get(own_alliance, 0), enemy_z=START_Z.get(enemy, 0)))
    parts.append(summarize(state, own_alliance, last_seen, own_army))
    if siege:
        parts.append(siege)
    near = _nearest_pairs(state, own_alliance)
    if near:
        parts.append(near)
    if last_note:
        parts.append(f"Your plan last round: {last_note}")
    if last_result:
        parts.append(f"Last round execution: {last_result}")
    parts.append(f"Round {round_no}: reply with the JSON orders.")
    return "\n\n".join(parts)





def run_loop(session: TurnSession, *, interval_s: float, max_rounds: int, think_speed: float | None,
             proc: subprocess.Popen | None = None, own_alliance: int = 1, own_army: int | None = None,
             log_path: Path | None = None, stop: Any = None, label: str = "") -> dict[str, Any]:
    log_path = log_path or LOG_PATH
    enemy_alliance = 2 if own_alliance == 1 else 1
    last_note = last_result = None
    rounds = 0
    last_seen: dict[str, dict[str, Any]] = {}
    desk = None
    for round_no in range(1, max_rounds + 1):
        if proc is not None and proc.poll() is not None:
            return {"stop": "attila_exited", "rounds": rounds}
        state = client.wait_state()
        if state is None:
            return {"stop": "no_state", "rounds": rounds}
        if client.decided(state):  # one side broke or has nobody standing: end it now
            return {"stop": "battle_over", "rounds": rounds, "battle_end": client.finish_battle()}
        if think_speed is not None:
            client.send("speed", f"{think_speed:g}", runtime_dir=RT)
        t0 = time.monotonic()
        if stop is not None and stop.is_set():
            return {"stop": "stopped", "rounds": rounds}
        update_last_seen(state, own_alliance, last_seen)
        prompt = build_prompt(state, round_no, last_note, last_result, own_alliance, last_seen, own_army, desk)
        rec: dict[str, Any] = {"round": round_no, "tick": state.get("tick"), "prompt_chars": len(prompt)}
        try:
            res = session.ask_parsed(prompt, extract_json_object)
            reply = res["parsed"]
            rec["raw_reply"] = res["raw_reply"][:2000]
        except Exception as exc:  # model failure: keep the battle going on last orders
            reply = {"orders": []}
            rec["model_error"] = f"{type(exc).__name__}: {exc}"
        rec["model_s"] = round(time.monotonic() - t0, 1)
        commands, rejected = to_commands(reply, state, own_alliance=own_alliance, enemy_alliance=enemy_alliance,
                                         own_army=own_army)
        sent = []
        for cmd in commands:
            if cmd[0] in SIEGE_ACTIONS:  # Python drives the engine; nothing raw reaches the game
                if desk is None:
                    from battle_bridge.siege import SiegeDesk

                    desk = SiegeDesk(own_alliance, lambda *a: client.send(*a, runtime_dir=RT),
                                     lambda: client.read_state(RT))
                r = desk.request(cmd[0], cmd[1], int(cmd[2]))
            else:
                r = client.send(*cmd, runtime_dir=RT)
            sent.append({"cmd": " ".join(cmd), "ok": r.get("ok"), "detail": r.get("detail")})
        if think_speed is not None:
            client.send("speed", "1", runtime_dir=RT)
        rec.update({"sent": sent, "rejected": rejected, "note": reply.get("note") if isinstance(reply, dict) else None,
                    "usage": session.last_usage})
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
        print(json.dumps(({"side": label} if label else {}) | {k: rec[k] for k in ("round", "tick", "model_s", "note") if k in rec}
                         | {"sent": len(sent), "rejected": len(rejected)}), flush=True)
        last_note = rec.get("note")
        ok_count = sum(1 for s in sent if s["ok"])
        last_result = f"{ok_count}/{len(sent)} orders accepted by the game"
        if rejected:
            last_result += "; rejected: " + "; ".join(str(r["reason"]) for r in rejected[:5])
        rounds = round_no
        time.sleep(interval_s)
    return {"stop": "max_rounds", "rounds": rounds}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--agent", default="claude", choices=["claude", "codex", "agy", "ollama"])
    ap.add_argument("--model", default=None)
    ap.add_argument("--thinking", default=None)
    ap.add_argument("--timeout", type=float, default=90.0)
    ap.add_argument("--interval", type=float, default=10.0, help="seconds of battle between rounds")
    ap.add_argument("--max-rounds", type=int, default=40)
    ap.add_argument("--side", type=int, default=1, choices=[1, 2], help="alliance to command (1 = player side, 2 = AI side)")
    ap.add_argument("--army", type=int, default=None, help="command only this army of the alliance (e.g. 2 = an ally)")
    ap.add_argument("--think-speed", type=float, default=0.1,
                    help="battle speed while the model thinks (0.1..1; lower freezes the bridge timer, live-verified)")
    ap.add_argument("--launch", metavar="SPEC", default=None, help="launch this battle spec first")
    ap.add_argument("--keep-open", action="store_true")
    args = ap.parse_args()

    battle = None
    if args.launch:
        from battle_bridge import launch_battle as lb

        battle = lb.start(lb.battle_xml(args.launch))
        print(json.dumps({"pid": battle.proc.pid, **battle.ready}), flush=True)
    try:
        if battle is not None and battle.ready.get("status") != "ready":
            return 1  # the finally still stops Attila and checks the protected files
        print(json.dumps({"start_battle": client.start_battle()}), flush=True)
        LOG_PATH.unlink(missing_ok=True)
        with TurnSession(agent=args.agent, model=args.model, thinking=args.thinking, timeout=args.timeout,
                         system_prompt=SYSTEM_PROMPT, steps_budget=args.max_rounds + 2) as session:
            result = run_loop(session, interval_s=args.interval, max_rounds=args.max_rounds,
                              think_speed=None if args.think_speed >= 1 else args.think_speed,
                              proc=battle.proc if battle else None, own_alliance=args.side, own_army=args.army)
        print(json.dumps({"result": result, "standing": client.standing(client.read_state(RT) or {})}), flush=True)
    finally:
        if battle is not None and not args.keep_open:
            from battle_bridge import launch_battle as lb

            print(json.dumps({"protected": lb.stop(battle)}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
