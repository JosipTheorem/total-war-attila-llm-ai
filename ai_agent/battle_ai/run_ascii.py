"""Simple LLM battle loop: every ~3 s the whole battlefield as ASCII -> model -> order lines -> game.

    python -m ai_agent.battle_ai.run_ascii --launch battle_bridge/specs/romans_vs_vandals.json --role attacker

One stateless `claude -p` call per round (system prompt fixed except the before-contact line, no history). The battle keeps running
at normal speed while the model thinks. The prompt is a fixed 20 m numbered map plus unit lists; each
own unit shows its current order and the model's last PLAN line is shown again. Orders are parsed
and validated by line_orders.py (one per unit, repeats of the current order are not re-sent); the
result of the previous round ("LAST ORDERS: ...") is shown in the next prompt.
Log: battle_bridge/runtime/ascii_<label>.jsonl (prompt, reply, commands, engine replies, unit positions).
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from ai_agent.battle_ai.abilities import Abilities  # noqa: E402
from ai_agent.battle_ai.battle_prompt import (FIXED_CELL, GOALS, BattleView, live_system_prompt,  # noqa: E402
                                              planner_system_prompt)
from ai_agent.battle_ai.line_orders import parse  # noqa: E402
from battle_bridge import client  # noqa: E402

RT = client.RUNTIME_DIR


def generals_in_xml(xml: str) -> set[str]:
    """Script names of the <unit> elements that carry a <general> (the engine has no general getter)."""
    return set(re.findall(r'<unit script_name="([^"]+)"(?:(?!</unit>).)*?<general>', xml, re.S))


def ask_model(system: str, prompt: str, model: str, thinking: str | None, timeout: float) -> dict[str, Any]:
    """One stateless `claude -p` call. api_s = the CLI's own model time; wall_s includes process start."""
    from ai_agent.claude_agent.client import build_command, build_env, cli_help, find_claude

    exe = find_claude()
    help_text = cli_help(exe)
    cmd = build_command(exe, model=model, thinking=thinking, streaming=False, help_text=help_text, system_prompt=system)
    t0 = time.monotonic()
    try:
        with tempfile.TemporaryDirectory(prefix="tw_battle_") as wd:
            res = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", cwd=wd,
                                 env=build_env(thinking, help_text), timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"error": "timeout", "wall_s": round(time.monotonic() - t0, 2)}
    wall = time.monotonic() - t0
    try:
        payload = json.loads(res.stdout)
    except ValueError:
        return {"error": (res.stderr or res.stdout)[-300:], "wall_s": round(wall, 2)}
    usage = payload.get("usage") or {}
    return {"reply": payload.get("result") or "", "wall_s": round(wall, 2),
            "api_s": round((payload.get("duration_api_ms") or 0) / 1000, 2),
            "out_tokens": usage.get("output_tokens"), "in_tokens": (usage.get("input_tokens") or 0)
            + (usage.get("cache_read_input_tokens") or 0) + (usage.get("cache_creation_input_tokens") or 0),
            "is_error": payload.get("is_error")}


def _units_brief(state: dict[str, Any]) -> list[list[Any]]:
    return [[u["id"], round(u["pos"]["x"]), round(u["pos"]["z"]), round(u.get("bearing") or 0), u.get("men"),
             bool(u.get("routing") or u.get("shattered")), u.get("kills")] for u in client.units(state)]


class Planner:
    """Background general: one slow call at a time, off the 3 s order loop.

    Starts once half of the living enemy units are in sight, then replans every `every` seconds of battle time,
    once right after the first clash, and whenever a unit (ours or theirs) starts routing. Its reply (PLAN + order
    lines) is carried out by apply_plan."""

    ROUT_GAP_S = 15.0  # a new rout replans at most this often (battle seconds since the last plan)

    def __init__(self, model: str, thinking: str | None, every: float, role: str):
        self.model, self.thinking, self.every, self.role = model, thinking, every, role
        self.thread: threading.Thread | None = None
        self.result: dict[str, Any] | None = None
        self.last_tick: float | None = None
        self.replanned_at_contact = False
        self.routing_known: set[str] = set()  # routing units the last plan already knew about

    def due(self, view: BattleView, tick: float) -> bool:
        if self.thread is not None and self.thread.is_alive():
            return False
        if self.last_tick is None:
            return view.half_visible
        since = tick - self.last_tick
        return (since >= self.every or (view.contact and not self.replanned_at_contact)
                or (since >= self.ROUT_GAP_S and bool(view.routing - self.routing_known)))

    def start(self, view: BattleView, prompt: str, tick: float) -> None:
        self.last_tick = tick
        self.replanned_at_contact = self.replanned_at_contact or view.contact
        self.routing_known = set(view.routing)
        system = planner_system_prompt(self.role, view.contact, view.show(general=True), view.unit_width(),
                                       view.ability_lines())
        text = prompt.rsplit("Your orders:", 1)[0] + "Your plan:"
        grid = view.grid  # the map the planner's cells refer to

        def work() -> None:
            self.result = {**ask_model(system, text, self.model, self.thinking, 120.0), "asked_tick": tick, "prompt": text,
                           "grid": grid}

        self.thread = threading.Thread(target=work, daemon=True)
        self.thread.start()

    def take(self) -> dict[str, Any] | None:
        """The finished planner call, once (None while running or already taken)."""
        r, self.result = self.result, None
        return r


def apply_plan(view: BattleView, r: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    """Carry out a planner reply: its order lines go to the game now; PLAN + accepted orders become GENERAL'S PLAN.

    The planner wrote its cells on the map of its own prompt, so they are first re-pointed to the current map.
    A unit the officer gave an order from a newer picture than the planner's keeps it."""
    reply = view._regrid((r.get("reply") or "").replace("```", ""), r.get("grid"))
    res = parse(reply, view, state)
    keys = {u["id"]: view.key(u) for u in client.units(state)}
    asked, newer = float(r.get("asked_tick") or 0), {}
    for uid in list(res["cmds"]):
        own_id = uid.split(" ")[0]  # "<unit id> <ability>" goes beside the unit's other order
        o = view.orders.get(keys.get(own_id, own_id), {})
        if o.get("by") == "officer" and o.get("tick", -1) > asked:  # same tick = same picture: the general wins
            newer[view.labels.get(keys[own_id], own_id)] = list(res["cmds"].pop(uid))
    replies = client.send_many(list(res["cmds"].values()), runtime_dir=RT) if res["cmds"] else []
    view.remember(res["cmds"], replies, state, None, res.get("forms"), by="general")
    plan = [ln.strip() for ln in reply.splitlines() if ln.strip().upper().startswith("PLAN:")][:2]
    if plan or res["ok"]:
        view.general_plan = "\n".join(plan + (["Orders given: " + "; ".join(res["ok"])] if res["ok"] else [])
                                      + ([f"Not changed, ordered by you meanwhile: {', '.join(newer)}"] if newer else []))[:900]
        view.general_plan_tick = float(r.get("asked_tick") or 0)
        view.general_plan_grid = view.grid
    refused = [f"{c[0]} {c[1]}: {x.get('detail')}" for c, x in zip(res["cmds"].values(), replies) if not x.get("ok")]
    return {"ok": res["ok"], "bad": res["bad"], "cmds": [list(c) for c in res["cmds"].values()], "refused": refused,
            "kept_officer_orders": newer}


def run_loop(view: BattleView, *, role: str = "attacker", persona: bool = False, model: str, thinking: str | None, period: float, max_battle_s: float | None,
             log_path: Path, proc: subprocess.Popen | None = None, timeout: float = 30.0,
             planner: Planner | None = None, far_m: float = 250.0, far_period: float = 12.0) -> dict[str, Any]:
    """Officer call every `period` s; every `far_period` battle seconds instead until the armies have met while no
    visible enemy is within `far_m` of any own unit. The planner is checked every `period` s either way."""
    last_result = None
    last_call: float | None = None  # battle tick of the last officer call
    rounds = 0
    with log_path.open("w", encoding="utf-8") as log:
        while True:
            t0 = time.monotonic()
            if proc is not None and proc.poll() is not None:
                return {"stop": "attila_exited", "rounds": rounds}
            state = client.wait_state()
            if state is None:
                return {"stop": "no_state", "rounds": rounds}
            if client.decided(state):
                return {"stop": "battle_over", "rounds": rounds, "battle_end": client.finish_battle()}
            if max_battle_s and (state.get("tick") or 0) >= max_battle_s:
                return {"stop": "time_limit", "rounds": rounds, "standing": client.standing(state)}
            if planner is not None:
                done = planner.take()
                if done is not None:
                    if "reply" in done:
                        done.update(apply_plan(view, done, state))
                    log.write(json.dumps({"kind": "planner", "tick": state.get("tick"), **done}) + "\n")
                    print(json.dumps({"planner": True, "asked_tick": done.get("asked_tick"), "tick": state.get("tick"),
                                      "api_s": done.get("api_s"), "sent": len(done.get("cmds") or []),
                                      "bad": len(done.get("bad") or []),
                                      "reply": (done.get("reply") or done.get("error") or "")[:300].replace("\n", " | ")}),
                          flush=True)
            view.abilities.discover([(view.key(u), u["id"]) for u in client.units(state) if view.side(u) == "own"
                                     and (u.get("men") or 0) > 0], client.send_many)
            prompt = view.prompt(state, last_result)
            tick = float(state.get("tick") or 0)
            if planner is not None and planner.due(view, tick):
                planner.start(view, prompt, tick)
            if (not view.contact and view.nearest_enemy_m > far_m and last_call is not None
                    and tick - last_call < far_period):
                time.sleep(max(0.0, period - (time.monotonic() - t0)))
                continue
            last_call = tick
            system = live_system_prompt(role, persona, view.contact, follow_plan=view.general_plan is not None,
                                        show=view.show(), width=view.unit_width(), abilities=view.ability_lines())
            r = ask_model(system, prompt, model, thinking, timeout)
            res = parse(r.get("reply", ""), view, state) if "reply" in r else \
                {"cmds": {}, "ok": [], "bad": [], "unchanged": 0, "plan": None}
            cmds, ok, bad = res["cmds"], res["ok"], res["bad"]
            replies = client.send_many(list(cmds.values()), runtime_dir=RT) if cmds else []
            view.remember(cmds, replies, state, res["plan"], res.get("forms"))
            refused = [f"{c[0]} {c[1]}: {x.get('detail')}" for c, x in zip(cmds.values(), replies) if not x.get("ok")]
            rounds += 1
            parts = [f"{len(ok)} order lines done"]
            if res["unchanged"]:
                parts.append(f"{res['unchanged']} were already the current order")
            if bad:
                parts.append("rejected: " + "; ".join(bad[:4]))
            if refused:
                parts.append("game refused: " + "; ".join(refused[:3]))
            if "error" in r:
                parts = [f"no orders (model error: {r['error'][:80]})"]
            last_result = ", ".join(parts)
            after = client.read_state(RT) or state
            rec = {"round": rounds, "tick": state.get("tick"), "tick_after": after.get("tick"), **r,
                   "prompt": prompt, "plan": res["plan"], "unchanged": res["unchanged"], "ok": ok, "bad": bad,
                   "cmds": [list(c) for c in cmds.values()],
                   "refused": refused, "standing": client.standing(state), "units": _units_brief(state)}
            log.write(json.dumps(rec) + "\n")
            log.flush()
            print(json.dumps({"round": rounds, "tick": state.get("tick"), "api_s": r.get("api_s"), "orders": len(ok),
                              "sent": len(cmds), "unchanged": res["unchanged"],
                              "bad": len(bad), "refused": len(refused), "standing": rec["standing"],
                              "reply": (r.get("reply") or r.get("error") or "")[:160].replace("\n", " | ")}), flush=True)
            time.sleep(max(0.0, period - (time.monotonic() - t0)))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--role", choices=sorted(GOALS), default="attacker",
                    help="attacker must go to the enemy; a defending army (e.g. the native AI side) waits")
    ap.add_argument("--label", default=None, help="log name: runtime/ascii_<label>.jsonl (default: model)")
    ap.add_argument("--model", default="claude-sonnet-5-6")
    ap.add_argument("--thinking", default="low")
    ap.add_argument("--period", type=float, default=3.0, help="seconds between the starts of two rounds")
    ap.add_argument("--far-m", type=float, default=250.0,
                    help="before the armies meet, with no visible enemy this close, the officer is called less often")
    ap.add_argument("--far-period", type=float, default=12.0, help="battle seconds between officer calls while far")
    ap.add_argument("--max-battle-s", type=float, default=None, help="stop after this battle tick (default: no limit)")
    ap.add_argument("--side", type=int, default=1)
    ap.add_argument("--army", type=int, default=None)
    ap.add_argument("--mods", default=None)
    ap.add_argument("--launch", metavar="SPEC", default=None)
    ap.add_argument("--keep-open", action="store_true")
    ap.add_argument("--persona", action="store_true", help="system prompt written as a general's persona")
    ap.add_argument("--planner-model", default="claude-sonnet-5-6", help='background planner model ("" = no planner)')
    ap.add_argument("--planner-thinking", default="low")
    ap.add_argument("--plan-every", type=float, default=40.0,
                    help="battle seconds between planner calls (also replans at first clash and on a new rout)")
    a = ap.parse_args()
    from battle_bridge.unit_data import ability_catalogue, unit_classes
    from game_controler.start_game_continue.launch_continue import detect_game_root

    root = detect_game_root()
    view = BattleView(a.side, a.army, unit_classes(root, a.mods), numbered=True, cell=FIXED_CELL,
                      abilities=Abilities(ability_catalogue(root, a.mods)))
    battle = None
    if a.launch:
        from battle_bridge import launch_battle as lb

        xml = lb.battle_xml(a.launch, mods=a.mods)
        view.generals = generals_in_xml(xml)
        battle = lb.start(xml, mods=a.mods)
        print(json.dumps({"pid": battle.proc.pid, **battle.ready}), flush=True)
    try:
        if battle is not None and battle.ready.get("status") != "ready":
            return 1
        print(json.dumps({"start_battle": client.start_battle()}), flush=True)
        label = a.label or a.model.replace("/", "_")
        result = run_loop(view, role=a.role, persona=a.persona, model=a.model, thinking=a.thinking or None, period=a.period,
                          max_battle_s=a.max_battle_s, log_path=RT / f"ascii_{label}.jsonl",
                          proc=battle.proc if battle else None, far_m=a.far_m, far_period=a.far_period,
                          planner=Planner(a.planner_model, a.planner_thinking or None, a.plan_every, a.role)
                          if a.planner_model else None)
        final = client.read_state(RT) or {}
        print(json.dumps({"result": result, "standing": client.standing(final)}), flush=True)
    finally:
        if battle is not None and not a.keep_open:
            from battle_bridge import launch_battle as lb

            print(json.dumps({"protected": lb.stop(battle)}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
