"""Live ammo-type session (ammo_lab.json): flaming arrows for visual confirmation, then matched
default vs whistling volleys on armoured targets (ABBA). Stays open until runtime/stop_session exists.

    python battle_bridge/ammo_session.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from battle_bridge import client, launch_battle as lb  # noqa: E402
from battle_bridge import live_tests as lt  # noqa: E402

STOP = lb.RT / "stop_session"


def log(rec: dict) -> None:
    print(json.dumps(rec), flush=True)
    with (lb.RT / "ammo_session.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")


def fire(pairs, min_shots=250, max_s=75):
    """pairs = (archer, target, shot). Re-sends attack until ammo falls (unseen targets are ignored)."""
    for a, _, shot in pairs:
        r = client.send("shot", a, shot)
        if not r.get("ok"):  # live: a nearly spent unit refused a type it had accepted earlier
            return [{"archer": a, "shot": shot, "rejected": str(r.get("detail"))[-80:]}]
    s0 = lt.state()
    t0 = time.monotonic()
    while time.monotonic() - t0 < max_s:
        s = lt.state()
        for a, t, _ in pairs:
            if lt.unit(s0, a)["ammo"] - lt.unit(s, a)["ammo"] < 1:
                lt.send("fire_at_will", a, "1")
                lt.send("attack", a, t, "0")
        if all(lt.unit(s0, a)["ammo"] - lt.unit(s, a)["ammo"] >= min_shots for a, _, _ in pairs):
            break
        time.sleep(3)
    for a, _, _ in pairs:
        lt.send("fire_at_will", a, "0")
        lt.send("halt", a)
    s1 = lt.wait_ticks(4)
    return [{"archer": a, "target": t, "shot": shot, "shots": lt.unit(s0, a)["ammo"] - lt.unit(s1, a)["ammo"],
             "kills": lt.unit(s1, a)["kills"] - lt.unit(s0, a)["kills"],
             "target_men": [lt.unit(s0, t)["men"], lt.unit(s1, t)["men"]]} for a, t, shot in pairs]


def main() -> int:
    STOP.unlink(missing_ok=True)
    (lb.RT / "ammo_session.jsonl").unlink(missing_ok=True)
    b = lb.start(lb.battle_xml(Path(lt.SPECS / "ammo_lab.json")), results_click=None)
    log({"pid": b.proc.pid, **b.ready})
    try:
        lt.send("halt", "2.1.*"); lt.send("fire_at_will", "2.1.*", "0")
        for t in ("2.1.2", "2.1.3"):
            lt.send("morale", t, "fearless")
        lt.send("halt", "1.1.*"); lt.send("fire_at_will", "1.1.*", "0")
        lt.wait_ticks(3)
        log({"phase": "FLAMING", "note": "LEFT archers 1.1.2 (x=-300) shoot small_arm_flaming at 2.1.2; RIGHT archers 1.1.3 (x=+300) shoot default at 2.1.3"})
        log({"flaming_trial": fire([("1.1.2", "2.1.2", "small_arm_flaming"), ("1.1.3", "2.1.3", "small_arm_default")], 300, 60)})
        log({"phase": "SWAP", "note": "now LEFT default, RIGHT flaming"})
        log({"flaming_trial_swapped": fire([("1.1.2", "2.1.2", "small_arm_default"), ("1.1.3", "2.1.3", "small_arm_flaming")], 300, 60)})
        trials = []
        for a_shot, b_shot in (("small_arm_default", "small_arm_whistling"), ("small_arm_whistling", "small_arm_default"),
                               ("small_arm_whistling", "small_arm_default"), ("small_arm_default", "small_arm_whistling")):
            r = fire([("1.1.2", "2.1.2", a_shot), ("1.1.3", "2.1.3", b_shot)], 200, 60)
            trials.append(r)
            log({"whistling_trial": r})
        log({"phase": "DONE", "note": "waiting for stop_session"})
        while not STOP.exists() and b.proc.poll() is None:
            time.sleep(2)
    finally:
        log({"protected": lb.stop(b)})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
