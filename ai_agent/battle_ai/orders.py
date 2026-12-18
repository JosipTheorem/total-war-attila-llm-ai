"""Battle order schema: validate model JSON and turn it into battle_bridge commands.

Model reply (JSON object only):
    {"orders": [
        {"units": ["1.1.2", "1.1.3"] | "all", "action": "move", "x": 0, "z": -100, "run": true},
        {"units": ["1.1.6"], "action": "attack", "target": "2.1.3", "run": true},
        {"units": "all", "action": "formation", "formation": "single_line"},
        {"units": ["1.1.5"], "action": "fire_at_will", "on": true},
        {"units": ["1.1.4"], "action": "halt"},
        {"units": ["2.1.4"], "action": "breach_gate", "target": 1757},
        {"units": ["2.1.3"], "action": "assault_wall", "target": 1761}
     ],
     "note": "short plan for the next round"}

Model output is data: only these actions, our own unit ids, enemy target ids, bounded
coordinates and known formation keys are accepted. Everything else is rejected with a reason.
breach_gate / assault_wall name one own crew and a fortification index from the state; they become
("breach_gate"|"assault_wall", crew, index) for battle_bridge.siege.SiegeDesk, which binds the crew to
its engine, picks the building piece itself and refuses ambiguous crews. They are never sent raw.
"""
from __future__ import annotations

import re
from typing import Any

from battle_bridge import client

MAX_ORDERS = 16
COORD_LIMIT = 960.0  # playable_area 1924 m, centre 0,0
ACTIONS = {"move", "attack", "attack_location", "halt", "withdraw", "fire_at_will", "formation", "rotate",
           "breach_gate", "assault_wall"}
SIEGE_ACTIONS = {"breach_gate", "assault_wall"}
_ID_RE = re.compile(r"^\d+\.\d+\.\d+$")


def _num(v: Any, limit: float) -> float | None:
    return float(v) if type(v) in (int, float) and -limit <= v <= limit else None


def unit_ids(state: dict[str, Any], alliance: int, alive_only: bool = True, army: int | None = None) -> list[str]:
    prefix = f"{alliance}.{army}." if army is not None else ""
    return [u["id"] for u in client.units(state, alliance) if u["id"].startswith(prefix)
            and (not alive_only or (u.get("men") or 0) > 0)]


def visible_to(unit: dict[str, Any], alliance: int) -> bool:
    return alliance in map(int, unit.get("seen_by") or [])


def visible_enemy_ids(state: dict[str, Any], own_alliance: int, enemy_alliance: int) -> list[str]:
    return [u["id"] for u in client.units(state, enemy_alliance)
            if (u.get("men") or 0) > 0 and visible_to(u, own_alliance)]


def _selector(units: Any, own: set[str]) -> tuple[str | None, str | None]:
    if units == "all":
        armies = sorted({i.rsplit(".", 1)[0] for i in own})
        if len(armies) != 1:
            return None, "'all' needs exactly one own army"
        return armies[0] + ".*", None
    if isinstance(units, str):
        units = [units]
    if not isinstance(units, list) or not units:
        return None, "units must be a non-empty list or 'all'"
    for u in units:
        if not isinstance(u, str) or not _ID_RE.fullmatch(u):
            return None, f"bad unit id {u!r}"
        if u not in own:
            return None, f"{u} is not one of our living units"
    if len({i.rsplit(".", 1)[0] for i in units}) != 1:
        return None, "a group must belong to one army"
    return "+".join(dict.fromkeys(units)), None


def to_commands(reply: dict[str, Any], state: dict[str, Any], *, own_alliance: int = 1,
                enemy_alliance: int = 2, own_army: int | None = None) -> tuple[list[tuple[str, ...]], list[dict[str, Any]]]:
    """Return (commands for client.send, rejected orders with reasons).

    own_army restricts the commandable units to one army of the alliance (e.g. an allied faction's
    army next to the player's); None means every army of the alliance.
    """
    own = set(unit_ids(state, own_alliance, army=own_army))
    # Attack orders only work on enemy units our side can see (live: unseen targets are ignored).
    enemies = visible_enemy_ids(state, own_alliance, enemy_alliance)
    orders = reply.get("orders") if isinstance(reply, dict) else None
    commands: list[tuple[str, ...]] = []
    rejected: list[dict[str, Any]] = []
    if not isinstance(orders, list):
        return commands, [{"order": reply, "reason": "reply has no 'orders' list"}]
    for order in orders[:MAX_ORDERS]:
        if not isinstance(order, dict):
            rejected.append({"order": order, "reason": "order is not an object"})
            continue
        sel, reason = _selector(order.get("units"), own)
        action = order.get("action")
        run = "1" if order.get("run") else "0"
        if reason or not isinstance(action, str) or action not in ACTIONS:
            reason = reason or f"unknown action {action!r}"
        elif action in ("move", "attack_location"):
            x, z = (_num(order.get(k), COORD_LIMIT) for k in ("x", "z"))
            if x is None or z is None:
                reason = "x/z must be numbers within +-960"
            else:
                commands.append((action, sel, f"{x:.0f}", f"{z:.0f}", run))
        elif action == "attack":
            target = order.get("target")
            if target not in enemies:
                reason = f"target {target!r} is not a living enemy unit we can see"
            else:
                commands.append((action, sel, target, run))
        elif action == "formation":
            key = order.get("formation")
            if not isinstance(key, str) or key not in client.FORMATIONS:
                reason = f"unknown formation {key!r}"
            else:
                commands.append((action, sel, key))
        elif action == "fire_at_will":
            commands.append((action, sel, "1" if order.get("on", True) else "0"))
        elif action in SIEGE_ACTIONS:
            target = order.get("target")
            forts = {int(b["i"]): b for b in state.get("buildings") or [] if (b.get("health") or 0) > 0}
            b = forts.get(target) if type(target) is int else None
            want_gate = action == "breach_gate"
            if "+" in (sel or "") or "*" in (sel or ""):
                reason = f"{action} takes exactly one crew unit"
            elif b is None:
                reason = f"target {target!r} is not an intact fortification index from the state"
            elif ("gate" in b["name"]) != want_gate:
                reason = f"target {target} is {'not ' if want_gate else ''}a gate"
            else:
                commands.append((action, sel, str(target)))
        elif action == "rotate":
            deg = _num(order.get("degrees"), 360)
            if deg is None:
                reason = "degrees must be a number within +-360"
            else:
                commands.append((action, sel, f"{deg:.0f}", run))
        else:
            commands.append((action, sel))
        if reason:
            rejected.append({"order": order, "reason": reason})
    if len(orders) > MAX_ORDERS:
        rejected.append({"order": f"{len(orders) - MAX_ORDERS} more", "reason": f"max {MAX_ORDERS} orders"})
    return commands, rejected
