"""Moves and attacks that ran out of movement: the game carries them out next turn unless a new order replaces them."""

from __future__ import annotations

import math
from typing import Any

MOVES = ("move_army", "enter_settlement")
ATTACKS = ("attack_army", "attack_settlement")
REPLACING_ORDERS = (*MOVES, *ATTACKS, "hold")
RESTING_STANCES = frozenset({"MUSTER", "SET_CAMP", "AMBUSH", "RAIDING"})
MAX_AGE_TURNS = 2
REFUSED_ENTRY_MEMORY_TURNS = 20


def unfinished_orders(
    orders: list[dict[str, Any]], outcomes: list[dict[str, Any]], attack_facts: list[dict[str, Any]],
    armies: list[dict[str, Any]], earlier: dict[str, Any], turn: int,
) -> dict[str, dict[str, Any]]:
    """The last march or attack of each army that did not get there, keyed by army cqi."""
    alive = {str(a.get("cqi")) for a in armies}
    pending = {k: v for k, v in earlier.items() if k in alive and turn - v["turn"] < MAX_AGE_TURNS}
    moved = {o["cqi"]: o for o in outcomes}
    attacked = {f.get("army_cqi"): f for f in attack_facts}
    for order in orders:
        cqi, kind = order.get("cqi"), order.get("type")
        if kind == "disband_army" or (kind == "set_stance" and str(order.get("stance") or "").upper() in RESTING_STANCES):
            pending.pop(str(cqi), None)
            continue
        if kind not in REPLACING_ORDERS:
            continue
        pending.pop(str(cqi), None)
        if str(cqi) not in alive:
            continue
        outcome = moved.get(cqi) or {}
        if order.get("approach_region_key") and outcome.get("status") == "blocked" and outcome.get("movement_before_pct") == 100:
            entry = {"turn": turn, "refused": True, "what": (
                f"approach to {order['approach_region_key']}, refused by the game from here; attack_settlement may still "
                "reach it, otherwise choose another target")}
        elif kind in MOVES and _march_continues(outcome):
            goal = list(moved[cqi]["requested_xy"])
            entry = {
                "turn": turn,
                "xy": goal,
                "what": (f"approach to {order['approach_region_key']}" if order.get("approach_region_key")
                         else f"march to {order.get('target_region_key') or tuple(goal)}"),
                "enter_settlement": bool(order.get("target_region_key")),
            }
        elif kind in ATTACKS and _attack_continues(attacked.get(cqi) or {}):
            fact = attacked[cqi]
            target = order.get("target_region_key") or f"cqi{order.get('target_cqi')}"
            name = f" {fact['target']}" if fact.get("target") else ""
            entry = {"turn": turn, "what": f"attack on {target}{name}", "target_region": order.get("target_region_key"),
                     "target_cqi": order.get("target_cqi")}
        else:
            continue
        pending[str(cqi)] = entry
    return pending


def _march_continues(outcome: dict[str, Any]) -> bool:
    here, sent = outcome.get("to_xy"), outcome.get("dispatched_xy")
    if here is None or outcome.get("inside_settlement") or outcome.get("status") not in (
        "moved", "approaching_settlement", "blocked", "settlement_not_entered",
    ):
        return False
    if outcome["status"] in ("blocked", "settlement_not_entered") and outcome.get("movement_left_pct"):
        return False  # refused by the game, not cut short
    return not sent or tuple(sent[-1]) != tuple(here)


def _attack_continues(fact: dict[str, Any]) -> bool:
    return fact.get("battle_result") == "unconfirmed" and not any(
        fact.get(k) for k in ("captured", "besieging", "army_no_longer_listed", "attacker_stance", "transit_unobserved")
    )


def refused_entries(outcomes: list[dict[str, Any]], earlier: dict[str, list[int]], turn: int) -> dict[str, list[int]]:
    """Turns on which the game kept an army out of an own city although it stood beside it with movement left.

    Live 27 Dec 2026 (Dawnless Days): Minas Tirith never lets a field army in. Other cities refuse only at times.
    """
    refused = {k: [t for t in v if turn - t < REFUSED_ENTRY_MEMORY_TURNS] for k, v in earlier.items()}
    for outcome in outcomes:
        key = outcome.get("target_region_key")
        if key and outcome.get("status") == "entered_settlement":
            refused.pop(key, None)
        elif key and outcome.get("status") == "settlement_not_entered" and outcome.get("movement_left_pct"):
            refused[key] = [*(t for t in refused.get(key, []) if t != turn), turn][-3:]
    return {k: v for k, v in refused.items() if v}


def show_refused_entries(memory: dict[str, Any], briefing: dict[str, Any]) -> None:
    refused = memory.get("_refused_entries")
    if not isinstance(refused, dict) or not refused:
        return
    for region in (briefing.get("our_faction") or {}).get("regions") or []:
        turns = refused.get(region.get("key"))
        if turns:
            region["entry_refused"] = f"turns {turns}: army beside the city with movement left could not go in"


def show_unfinished_orders(memory: dict[str, Any], briefing: dict[str, Any], *, replaced: set[int] = frozenset()) -> None:
    """Tell the model which armies still carry an order from an earlier turn; forget those that are done."""
    show_refused_entries(memory, briefing)
    pending = memory.get("_unfinished_orders")
    if not isinstance(pending, dict) or not pending:
        return
    fought = {
        (f.get("army_cqi"), f.get("target_region"), f.get("target_cqi")) for f in memory.get("combat_history") or []
        if (f.get("captured") or f.get("battle_result") != "unconfirmed")
        and f.get("resolved_turn", f.get("turn", 0)) >= (pending.get(str(f.get("army_cqi"))) or {}).get("turn", 0)
    }
    for army in (briefing.get("our_faction") or {}).get("armies") or []:
        key, entry = str(army.get("cqi")), pending.get(str(army.get("cqi")))
        if entry is None or army.get("cqi") in replaced:
            continue
        xy = entry.get("xy")
        there = (
            bool(xy)
            and None not in (army.get("x"), army.get("y"))
            and math.dist(xy, (army["x"], army["y"])) < 1.5
            and (not entry.get("enter_settlement") or bool(army.get("in_settlement")))
        )
        if (there or army.get("is_besieging")
                or not xy and (army["cqi"], entry.get("target_region"), entry.get("target_cqi")) in fought):
            del pending[key]
            continue
        if entry.get("refused"):
            army["unfinished_order"] = f"{entry['what']} (turn {entry['turn']})"
            continue
        army["unfinished_order"] = (
            f"{entry['what']} (turn {entry['turn']}) continues this turn unless you order a move, attack or hold"
        )
