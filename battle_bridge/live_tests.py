"""Live tests of battle control, every step verified from game readback (battle_state.json / results).

    python battle_bridge/live_tests.py <suite> [<suite> ...]
    suites: orders ai_free controls combat siege ravenna siege_artillery naval options campaign campaign_siege

Each suite launches Attila itself (shared launch_battle.launched: Attila is always stopped and the
protected files checked), prints one JSON line per step and writes runtime/<suite>_report.json.
Run suites one at a time; never start a second run while one is still tearing down.
"""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from battle_bridge import client  # noqa: E402
from battle_bridge import launch_battle as lb  # noqa: E402
from battle_bridge.battle_builder import build_battle_xml, load_spec  # noqa: E402
from battle_bridge.packs import shipped_battle_xml  # noqa: E402

RT = client.RUNTIME_DIR
SPECS = REPO / "battle_bridge" / "specs"
MK1212_MODS = REPO / "campaign_data" / "iberia_smoke" / "used_mods.mk1212.txt"
report: list[dict[str, Any]] = []


# ---------- helpers ----------
def step(name: str, fn: Callable[[], dict[str, Any]]) -> None:
    t0 = time.monotonic()
    try:
        rec = fn()
    except Exception as exc:  # record and go on with the next step
        rec = {"verified": False, "error": f"{type(exc).__name__}: {exc}"}
    rec = {"step": name, **rec, "secs": round(time.monotonic() - t0, 1)}
    report.append(rec)
    print(json.dumps(rec)[:2500], flush=True)


def send(*args: Any) -> dict[str, Any]:
    res = client.send(*args, wait_s=6.0)
    if not res.get("ok"):
        raise RuntimeError(f"{args}: {res}")
    return res


def state() -> dict[str, Any]:
    s = client.wait_state()
    if not s:
        raise RuntimeError("no battle_state.json")
    return s


def unit(s: dict[str, Any], uid: str) -> dict[str, Any]:
    return next(u for u in client.units(s) if u["id"] == uid)


def dist(a: dict[str, Any], b: dict[str, Any]) -> float:
    pa, pb = a.get("pos", a), b.get("pos", b)
    return math.hypot(pa["x"] - pb["x"], pa["z"] - pb["z"])


def wait_ticks(n: int) -> dict[str, Any]:
    start = state()["tick"]
    deadline = time.monotonic() + n * 3 + 10
    while time.monotonic() < deadline and state()["tick"] < start + n:
        time.sleep(0.3)
    return state()


def m_per_s(uid: str, secs: float) -> float:
    s0, t0 = state(), time.monotonic()
    time.sleep(secs)
    return dist(unit(s0, uid), unit(state(), uid)) / (time.monotonic() - t0)


def walk_speed(uid: str, dz: float) -> float:
    u = unit(state(), uid)
    send("move", uid, f'{u["pos"]["x"]:.0f}', f'{u["pos"]["z"] + dz:.0f}', "0")
    time.sleep(3)
    v = m_per_s(uid, 6)
    send("halt", uid)
    time.sleep(2)
    return v


def alive(s: dict[str, Any], alliance: int, army: int | None = None) -> list[dict[str, Any]]:
    return [u for u in client.units(s, alliance) if (u.get("men") or 0) > 0
            and (army is None or u["id"].startswith(f"{alliance}.{army}."))]


def nearest_enemy(s: dict[str, Any], uid: str, visible: bool = True) -> dict[str, Any]:
    me = unit(s, uid)
    mine = int(uid.split(".")[0])
    foes = [u for u in alive(s, 2 if mine == 1 else 1) if not u.get("routing")]
    seen = [u for u in foes if mine in [int(a) for a in (u.get("seen_by") or [])]]
    return min((seen if visible and seen else foes), key=lambda e: dist(me, e))


def moved(s0: dict[str, Any], s1: dict[str, Any], ids: list[str]) -> dict[str, float]:
    return {i: round(dist(unit(s0, i), unit(s1, i)), 1) for i in ids}


def bring_enemy_close(target_z: float = -60, within: float = 220) -> float:
    """March the whole enemy army (script control) towards our line, then hold it there."""
    send("move", "2.1.*", "0", f"{target_z:.0f}", "1")
    deadline, d = time.monotonic() + 150, 1e9
    while time.monotonic() < deadline and d > within:
        time.sleep(3)
        s = state()
        d = min(dist(a, b) for a in alive(s, 1) for b in alive(s, 2))
    send("halt", "2.1.*")
    return d


def run_suite(name: str, xml: str, steps: list[tuple[str, Callable[[], dict[str, Any]]]], **launch_kw: Any) -> None:
    report.clear()
    print(json.dumps({"suite": name}), flush=True)
    try:
        with lb.launched(xml, **launch_kw):
            for step_name, fn in steps:
                step(step_name, fn)
    finally:
        (RT / f"{name}_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")


def spec_xml(name: str, **overrides: Any) -> str:
    spec = load_spec(SPECS / name)
    spec.update(overrides)
    return build_battle_xml(spec)


# ---------- suite: orders ----------
def t_walk_vs_run() -> dict[str, Any]:
    s0 = state()
    for uid, run in (("1.1.2", "0"), ("1.1.3", "1")):
        u = unit(s0, uid)
        send("move", uid, f'{u["pos"]["x"]:.0f}', f'{u["pos"]["z"] + 150:.0f}', run)
    s1 = wait_ticks(6)
    walk, run = dist(unit(s0, "1.1.2"), unit(s1, "1.1.2")), dist(unit(s0, "1.1.3"), unit(s1, "1.1.3"))
    return {"walk_m": round(walk, 1), "run_m": round(run, 1), "verified": walk > 3 and run > walk * 1.3}


def t_halt() -> dict[str, Any]:
    send("halt", "1.1.3")
    s1 = wait_ticks(2)
    s2 = wait_ticks(3)
    d = dist(unit(s1, "1.1.3"), unit(s2, "1.1.3"))
    return {"moved_after_halt_m": round(d, 1), "verified": d < 2}


def _turn(fn: Callable[[], Any], target: float | None) -> dict[str, Any]:
    b0 = unit(state(), "1.1.4")["bearing"]
    fn()
    b1 = unit(wait_ticks(10), "1.1.4")["bearing"]
    turned = abs((b1 - b0 + 180) % 360 - 180)
    off = abs((b1 - target + 180) % 360 - 180) if target is not None else None
    return {"bearing": [b0, b1], "turned": round(turned, 1), "off_target": off and round(off, 1),
            "verified": turned > 30 if target is None else off < 25}


def t_rotate() -> dict[str, Any]:
    return _turn(lambda: send("rotate", "1.1.4", "90", "0"), None)


def t_face() -> dict[str, Any]:
    return _turn(lambda: client.face("1.1.4", 180), 180)


def t_exact_formations() -> dict[str, Any]:
    ids = [u["id"] for u in alive(state(), 1, 1)]
    out = {}
    for shape in ("line", "column", "wedge"):
        slots = client.formation_slots(len(ids), shape, 0, -120, 0)
        client.form(ids, shape, 0, -120, 0, run=True)
        time.sleep(8)
        deadline = time.monotonic() + 90  # measure once everyone has arrived (stopped moving)
        while True:
            by_id = {u["id"]: u for u in client.units(state(), 1)}
            if time.monotonic() >= deadline or not any(by_id[i].get("moving") for i in ids):
                break
            time.sleep(2)
        errors = [round(dist(by_id[i], {"x": x, "z": z}), 1) for i, (x, z) in zip(ids, slots)]
        out[shape] = {"max_error_m": max(errors), "errors": errors}
    return {"shapes": out, "verified": all(v["max_error_m"] < 15 for v in out.values())}


def _spread(s: dict[str, Any], ids: list[str]) -> dict[str, float]:
    xs, zs = [unit(s, i)["pos"]["x"] for i in ids], [unit(s, i)["pos"]["z"] for i in ids]
    return {"x": round(max(xs) - min(xs), 1), "z": round(max(zs) - min(zs), 1)}


def t_engine_formations() -> dict[str, Any]:
    """Engine group formation keys: does the shape actually change? (column = narrow in x)."""
    ids = [u["id"] for u in alive(state(), 1, 1)]
    out = {}
    for key, z in (("single_line", -200), ("column", -60)):
        send("formation", "1.1.*", key)
        send("move", "1.1.*", "0", str(z), "1")
        time.sleep(25)
        out[key] = _spread(state(), ids)
    return {"spread": out, "verified": out["column"]["x"] < out["single_line"]["x"] * 0.5,
            "note": "verified = the engine formation key changes the group's shape"}


def t_speeds() -> dict[str, Any]:
    u = unit(state(), "1.1.2")
    send("move", "1.1.2", f'{u["pos"]["x"]:.0f}', f'{u["pos"]["z"] - 250:.0f}', "0")
    time.sleep(3)
    normal = m_per_s("1.1.2", 5)
    send("speed", "0.25")
    time.sleep(1.5)
    slow = m_per_s("1.1.2", 6)
    send("speed", "0.1")
    time.sleep(1.5)
    t0 = state()["tick"]
    crawl = m_per_s("1.1.2", 6)
    ticks = state()["tick"] - t0
    send("speed", "1")
    refused = not client.send("speed", "0").get("ok")
    return {"m_s": {"1": round(normal, 2), "0.25": round(slow, 2), "0.1": round(crawl, 2)}, "ticks_at_0.1_in_6s": ticks,
            "speed0_refused": refused, "verified": slow < normal * 0.5 and crawl < normal * 0.3 and ticks >= 4 and refused}


def t_release_shared() -> dict[str, Any]:
    send("formation", "1.1.*", "single_line")
    send("halt", "1.1.5")
    detail = send("release", "1.1.5")["detail"]
    n = int(re.search(r"\((\d+) controllers\)", detail).group(1))
    return {"detail": detail, "verified": n >= 2}


ORDERS = [("walk_vs_run", t_walk_vs_run), ("halt", t_halt), ("rotate", t_rotate), ("face_place", t_face),
          ("exact_formations_line_column_wedge", t_exact_formations), ("engine_formation_shape", t_engine_formations),
          ("speeds_0.25_0.1_refuse_0", t_speeds), ("release_shared_controllers", t_release_shared)]


# ---------- suite: ai_free (taking armies away from the native AI) ----------
def t_ai_baseline() -> dict[str, Any]:
    """Without any orders: does the native AI move the ally and the enemy? Does anything move ours?"""
    s0 = state()
    time.sleep(40)
    s1 = state()
    groups = {"player_1.1": [u["id"] for u in alive(s0, 1, 1)], "ally_1.2": [u["id"] for u in alive(s0, 1, 2)],
              "enemy_2.1": [u["id"] for u in alive(s0, 2, 1)]}
    m = {g: max(moved(s0, s1, ids).values()) for g, ids in groups.items()}
    return {"max_moved_m_in_40s": m, "verified": m["enemy_2.1"] > 20 or m["ally_1.2"] > 20,
            "note": "verified = the native AI is active on the AI armies (needed to prove the next step)"}


def _ai_movement(verb: str, seconds: int) -> dict[str, float]:
    for army in ("1.2.*", "2.1.*"):
        send(verb, army)
    start = wait_ticks(3) if verb == "halt" else state()
    time.sleep(seconds)
    return moved(start, state(), [u["id"] for u in alive(start, 1, 2) + alive(start, 2, 1)])


def t_ai_suppressed() -> dict[str, Any]:
    m = _ai_movement("halt", 60)
    return {"max_moved_m_in_60s": max(m.values()), "moved": m, "verified": max(m.values()) < 5}


def t_ai_released() -> dict[str, Any]:
    m = _ai_movement("release", 40)
    return {"max_moved_m_in_40s": max(m.values()), "verified": max(m.values()) > 20,
            "note": "verified = the native AI takes the armies back after release"}


def t_ai_partial() -> dict[str, Any]:
    """Control half of the enemy army: only the ordered half obeys, the rest stays with the AI."""
    s = state()
    enemy = [u["id"] for u in alive(s, 2, 1)]
    held = enemy[: len(enemy) // 2]
    send("halt", "+".join(held))
    s0 = wait_ticks(2)
    time.sleep(40)
    s1 = state()
    m = moved(s0, s1, enemy)
    held_max = max(m[i] for i in held)
    free_max = max(m[i] for i in enemy if i not in held)
    return {"held_max_m": held_max, "free_max_m": free_max, "verified": held_max < 5 and free_max > 20}


AI_FREE = [("baseline_ai_moves_ai_armies", t_ai_baseline), ("control_stops_ai", t_ai_suppressed),
           ("release_gives_back", t_ai_released), ("partial_control", t_ai_partial)]


# ---------- suite: controls ----------
def t_deploy_teleport() -> dict[str, Any]:
    s0 = state()
    targets = {"1.1.3": (-200, -300, 0), "1.2.1": (250, -300, 0), "2.1.2": (0, 300, 180)}
    for uid, (x, z, deg) in targets.items():
        send("teleport", uid, x, z, deg)
    s1 = wait_ticks(2)
    off = {uid: round(math.hypot(unit(s1, uid)["pos"]["x"] - x, unit(s1, uid)["pos"]["z"] - z), 1)
           for uid, (x, z, _) in targets.items()}
    phase = s0.get("phase")
    started = client.start_battle()
    return {"phase_before": phase, "off_target_m": off, "start_battle": started, "phase_after": state().get("phase"),
            "verified": phase == "Deployment" and max(off.values()) < 10 and state().get("phase") == "Deployed"}


def t_formation_abilities() -> dict[str, Any]:
    out = {}
    for uid, key, dz in (("1.1.3", "form_testudo_defensive", 120), ("1.1.4", "form_diamond", 150)):
        before = walk_speed(uid, dz)
        send("ability", uid, key)
        time.sleep(4)
        out[uid] = {"ability": key, "walk_m_s": [round(before, 2), round(walk_speed(uid, dz), 2)]}
    return {"results": out, "verified": all(r["walk_m_s"][1] < r["walk_m_s"][0] * 0.8 for r in out.values())}


def _rout(uid: str) -> bool:
    send("morale", uid, "rout")
    t0 = time.monotonic()
    while time.monotonic() - t0 < 20 and not unit(state(), uid).get("routing"):
        time.sleep(1)
    return bool(unit(state(), uid).get("routing"))


def _routing_after(uid: str, secs: float) -> float | None:
    """Seconds until the unit stops routing, None if still routing after secs."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < secs:
        if not unit(state(), uid).get("routing"):
            return round(time.monotonic() - t0, 1)
        time.sleep(1)
    return None


def t_morale_control() -> dict[str, Any]:
    """morale rout forces a rout; morale default does not end it (live); does fearless?"""
    routed = _rout("1.2.2")
    send("morale", "1.2.2", "default")
    after_default = _routing_after("1.2.2", 20)
    send("morale", "1.2.2", "fearless")
    after_fearless = _routing_after("1.2.2", 40)
    send("morale", "1.2.2", "default")
    return {"routed": routed, "stopped_after_default_s": after_default, "stopped_after_fearless_s": after_fearless,
            "verified": routed and after_fearless is not None}


def t_general_rally() -> dict[str, Any]:
    """The general's rally ability, used right next to a routing unit, vs a routing unit without it."""
    key = (send("can_ability", "1.1.1", "com_rally+att_gen_rally_03")["detail"].removeprefix("can:").split("+")[0]
           or "com_rally")
    control_routed, rallied_routed = _rout("1.2.1"), _rout("1.1.3")
    send("morale", "1.2.1", "default")
    send("morale", "1.1.3", "default")
    u = unit(state(), "1.1.3")
    send("teleport", "1.1.1", f'{u["pos"]["x"] + 15:.0f}', f'{u["pos"]["z"]:.0f}', "0", "30")
    time.sleep(2)
    send("ability", "1.1.1", key)
    rallied, control = _routing_after("1.1.3", 45), _routing_after("1.2.1", 5)
    return {"ability": key, "routed": [rallied_routed, control_routed], "rallied_unit_stopped_after_s": rallied,
            "control_unit_stopped_after_s": control, "verified": rallied_routed and rallied is not None and control is None}


def t_shot_types() -> dict[str, Any]:
    out = {f"{u}:{k}": client.send("shot", u, k).get("ok") for u, k in
           (("1.1.2", "small_arm_flaming"), ("1.1.2", "small_arm_default"), ("1.1.2", "bogus_shot_type"))}
    return {"accepted": out, "verified": out["1.1.2:small_arm_flaming"] and not out["1.1.2:bogus_shot_type"],
            "note": "engine validates the type; it exposes no readback of the active one"}


def _ground_shot(uid: str, dz: float) -> dict[str, Any]:
    send("fire_at_will", uid, "0")
    u = unit(state(), uid)
    ammo0 = u["ammo"]
    send("attack_location", uid, f'{u["pos"]["x"]:.0f}', f'{u["pos"]["z"] + dz:.0f}', "0")
    deadline, ammo = time.monotonic() + 45, ammo0
    while time.monotonic() < deadline and ammo >= ammo0:
        time.sleep(3)
        ammo = unit(state(), uid)["ammo"]
    send("halt", uid)
    return {"unit": uid, "ammo": [ammo0, ammo], "verified": ammo < ammo0}


def t_ground_attacks() -> dict[str, Any]:
    archers, artillery = _ground_shot("1.1.2", 110), _ground_shot("1.2.3", 180)
    return {"archers": archers, "artillery": artillery, "verified": archers["verified"] and artillery["verified"]}


def t_run_toggle() -> dict[str, Any]:
    u = unit(state(), "1.1.4")
    send("move", "1.1.4", f'{u["pos"]["x"] - 300:.0f}', f'{u["pos"]["z"]:.0f}', "0")
    time.sleep(3)
    walk = m_per_s("1.1.4", 5)
    send("run", "1.1.4", "1")
    time.sleep(2)
    run = m_per_s("1.1.4", 5)
    send("halt", "1.1.4")
    return {"m_s": [round(walk, 2), round(run, 2)], "verified": run > walk * 1.4}


def t_melee_mode() -> dict[str, Any]:
    d = bring_enemy_close()
    send("fire_at_will", "1.1.2", "0")
    send("melee", "1.1.2", "1")
    deadline = time.monotonic() + 60  # attack needs a target the archers' side can see
    while time.monotonic() < deadline and not any(1 in [int(a) for a in (e.get("seen_by") or [])] for e in alive(state(), 2)):
        e = alive(state(), 2)[0]
        send("move", "1.1.2", f'{e["pos"]["x"]:.0f}', f'{e["pos"]["z"]:.0f}', "1")
        time.sleep(5)
    s0 = state()
    tgt = nearest_enemy(s0, "1.1.2")
    send("attack", "1.1.2", tgt["id"], "1")
    best, deadline = dist(unit(s0, "1.1.2"), tgt), time.monotonic() + 60
    while time.monotonic() < deadline and best > 12:
        time.sleep(3)
        s = state()
        best = min(best, dist(unit(s, "1.1.2"), unit(s, tgt["id"])))
    send("melee", "1.1.2", "0")
    return {"enemy_brought_to_m": round(d, 1), "closest_m": round(best, 1), "verified": best < 15,
            "note": "without melee mode archers stand off at ~150 m (live)"}


CONTROLS = [("deployment_placement_own_ally_enemy", t_deploy_teleport), ("formation_abilities", t_formation_abilities),
            ("morale_rout_fearless", t_morale_control), ("general_rally", t_general_rally), ("shot_types", t_shot_types),
            ("ground_attacks", t_ground_attacks), ("run_toggle", t_run_toggle), ("melee_mode", t_melee_mode)]


# ---------- suite: combat ----------
def t_ranged_and_charge() -> dict[str, Any]:
    d = bring_enemy_close()
    s0 = state()
    tgt = nearest_enemy(s0, "1.1.5")
    ammo0, kills0 = unit(s0, "1.1.5")["ammo"], unit(s0, "1.1.6")["kills"]
    send("fire_at_will", "1.1.5", "1")
    send("attack", "1.1.5", tgt["id"], "1")
    send("attack", "1.1.6", nearest_enemy(s0, "1.1.6")["id"], "1")
    time.sleep(40)
    s1 = state()
    send("fire_at_will", "1.1.5", "0")
    send("halt", "1.1.5")
    a1 = unit(wait_ticks(3), "1.1.5")["ammo"]
    a2 = unit(wait_ticks(8), "1.1.5")["ammo"]
    return {"enemy_brought_to_m": round(d, 1), "archer_ammo": [ammo0, unit(s1, "1.1.5")["ammo"]],
            "cavalry_kills": [kills0, unit(s1, "1.1.6")["kills"]], "ammo_after_hold": [a1, a2],
            "verified": unit(s1, "1.1.5")["ammo"] < ammo0 and unit(s1, "1.1.6")["kills"] > kills0 and a2 == a1}


def t_withdraw() -> dict[str, Any]:
    s0 = state()
    send("withdraw", "1.1.6")
    d = dist(unit(s0, "1.1.6"), unit(wait_ticks(10), "1.1.6"))
    return {"moved_m": round(d, 1), "verified": d > 10}


def t_fight_to_end() -> dict[str, Any]:
    """Both armies attack until one breaks. The first time one of our units routs *naturally*, the
    general teleports beside it and uses its rally ability (a script-forced rout ignores rally)."""
    rally: dict[str, Any] = {}
    rallier = next((u["id"] for u in alive(state(), 1)
                    if "com_rally" in client.send("can_ability", u["id"], "com_rally").get("detail", "")), None)
    deadline = time.monotonic() + 480
    while time.monotonic() < deadline:
        s = state()
        if client.decided(s):
            break
        routing = [u for u in alive(s, 1) if u.get("routing") and u["id"] != rallier]
        if rallier and routing and not rally and not unit(s, rallier).get("routing"):
            r = routing[0]
            others = {u["id"] for u in routing[1:]}
            client.send("teleport", rallier, f'{r["pos"]["x"] + 15:.0f}', f'{r["pos"]["z"]:.0f}', "0", "30")
            time.sleep(2)
            rally = {"unit": r["id"], "general": rallier, "ability": client.send("ability", rallier, "com_rally").get("ok"),
                     "stopped_after_s": _routing_after(r["id"], 25),
                     "other_routers_still_routing": [u["id"] for u in client.units(state(), 1)
                                                     if u["id"] in others and u.get("routing")]}
        for side, lead_army in ((1, "1.1.*"), (2, "2.1.*")):
            lead = next((u["id"] for u in alive(s, side) if not u.get("routing")), None)
            if lead:
                client.send("attack", lead_army, nearest_enemy(s, lead)["id"], "1")
        time.sleep(12)
    end = client.finish_battle()
    return {"battle_end": end, "natural_rout_rally": rally or ("no general with com_rally" if not rallier else "no natural rout of ours"),
            "verified": bool(end and end.get("winner")), "results_click": client.record("_results_click")}


COMBAT = [("ranged_charge_fire_hold", t_ranged_and_charge), ("withdraw", t_withdraw), ("fight_to_end_winner", t_fight_to_end)]


# ---------- suite: siege ----------
ATT, DEF = 2, 1
SIEGE_SPEC = "ravenna_enemy_assault.json"


def _fort(s: dict[str, Any], kind: str, near: dict[str, float]) -> dict[str, Any]:
    cands = [b for b in s.get("buildings", []) if kind in b["name"] and (b.get("health") or 0) > 0 and b.get("pos")]
    return min(cands, key=lambda b: dist(b["pos"], near))


def t_siege_inventory() -> dict[str, Any]:
    send("halt", f"{ATT}.1.*")
    send("fire_at_will", f"{ATT}.1.*", 0)
    s = state()
    b = s.get("buildings", [])
    return {"forts": len(b), "names": sorted({x["name"] for x in b})[:12], "health": sorted({x.get("health") for x in b})[:5],
            "vehicles": s.get("vehicles"), "verified": bool(b) and len(s.get("vehicles") or []) >= 3}


def t_artillery_wall() -> dict[str, Any]:
    s = state()
    art = next(u for u in alive(s, ATT) if u.get("art"))
    wall = _fort(s, "roman_fort_straight", art["pos"])
    d = dist(art["pos"], wall["pos"])
    if d > 250:  # attack orders don't bring artillery into range
        f = (d - 230) / d
        send("move", art["id"], f'{art["pos"]["x"] + (wall["pos"]["x"] - art["pos"]["x"]) * f:.0f}',
             f'{art["pos"]["z"] + (wall["pos"]["z"] - art["pos"]["z"]) * f:.0f}', "1")
        deadline = time.monotonic() + 150
        while time.monotonic() < deadline and dist(unit(state(), art["id"]), wall["pos"]) > 260:
            time.sleep(4)
    send("attack_building", art["id"], wall["i"], "0")
    h0, h1, deadline = wall["health"], wall["health"], time.monotonic() + 120
    while time.monotonic() < deadline and h1 >= h0:
        time.sleep(5)
        h1 = next(b for b in state()["buildings"] if b["i"] == wall["i"])["health"]
    return {"artillery": art["id"], "wall": wall["i"], "health": [h0, h1], "verified": h1 < h0}


def _vehicle(s: dict[str, Any], i: int) -> dict[str, Any]:
    return next(x for x in s["vehicles"] if int(x["i"]) == i)


def _gate_health(s, gate, ram, previous, hits):
    """Measure ram distance only when gate health actually falls."""
    current = next(b["health"] for b in s["buildings"] if b["i"] == gate["i"])
    if current < previous:
        hits.append({"tick": s["tick"], "drop": round(previous - current, 3),
                     "distance": round(dist(_vehicle(s, ram), gate["anchor"]), 2)})
    return current


def t_defender_control() -> dict[str, Any]:
    s0 = state()
    ds = alive(s0, DEF)
    cx, cz = sum(u["pos"]["x"] for u in ds) / len(ds), sum(u["pos"]["z"] for u in ds) / len(ds)
    mover = max(ds, key=lambda u: math.hypot(u["pos"]["x"] - cx, u["pos"]["z"] - cz))
    target = (cx + 40, cz) if dist(mover, {"x": cx, "z": cz}) < 20 else (cx, cz)
    send("move", mover["id"], f"{target[0]:.0f}", f"{target[1]:.0f}", "1")
    d = dist(mover, unit(wait_ticks(8), mover["id"]))
    return {"unit": mover["id"], "moved_m": round(d, 1), "verified": d > 5}


def suite_siege_artillery() -> None:
    """Keep artillery out of the ram damage test."""
    spec = load_spec(SPECS / SIEGE_SPEC)
    spec["alliances"][1]["units"].append({"type": "att_nor_onager_large", "x": -650, "z": -520, "angle": 0.79})
    run_suite("siege_artillery", build_battle_xml(spec),
              [("inventory", t_siege_inventory), ("defender_control", t_defender_control),
               ("artillery_vs_wall", t_artillery_wall)], ready_timeout=240)


# ---------- suite: naval ----------
def t_naval_move() -> dict[str, Any]:
    u0 = alive(state(), 1)[0]
    send("move", u0["id"], f'{u0["pos"]["x"]:.0f}', f'{u0["pos"]["z"] + 200:.0f}', "1")
    d = dist(u0, unit(wait_ticks(15), u0["id"]))
    return {"unit": u0["id"], "type": u0["type"], "moved_m": round(d, 1), "verified": d > 20}


def t_naval_combat() -> dict[str, Any]:
    """Enemy fleet left to its own AI; our whole fleet attacks the nearest ship it can see."""
    deadline, s = time.monotonic() + 150, state()
    while time.monotonic() < deadline:  # wait for contact (AI fleets close in)
        s = state()
        if any(1 in [int(a) for a in (u.get("seen_by") or [])] for u in alive(s, 2)):
            break
        time.sleep(5)
    s0 = state()
    lead = alive(s0, 1)[0]["id"]
    tgt = nearest_enemy(s0, lead)
    send("fire_at_will", "1.1.*", "1")
    send("attack", "1.1.*", tgt["id"], "1")
    ammo0 = sum(u.get("ammo") or 0 for u in alive(s0, 1))
    men0 = sum(u.get("men") or 0 for u in alive(s0, 2))
    kills0 = sum(u.get("kills") or 0 for u in alive(s0, 1))
    time.sleep(60)
    s1 = state()
    ammo1 = sum(u.get("ammo") or 0 for u in alive(s1, 1))
    kills1 = sum(u.get("kills") or 0 for u in client.units(s1, 1))
    return {"target": tgt["id"], "start_dist_m": round(dist(unit(s0, lead), tgt), 1), "fleet_ammo": [ammo0, ammo1],
            "fleet_kills": [kills0, kills1], "enemy_men": [men0, sum(u.get("men") or 0 for u in alive(s1, 2))],
            "verified": kills1 > kills0 or ammo1 < ammo0}


NAVAL = [("naval_move", t_naval_move), ("naval_combat", t_naval_combat)]


# ---------- suite: options (battle creation) ----------
def option_battles() -> list[tuple[str, str, dict[str, Any]]]:
    base = load_spec(SPECS / "quick_skirmish.json")
    siege = load_spec(SPECS / SIEGE_SPEC)
    tile = {key: siege[key] for key in ("map", "tile_map_position", "tile_upgrades", "sea_surface")}
    out = [
        ("map_catalaunian_plains", build_battle_xml({**base, "map": "terrain/battles/catalaunian_plains/"}), {}),
        ("map_adrianople_night_winter_snow", build_battle_xml({**base, "map": "terrain/battles/adrianople/",
                                                               "time_of_day": "night", "season": "Winter",
                                                               "precipitation": "snow", "duration": 600}), {}),
        ("campaign_tile_land_battle", build_battle_xml({**base, **tile}), {}),
        ("custom_siege_spec", build_battle_xml(siege), {}),
        ("custom_naval_spec", spec_xml("custom_naval.json"), {}),
        ("mk1212_units", spec_xml("mk1212_skirmish.json"), {"mods": MK1212_MODS}),
    ]
    return out


def suite_options() -> None:
    report.clear()
    for name, xml, kw in option_battles():
        def check(n: str = name) -> dict[str, Any]:
            s = state()
            return {"phase": s.get("phase"), "remaining_conflict_time": s.get("remaining_conflict_time"),
                    "units": {a["index"]: [u["type"] for r in a["armies"] for u in r["units"]] for a in s["alliances"]},
                    "forts": len(s.get("buildings") or []), "vehicles": len(s.get("vehicles") or []),
                    "verified": all(alive(s, a) for a in (1, 2))}
        try:
            with lb.launched(xml, **kw):
                step(name, check)
        except Exception as exc:
            report.append({"step": name, "verified": False, "error": str(exc)})
            print(json.dumps(report[-1]), flush=True)
        time.sleep(3)
    (RT / "options_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")


# ---------- campaign sessions (shared by the campaign suites) ----------
@contextmanager
def campaign_session(save: str, mods: Path | None, fight_button: str = "button_set_attack/button_attack"):
    """Disposable save copy + battle bridge + campaign hook (it clicks fight_button on the pre-battle
    popup), Continue into the copy, yield (campaign_state, action). Attila is closed, the hook and the
    copy removed and the protected files checked on the way out. mods None = vanilla (empty list)."""
    from game_controler.start_game_continue import launch_continue as lc
    from state_writer import write as sw

    game_root, save_dir = lc.detect_game_root(), lc.default_save_dir()
    test_save = save_dir / "LLM_BATTLE_CAMPAIGN_TEST.save"
    if lc.is_attila_running():
        raise SystemExit("Attila.exe is already running; close it first")
    if test_save.exists():
        raise SystemExit(f"Refusing to overwrite {test_save}")
    backup = RT / "backup"
    lb.backup_protected(game_root, backup)
    pid = None
    try:
        shutil.copy2(save_dir / save, test_save)
        if mods:                                          # both restored by verify_or_restore below
            shutil.copy2(mods, game_root / "used_mods.txt")
        else:
            (game_root / "used_mods.txt").write_text("", encoding="utf-8")
        lb.install_battle(game_root, "<battle/>")
        lb.install_campaign_hook(game_root)
        lb.reset_runtime()
        (RT / "campaign_hook.txt").unlink(missing_ok=True)
        (RT / "campaign_fight.txt").write_text(fight_button + "\n", encoding="utf-8")
        pid = lc.start_game_continue(game_root=game_root, save_name=test_save.name, allow_empty_mods=not mods,
                                     wait=False, clear_stale_command=True)["pid"]
        time.sleep(60)  # the launcher's own readiness check allows only 20 s per state read
        camp, deadline = None, time.monotonic() + 300
        while camp is None and time.monotonic() < deadline and not client.record("_loaded"):
            try:        # a save made with the pre-battle popup open goes straight into the battle
                camp = lc.read_campaign_state(full=True, timeout_s=20)
            except Exception:  # noqa: BLE001 - not ready yet
                time.sleep(5)

        def action(actions: list[dict[str, Any]]) -> dict[str, Any]:
            cmd = sw.build_command(actions, turn_phase="immediate")
            sw.write_command(cmd)
            return sw.wait_for_result(cmd["command_id"], timeout_s=60)

        yield camp, action      # camp None: the save opened straight into a battle (bridge _loaded)
    finally:
        if pid and lc.is_attila_running():
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)  # ours: checked above
            time.sleep(5)
        lb.uninstall_campaign_hook(game_root)
        test_save.unlink(missing_ok=True)
        print(json.dumps({"protected": lb.verify_or_restore(game_root, backup)}), flush=True)


def wait_campaign_battle(timeout_s: float = 240) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline and not client.record("_loaded"):
        time.sleep(2)
    return bool(client.record("_loaded"))


# ---------- suite: campaign (a real campaign battle, fought under bridge control) ----------
def suite_campaign(save: str = "AI_ARMY_IN_OPEN.save", mods: Path | None = MK1212_MODS) -> None:
    """Attack with the campaign bridge, fight, back to the map.
    The save needs a player army within reach of an enemy army (Attila's campaign API can't teleport)."""
    from game_controler.start_game_continue import launch_continue as lc

    report.clear()
    (RT / "results_click.txt").unlink(missing_ok=True)
    try:
        with campaign_session(save, mods) as (camp, campaign_action):
            (RT / "results_click.txt").write_text("button_dismiss_results\n", encoding="utf-8")

            def generals(fac: dict[str, Any]) -> list[dict[str, Any]]:
                forces = {f["force_cqi"]: f for f in fac.get("forces", [])}
                return [c for c in fac["characters"] if c.get("is_general") and not c.get("is_colonel")
                        and (forces.get(c.get("force_cqi")) or {}).get("is_army") and not forces[c["force_cqi"]].get("is_navy")
                        and len(forces[c["force_cqi"]].get("units") or []) >= 4]

            me = camp["player_faction"]
            facs = {f["key"]: f for f in camp["factions"]}
            d, ch, ech, enemy = min(((math.hypot(c["x"] - e["x"], c["y"] - e["y"]), c, e, fk)
                                     for c in generals(facs[me]) for fk, f in facs.items() if fk != me and "rebel" not in fk
                                     for e in generals(f)), key=lambda t: t[0])
            step("campaign_pick_fight", lambda: {"faction": me, "general": ch["cqi"], "enemy": enemy, "enemy_general": ech["cqi"],
                                                 "distance": round(d, 1), "verified": d < 30})
            if enemy not in facs[me].get("at_war_with", []):
                campaign_action([{"type": "force_declare_war", "faction_key": me, "target_faction_key": enemy}])
            campaign_action([{"type": "attack", "faction_key": me, "character_cqi": ch["cqi"], "target_character_cqi": ech["cqi"],
                              "target_faction_key": enemy, "queued": False, "enable_movement": True}])
            step("bridge_in_campaign_battle", lambda: {"loaded": wait_campaign_battle(), "verified": bool(client.record("_loaded"))})

            def armies_and_reinforcements() -> dict[str, Any]:
                s = state()
                return {"phase": s.get("phase"),
                        "armies": [(a["index"], r["index"], len(r["units"]), len(r.get("reinforcements") or []))
                                   for a in s["alliances"] for r in a["armies"]],
                        "reinforcements": [x for a in s["alliances"] for r in a["armies"] for x in r.get("reinforcements") or []],
                        "verified": True}
            step("armies_and_reinforcements", armies_and_reinforcements)
            step("start_battle", lambda: {"steps": client.start_battle(), "phase": state().get("phase"),
                                          "verified": state().get("phase") == "Deployed"})

            def try_reinforce() -> dict[str, Any]:
                s = state()
                ids = [x["id"] for a in s["alliances"] for r in a["armies"] for x in r.get("reinforcements") or []]
                if not ids:
                    armies = [(a["index"], r["index"], len(r["units"])) for a in s["alliances"] for r in a["armies"]]
                    return {"verified": False, "armies": armies, "note": "no reinforcement units reported in this battle"}
                before = len(client.units(s))
                res = [client.send("reinforce", i) for i in ids]
                time.sleep(20)
                return {"sent": [r.get("ok") for r in res], "units": [before, len(client.units(state()))],
                        "verified": len(client.units(state())) > before}
            step("reinforcements", try_reinforce)

            def move_one() -> dict[str, Any]:
                own = int(state().get("local_alliance") or 1)
                u = alive(state(), own)[0]
                send("move", u["id"], f'{u["pos"]["x"] + 60:.0f}', f'{u["pos"]["z"]:.0f}', "1")
                dd = dist(u, unit(wait_ticks(10), u["id"]))
                return {"unit": u["id"], "moved_m": round(dd, 1), "verified": dd > 10}
            step("move_unit", move_one)

            def fight() -> dict[str, Any]:
                own = int(state().get("local_alliance") or 1)
                deadline2 = time.monotonic() + 300
                while time.monotonic() < deadline2 and not client.decided(state()):
                    s = state()
                    lead = next((u["id"] for u in alive(s, own) if not u.get("routing")), None)
                    if lead:
                        client.send("attack", f"{own}.1.*", nearest_enemy(s, lead)["id"], "1")
                    time.sleep(12)
                end = client.finish_battle()
                time.sleep(20)
                after = lc.read_campaign_state(full=False, timeout_s=120)
                return {"battle_end": end, "back_on_map": {"turn": after.get("turn"), "pending_battle": after.get("pending_battle")},
                        "verified": bool(end) and after.get("turn") is not None}
            step("fight_end_back_to_map", fight)
    finally:
        (RT / "campaign_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")


# ---------- suite: campaign_siege (script drives the ram and ladders in a real campaign assault) ----------
def suite_campaign_siege(save: str = "Aksum siege.save", mods: Path | None = None) -> None:
    """A save with the player's army besieging a walled city, siege equipment built (vanilla
    "Aksum siege.save": Aksum at Alexandria). initiate_siege_assault, the hook clicks the fight button,
    then the script alone orders the crews. Hand-played (18 Dec): ONE walking attack_building on the gate
    from ~200 m drove the ram to the gate and it broke it in 0.08 steps; attack_building on the wall
    took the ladders to the wall. Crews stand on their engines (0 m)."""
    report.clear()
    try:
        with campaign_session(save, mods, fight_button=FIGHT_BUTTON) as (camp, campaign_action):
            if camp is None:
                step("battle_open_on_load", lambda: {"loaded": wait_campaign_battle(), "verified": True})
            else:
                start_assault(camp, campaign_action)
            if not client.record("_loaded"):
                step("pre_battle_ui", lambda: {"hook": (RT / "campaign_hook.txt").read_text(encoding="utf-8")[-3000:]
                                               if (RT / "campaign_hook.txt").exists() else None, "verified": False})
                return
            initial = state()  # crew positions coincide with equipment only before Deployed
            step("start_battle", lambda: {"steps": client.start_battle(), "phase": state().get("phase"),
                                          "verified": state().get("phase") == "Deployed"})
            step("siege_engines_by_script", lambda: t_campaign_engines(initial))
    finally:
        (RT / "campaign_siege_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")


def start_assault(camp: dict[str, Any], campaign_action: Callable[[list[dict[str, Any]]], dict[str, Any]]) -> None:
    me = camp["player_faction"]
    fac = next(f for f in camp["factions"] if f["key"] == me)
    besieged = {r["key"] for r in camp["regions"] if r.get("under_siege")}
    gens = [c for c in fac["characters"] if c.get("is_general") and c.get("force_cqi")]
    ch = next((c for c in gens if c.get("region") in besieged), gens[0])
    step("campaign_siege_pick", lambda: {"faction": me, "general": ch["cqi"], "region": ch.get("region"),
                                         "besieged": sorted(besieged), "verified": ch.get("region") in besieged})
    res = campaign_action([{"type": "initiate_siege_assault", "faction_key": me, "character_cqi": ch["cqi"]}])
    step("initiate_assault", lambda: {"result": [(a.get("ok"), a.get("detail") or a.get("message"))
                                                 for a in res.get("actions", [])],
                                      "loaded": wait_campaign_battle(), "verified": bool(client.record("_loaded"))})


FIGHT_BUTTON = "button_set_siege/button_attack\nbutton_set_attack/button_attack"  # first visible one is clicked


def alexandria_crews(initial: dict[str, Any]) -> dict[int, str]:
    """Bind before end_phase. After deployment nearby infantry can be closer than the crew."""
    infantry = [u for u in client.units(initial, 1) if u.get("inf")]
    crews = {}
    for v in initial.get("vehicles", []):
        matches = [u["id"] for u in infantry if dist(u, v) < 0.5]
        if len(matches) == 1:
            crews[int(v["i"])] = matches[0]
    # Vehicles have no type field. Refuse to guess roles on another layout.
    if crews != {i: f"1.1.{13-i}" for i in range(1, 7)}:
        raise ValueError(f"expected Aksum siege.save pre-deployment crews, got {crews}")
    return crews


def wall_contact(crew: dict[str, Any], wall: dict[str, Any]) -> bool:
    """Alexandria: parapet y=9.14. Unit centre can project to terrain even on the wall."""
    officer = crew.get("officer")
    return bool(officer and dist(officer, wall) < 15 and abs(officer["y"] - 9.14) < 0.05)


def ram_breach(health: float, hits: list[dict[str, Any]], ammo_ok: bool, *, hit_size: float = 0.08) -> bool:
    return (ammo_ok and health == 0 and sum(abs(h["drop"] - hit_size) < 0.002 for h in hits) >= 3
            and all(h["distance"] <= 10 for h in hits))


def t_campaign_engines(initial: dict[str, Any]) -> dict[str, Any]:
    """Alexandria fixture only. Measure damage at the ram and actual officer ascent."""
    crews = alexandria_crews(initial)
    walls = {3: 2267, 6: 2276, 5: 2268, 4: 2275}
    buildings = {int(b["i"]): b for b in initial["buildings"]}
    gate = buildings[10]
    if "gateway" not in gate["name"] or any("wall_straight" not in buildings[i]["name"] for i in walls.values()):
        raise ValueError("unexpected Alexandria fort layout")
    mine = client.units(initial, 1)
    if any(u["art"] for u in mine):
        raise ValueError("artillery would confound gate damage")
    roster = {u["id"]: u["type"] for u in mine}
    ammo = {u["id"]: u["ammo"] / u["men"] for u in mine if u["men"]}
    send("fire_at_will", "+".join(uid for uid, amount in ammo.items() if amount), "0")
    send("attack_building", crews[2], 10, 0, 2)
    for i, target in walls.items():
        send("attack_building", crews[i], target, 0, 1)

    hits, contacts = [], {}
    health = gate["health"]
    ammo_ok = True
    deadline = time.monotonic() + 420
    while time.monotonic() < deadline:
        s = state()
        units = {u["id"]: u for u in client.units(s, 1)}
        if {uid: u["type"] for uid, u in units.items()} != roster:
            raise RuntimeError("attacker slots changed, cannot safely attribute siege results")
        vehicles = {int(v["i"]): v for v in s.get("vehicles", [])}
        if health > 0:
            # Casualties remove their own ammunition.
            ammo_ok &= all(u["ammo"] == ammo.get(uid, 0) * u["men"] for uid, u in units.items())
            health = _gate_health(s, gate, 2, health, hits)
        for i, target in walls.items():
            crew = units.get(crews[i])
            if crew and i in vehicles and dist(vehicles[i], buildings[target]) < 12 and wall_contact(crew, buildings[target]):
                contacts.setdefault(crews[i], {"tick": s["tick"], "wall": target, "officer": crew["officer"]})
        if (health == 0 and contacts) or s["phase"] == "Complete":
            break
        time.sleep(0.5)
    breach = ram_breach(health, hits, ammo_ok)
    return {"crews": crews, "gate_health": [gate["health"], health], "hits": hits,
            "ammo_per_man_unchanged": ammo_ok, "ram_ok": breach, "wall_contacts": contacts,
            "ladders_ok": bool(contacts), "verified": breach and bool(contacts)}


def t_ravenna_assault() -> dict[str, Any]:
    """Custom Ravenna, player Romans vs enemy Saxons. Roles are specific to this deployment."""
    initial = state()
    if initial.get("local_alliance") != DEF or any(u.get("art") for u in client.units(initial)):
        raise ValueError("expected Roman player and no artillery")
    send("halt", "2.1.*")
    send("fire_at_will", "2.1.*", 0)
    s = wait_ticks(4)
    forts = {int(b["i"]): b for b in s["buildings"]}
    gate = forts[1757]
    if gate["name"] != "roman_fort_gateway_e" or gate["health"] != 1:
        raise ValueError("expected intact Ravenna southwest gate")
    # The AI repositions equipment and assigns crews at load. XML unit order is not a binding.
    jobs = {"ram": (1, "2.1.4", 1757, 5), "ladder": (2, "2.1.2", 1753, 1),
            "tower": (3, "2.1.3", 1761, 1)}
    for role, (vi, uid, target, piece) in jobs.items():
        crew = unit(s, uid)
        officer = crew.get("officer")
        v = _vehicle(s, vi)
        if (crew["type"] != "att_nor_hearth_guard" or not officer or dist(officer, v) > 15
                or (officer["y"] - v["pos"]["y"] > 12) != (role == "tower")):
            raise ValueError(f"{role} crew assignment changed, check deployment")
    for vi, uid, target, piece in jobs.values():
        if vi == 2:
            send("move", uid, -555, -505, 0)
        else:
            send("attack_building", uid, target, 0, piece)
    send("speed", 2)
    deadline = time.monotonic() + 480
    health, hits, contact, on_wall = 1.0, [], {}, {}
    ladder_sent = entered = crossed = False
    while time.monotonic() < deadline:
        s = state()
        units = {u["name"]: u for u in client.units(s, ATT)}
        if any(u["ammo"] or u["art"] for u in units.values()):
            raise ValueError("unexpected attacker ammunition")
        if not ladder_sent and dist(_vehicle(s, 2), {"x": -555, "z": -505}) < 9:
            send("attack_building", units["a2_r1_u2"]["id"], 1753, 0, 1)
            ladder_sent = True
        if health > 0:
            health = _gate_health(s, gate, 1, health, hits)
            if health == 0:
                send("move", units["a2_r1_u5"]["id"], -415, -365, 1)
        for role in ("ladder", "tower"):
            vi, uid, target, _ = jobs[role]
            crew = units.get("a2_r1_u" + uid.split(".")[-1])
            if not crew or crew["routing"] or role in on_wall:
                continue
            # An officer starts on the tower deck. Require the formation to move along the parapet.
            pos, wall, v = crew["pos"], forts[target], _vehicle(s, vi)
            if (dist(v, wall) < 20 and dist(pos, wall) < 24 and dist(pos, v) > 8
                    and abs(pos["y"] - wall["anchor"]["y"] - 15) < 0.1):
                first = contact.setdefault(role, pos)
                if dist(first, pos) >= 5:
                    on_wall[role] = {"tick": s["tick"], "from": first, "to": pos}
        if health == 0:
            reserve = units["a2_r1_u5"]["pos"]
            entered |= dist(reserve, gate["anchor"]) < 6 and reserve["y"] < 12
            crossed |= entered and reserve["x"] > -450 and reserve["z"] > -400 and reserve["y"] < 12
        if (crossed and len(on_wall) == 2) or s["phase"] == "Complete":
            break
        time.sleep(0.25)
    breach = ram_breach(health, hits, True, hit_size=0.14)
    return {"hits": hits, "ram_ok": breach, "reserve_crossed": crossed, "on_wall": on_wall,
            "verified": breach and crossed and len(on_wall) == 2}


def main() -> int:
    suites: dict[str, Callable[[], None]] = {
        "orders": lambda: run_suite("orders", spec_xml("romans_vs_vandals.json"), ORDERS),
        "ai_free": lambda: run_suite("ai_free", spec_xml("versus_ally_vs_enemy.json", skip_deployment=True), AI_FREE),
        "controls": lambda: run_suite("controls", spec_xml("control_suite.json"), CONTROLS),
        "rally": lambda: run_suite("rally", spec_xml("control_suite.json", skip_deployment=True),
                                   [("bring_enemy", lambda: {"closest_m": round(bring_enemy_close(), 1), "verified": True}),
                                    ("fight_with_natural_rout_rally", t_fight_to_end)]),
        "morale": lambda: run_suite("morale", spec_xml("control_suite.json", skip_deployment=True),
                                    [("morale_rout_fearless", t_morale_control), ("general_rally", t_general_rally),
                                     ("melee_mode", t_melee_mode)]),
        "combat": lambda: run_suite("combat", spec_xml("romans_vs_vandals.json"), COMBAT),
        "ravenna": lambda: run_suite("ravenna", spec_xml(SIEGE_SPEC), [("enemy_assault", t_ravenna_assault)], ready_timeout=240),
        "siege": lambda: run_suite("siege", spec_xml(SIEGE_SPEC), [("enemy_assault", t_ravenna_assault)], ready_timeout=240),
        "siege_artillery": suite_siege_artillery,
        "naval": lambda: run_suite("naval", shipped_battle_xml(lb.detect_game_root(), "script/ca_cartagena/ca_battle.xml"),
                                   [("start", lambda: {"steps": client.start_battle(), "verified": True})] + NAVAL),
        "options": suite_options,
        "campaign": suite_campaign,
        "campaign_siege": suite_campaign_siege,
    }
    names = sys.argv[1:] or ["orders"]
    for n in names:
        if n not in suites:
            raise SystemExit(f"unknown suite {n}; choose from {', '.join(suites)}")
    for n in names:
        suites[n]()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
