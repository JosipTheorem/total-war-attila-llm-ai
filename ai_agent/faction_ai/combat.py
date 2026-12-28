"""Record the observable effects of attacks independently of the planner's notes."""

from __future__ import annotations

import math
import re
from typing import Any

from . import config


MOVEMENT_FLAGS = ("can_restore_move_via_default", "recruits_in_training", "cannot_attack_in_march", "movement_estimated")
ATTACK_ORDERS = ("attack_army", "attack_settlement")
SAME_TURN_FIELDS = ("target_position", "own_armies_nearby", "assault_odds")  # stale next turn, so memory drops them


def acknowledged_characters(
    batches: list[dict[str, Any]], acks: list[dict[str, Any]], *action_types: str,
) -> set[int]:
    """Match successful writer actions to the character in their original batch."""
    result = set()
    for batch, ack in zip(batches, acks):
        actions = batch.get("actions") or []
        for position, confirmation in enumerate(ack.get("actions") or [], start=1):
            index = confirmation.get("index", position)
            if confirmation.get("ok") is not True or not isinstance(index, int) or not 1 <= index <= len(actions):
                continue
            action = actions[index - 1]
            cqi = action.get("character_cqi")
            if action.get("type") in action_types and action.get("type") == confirmation.get("type") and isinstance(cqi, int):
                result.add(cqi)
    return result


def _battle_result(result: Any) -> str | None:
    words = set(re.findall(r"[a-z]+", str(result).lower()))
    for outcome in ("victory", "defeat", "draw"):
        if outcome in words:
            return outcome
    return None


def _new_battles(before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, Any]]:
    def completed(state: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            {**event["battle"], "event_region": event.get("region")}
            for event in state.get("recent_events") or []
            if event.get("turn") == after.get("turn") and isinstance(event.get("battle"), dict)
        ]

    prior_sequences = {battle.get("sequence") for battle in completed(before)}
    battles = [battle for battle in completed(after) if battle.get("sequence") not in prior_sequences]
    pending = after.get("pending_battle") or {}
    if pending != before.get("pending_battle") and pending.get("is_active"):
        battles.append(pending)
    return battles


def _visible_armies(briefing: dict[str, Any]) -> dict[Any, dict[str, Any]]:
    """Foreign armies the faction can currently see, keyed by commander."""
    return {
        army["cqi"]: army
        for faction in briefing.get("notable_factions") or []
        for army in faction.get("nearby_armies") or []
    }


def _tiles_between(first: dict[str, Any], second: dict[str, Any]) -> float | None:
    points = (first.get("x"), first.get("y"), second.get("x"), second.get("y"))
    if None in points:
        return None
    return round(math.hypot(points[0] - points[2], points[1] - points[3]), 1)


def _own_armies_near(briefing: dict[str, Any], target: dict[str, Any]) -> list[dict[str, Any]]:
    """List armies within a turn of the target, with movement left and support range.

    Only land armies for a target on land, only fleets and embarked armies for a target at sea.
    """
    def at_sea(force: dict[str, Any]) -> bool:
        return bool(force.get("is_navy") or force.get("is_at_sea"))

    nearby = []
    for army in briefing["our_faction"].get("armies") or []:
        distance = _tiles_between(army, target)
        if at_sea(army) != at_sea(target) or distance is None or distance > config.THREAT_1TURN_RADIUS:
            continue
        entry = {key: army.get(key) for key in ("cqi", "name", "movement_remaining_pct", "can_move")}
        entry.update({key: True for key in MOVEMENT_FLAGS if army.get(key)})
        entry["distance"] = distance
        entry["in_support_range"] = distance <= config.REINFORCEMENT_CANDIDATE_RADIUS
        nearby.append(entry)
    return sorted(nearby, key=lambda entry: entry["distance"])


def _field_attack_without_battle(
    attacker_before: dict[str, Any],
    attacker_after: dict[str, Any],
    target_before: dict[str, Any],
    target_after: dict[str, Any],
) -> dict[str, Any]:
    """Tell a retreat from an attack that never reached its target.

    A target moves during our turn only by retreating, which costs no troops and works once per turn.
    """
    shifted = _tiles_between(target_before, target_after)
    unharmed = all(
        target_after.get(metric) == target_before.get(metric) for metric in ("unit_count", "avg_strength_pct")
    )
    if shifted and unharmed:
        return {"battle_result": "target_retreated", "target_position": [target_after["x"], target_after["y"]]}
    found = {
        "attacker_moved": _tiles_between(attacker_before, attacker_after),
        "distance_to_target": _tiles_between(attacker_after, target_after),
    }
    return {key: tiles for key, tiles in found.items() if tiles is not None}


def observe_attacks(
    orders: list[dict[str, Any]],
    dispatched: set[int],
    before: dict[str, Any],
    after: dict[str, Any] | None,
    prev_briefing: dict[str, Any],
    next_briefing: dict[str, Any],
) -> list[dict[str, Any]]:
    """Report ownership, siege progress and losses even when no result was observable."""
    before_armies = {army["cqi"]: army for army in prev_briefing["our_faction"].get("armies") or []}
    after_armies = {army["cqi"]: army for army in next_briefing["our_faction"].get("armies") or []}
    targets = _visible_armies(prev_briefing)
    targets_after = _visible_armies(next_briefing)
    before_regions = {region["key"]: region for region in before.get("regions") or [] if region.get("key")}
    if after is not None and before.get("turn") != after.get("turn"):
        after = None
    after_regions = {region["key"]: region for region in (after or {}).get("regions") or [] if region.get("key")}
    battles = _new_battles(before, after) if after is not None else []
    our_key = prev_briefing["our_faction"].get("key")
    observations = []

    for order in orders:
        cqi = order.get("cqi")
        if order.get("type") not in ATTACK_ORDERS or cqi not in dispatched:
            continue
        previous_army = before_armies.get(cqi) or {}
        current_army = after_armies.get(cqi) or {}
        fact: dict[str, Any] = {"turn": before.get("turn"), "army_cqi": cqi}
        if previous_army.get("name"):
            fact["army"] = previous_army["name"]
        region_key = order.get("target_region_key")
        target_cqi = order.get("target_cqi")
        fact["battle_result"] = "unconfirmed"
        if region_key:
            previous_region = before_regions.get(region_key) or {}
            current_region = after_regions.get(region_key) or {}
            fact["target_region"] = region_key
            fact["owner_before"] = previous_region.get("owner", order.get("target_owner"))
            if previous_region.get("name"):
                fact["target"] = previous_region["name"]
            if region_key in after_regions:
                old_owner = fact["owner_before"]
                owner = current_region.get("owner")
                fact["owner_after"] = owner
                fact["captured"] = bool(our_key and owner == our_key and old_owner and old_owner != our_key)
                if not fact["captured"] and old_owner == owner:
                    fact["owner_unchanged"] = True
                if current_army.get("besieging_region_key") == region_key:
                    fact["besieging"] = True
                if previous_army.get("x") is not None and previous_army.get("y") is not None:
                    x, y = current_region.get("x"), current_region.get("y")
                    nx, ny = current_army.get("x"), current_army.get("y")
                    if None not in (x, y, nx, ny):
                        old_distance = math.hypot(previous_army["x"] - x, previous_army["y"] - y)
                        new_distance = math.hypot(nx - x, ny - y)
                        fact["distance_to_target_before_after"] = [round(old_distance, 1), round(new_distance, 1)]
                        if new_distance < old_distance - 1.5:
                            fact["moved_closer"] = True
        else:
            fact["target_cqi"] = target_cqi
            target_name = (targets.get(target_cqi) or {}).get("name")
            if target_name:
                fact["target"] = target_name

        for battle in reversed(battles):
            if battle.get("attacker_cqi") != cqi:
                continue
            if region_key:
                if region_key not in (battle.get("contested_region"), battle.get("event_region")):
                    continue
            elif battle.get("defender_cqi") != target_cqi:
                continue
            outcome = _battle_result(battle.get("attacker_battle_result"))
            if outcome:
                fact["battle_result"] = outcome
                break

        if after is None:
            fact["transit_unobserved"] = True
        else:
            if not current_army and previous_army:
                fact["army_no_longer_listed"] = True
            for metric in ("unit_count", "avg_strength_pct"):
                older, newer = previous_army.get(metric), current_army.get(metric)
                if older is not None and newer is not None and newer < older:
                    fact[metric + "_before_after"] = [older, newer]
            if not region_key and fact["battle_result"] == "unconfirmed":
                fact.update(_field_attack_without_battle(
                    previous_army, current_army, targets.get(target_cqi) or {}, targets_after.get(target_cqi) or {}
                ))
                if fact["battle_result"] == "target_retreated":
                    # The retreat changes who is close, so the Step 1 odds and support no longer apply.
                    target_now = targets_after[target_cqi]
                    fact["own_armies_nearby"] = _own_armies_near(next_briefing, target_now)
                    if target_now.get("assault_odds"):
                        fact["assault_odds"] = target_now["assault_odds"]
            stance = current_army.get("stance")
            stayed = _tiles_between(previous_army, current_army) == 0
            if stayed and fact["battle_result"] == "unconfirmed" and stance not in (None, "DEFAULT"):
                fact["attacker_stance"] = stance
        observations.append(fact)
    return observations


def reconcile_delayed_attacks(memory: dict[str, Any], state: dict[str, Any], faction_key: str) -> None:
    """Recheck recent attacks against fresh ownership and matching completed battles."""
    turn = state.get("turn")
    snapshot = memory.get("_prev_snapshot") or {}
    if not isinstance(turn, int) or snapshot.get("turn") != turn - 1:
        return
    prior_regions = snapshot.get("regions") or {}
    owned = {r["key"] for r in state.get("regions") or [] if r.get("key") and r.get("owner") == faction_key}
    new_regions = owned.difference(prior_regions)
    battles = [
        (event["battle"], event.get("region"), event.get("turn"))
        for event in state.get("recent_events") or []
        if isinstance(event.get("turn"), int)
        and turn - 2 <= event["turn"] <= turn
        and isinstance(event.get("battle"), dict)
    ]

    history = list(memory.get("combat_history") or [])
    for i in range(len(history) - 1, -1, -1):
        fact = history[i]
        issued = fact.get("turn") if isinstance(fact, dict) else None
        # A queued campaign attack can resolve on the issued turn (e.g. human battle popup) or the next turn.
        if not isinstance(issued, int) or not turn - 2 <= issued < turn or fact.get("captured"):
            continue
        region = fact.get("target_region")
        change: dict[str, Any] = {}
        prior_owner = fact.get("owner_after") or fact.get("owner_before")
        if (
            region in new_regions and prior_owner and prior_owner != faction_key
            and fact.get("battle_result") in ("unconfirmed", "victory")
            and not fact.get("army_no_longer_listed")
        ):
            change.update(captured=True, owner_after=faction_key)
            new_regions.remove(region)
        if fact.get("battle_result") == "unconfirmed" and fact.get("army_cqi") is not None:
            for j in range(len(battles) - 1, -1, -1):
                battle, event_region, event_turn = battles[j]
                if event_turn < issued:
                    continue
                if battle.get("attacker_cqi") != fact["army_cqi"]:
                    continue
                if region:
                    if region not in (battle.get("contested_region"), event_region):
                        continue
                elif fact.get("target_cqi") is None or fact["target_cqi"] != battle.get("defender_cqi"):
                    continue
                outcome = _battle_result(battle.get("attacker_battle_result"))
                if outcome:
                    change["battle_result"] = outcome
                    battles.pop(j)
                    break
        if change:
            resolved = {**fact, **change, "resolved_turn": turn}
            resolved.pop("stalled_attempts", None)
            resolved.pop("attempts_without_battle", None)
            if resolved.get("captured"):
                resolved.pop("owner_unchanged", None)
            history[i] = resolved
    memory["combat_history"] = history
