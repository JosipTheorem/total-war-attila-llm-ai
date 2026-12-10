"""Record the observable effects of attacks independently of the planner's notes."""

from __future__ import annotations

import math
import re
from typing import Any


ATTACK_ORDERS = ("attack_army", "attack_settlement")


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
    targets = {
        army["cqi"]: army
        for faction in prev_briefing.get("notable_factions") or []
        for army in faction.get("nearby_armies") or []
    }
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
            if resolved.get("captured"):
                resolved.pop("owner_unchanged", None)
            history[i] = resolved
    memory["combat_history"] = history
