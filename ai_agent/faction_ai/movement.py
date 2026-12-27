"""Movement readback and one bounded recovery order for the held turn."""

from __future__ import annotations

import math
from typing import Any

from .executor import sw_write
from .terrain_map import TerrainMap, nearby_land_move, route_move_waypoints


MOVEMENT_ACTIONS = ("move_to", "join_garrison")


def read_move_positions(
    faction_key: str, turn: int, cqis: set[int], *, diagnostics: dict[str, Any] | None = None,
) -> tuple[dict[int, dict], str | None]:
    """Read only the characters that received movement orders."""
    command = sw_write.build_command(
        [{"type": "inspect", "character_cqi": cqi} for cqi in sorted(cqis)],
        turn_phase="immediate", faction_key=faction_key, lite_snap=True, skip_before=True,
    )
    details = diagnostics if diagnostics is not None else {}
    details.update(command_id=command["command_id"], turn_phase=command["turn_phase"], cqis=sorted(cqis))
    try:
        sw_write.write_command(command)
        receipt = sw_write.wait_for_result(command["command_id"], timeout_s=8.0)
    except (OSError, RuntimeError, TimeoutError, ValueError) as exc:
        details.update(status="timeout" if isinstance(exc, TimeoutError) else "probe_failed", error=str(exc))
        return {}, None
    after = receipt.get("after") or {}
    details.update(observed_turn=after.get("turn_number"), observed_faction=after.get("active_faction"),
                   observed_phase=after.get("active_phase"))
    if (
        after.get("turn_number") != turn or after.get("active_faction") != faction_key
        or after.get("is_player_turn") is True or (after.get("pending_battle") or {}).get("is_active") is True
    ):
        details["status"] = "turn_context_changed"
        return {}, None
    positions = {}
    for act in receipt.get("actions") or []:
        if act.get("ok"):
            character = (act.get("return_value") or {}).get("character") or {}
            if character.get("cqi") in cqis and character.get("faction") == faction_key and character.get("exists"):
                positions[character["cqi"]] = character
    details.update(status="observed" if positions.keys() == cqis else "missing_characters",
                   missing_cqis=sorted(cqis - positions.keys()))
    return positions, command["command_id"]


def _xy(character: dict[str, Any]) -> tuple[int, int] | None:
    x, y = character.get("x"), character.get("y")
    if isinstance(x, (int, float)) and isinstance(y, (int, float)):
        return round(x), round(y)
    return None


def move_readback(
    order: dict[str, Any],
    before: dict[str, Any],
    after: dict[str, Any] | None,
    *,
    dispatched: bool,
    sent: list[tuple[int, int]],
    retry_method: str | None = None,
) -> dict[str, Any]:
    """Compare observed position and AP without treating the writer ACK as arrival."""
    start = _xy(before)
    goal = tuple(order.get("requested_xy") or (order["x"], order["y"]))
    record = {
        "cqi": order["cqi"], "requested_xy": goal, "dispatched_xy": sent,
        "from_xy": start, "to_xy": None, "inside_settlement": None,
        "movement_before_pct": before.get("movement_remaining_pct"), "movement_left_pct": None,
        "movement_used_pct_points": None, "writer_acknowledged": dispatched,
        "status": "unverified" if dispatched else "writer_rejected",
    }
    city = order.get("target_region_key")
    if city:
        record["target_region_key"] = city
    if retry_method:
        record["retry_method"] = retry_method
    if order.get("terrain_fallback"):
        record["retry_method"] = "terrain_alternate"
    end = _xy(after or {})
    if not after or end is None:
        return record
    raw_spent = after.get("movement_percent")
    left = max(0, min(100, 100 - raw_spent)) if isinstance(raw_spent, (int, float)) else None
    previous = record["movement_before_pct"]
    stance = str(after.get("stance") or "").removeprefix("MILITARY_FORCE_ACTIVE_STANCE_TYPE_")
    stance_changed = bool(stance and before.get("stance") and stance != before["stance"])
    record.update(
        to_xy=end, inside_settlement=after.get("in_settlement"),
        movement_left_pct=left, movement_per_turn=after.get("movement_per_turn"),
        stance_after=stance or None,
    )
    if isinstance(previous, (int, float)) and left is not None and not stance_changed and left <= previous:
        record["movement_used_pct_points"] = previous - left
    if left == 0 and start is not None and end != start:
        # Live probes (1 Dec 2026): after a scripted move the engine often reports all movement spent
        # while the army can still walk further (Pal: read 0 left after 12 tiles, then walked 25 more).
        record["movement_left_unreliable"] = True
    if city and end == goal and after.get("in_settlement") is True:
        record["status"] = "entered_settlement"
    elif not city and end == goal:
        record["status"] = "arrived"
    elif (
        city and math.dist(end, goal) <= 6
        and isinstance(units_before := before.get("unit_count"), int) and isinstance(units_left := after.get("unit_count"), int)
        and units_left < units_before
    ):
        # Live 26 Dec 2026 (Dawnless Days): entering a city that already holds an army moves the units into that army.
        record.update(status="merged_into_city_army", units_before=units_before, units_left=units_left)
    elif city and math.dist(end, goal) <= 6:
        record["status"] = "settlement_not_entered"
    elif start is None:
        record["status"] = "unverified"
    elif end == start:
        record["status"] = "blocked" if dispatched else "writer_rejected"
    elif city:
        record["status"] = "approaching_settlement"
    elif sent and end == sent[-1]:
        record["status"] = "arrived_nearby" if retry_method or order.get("terrain_fallback") else "waypoint_reached"
    else:
        record["status"] = "moved"
    return record


def recovery_order(
    order: dict[str, Any],
    before: dict[str, Any],
    observed: dict[str, Any],
    briefing: dict[str, Any],
    terrain: TerrainMap | None,
    *,
    avoid: set[tuple[int, int]],
) -> tuple[dict[str, Any], str] | None:
    """Choose one alternative when the same army can still move."""
    left = observed.get("movement_left_pct")
    start = observed.get("to_xy")
    may_move = isinstance(left, (int, float)) and (left > 0 or observed.get("movement_left_unreliable"))
    if not may_move or start is None:
        return None
    if observed.get("stance_after") not in ("DEFAULT", "MARCH") or before.get("is_navy") or before.get("is_at_sea"):
        return None
    goal = observed["requested_xy"]
    sent = observed["dispatched_xy"]
    own_key = str((briefing.get("our_faction") or {}).get("key") or "")
    if observed.get("status") == "merged_into_city_army":
        return None
    if order.get("join_settlement") and start != goal:
        if start != observed["from_xy"]:
            return None  # on its way: the order is repeated next turn
        # The game ignored the order: walk towards the city by coordinates instead.
        path = (route_move_waypoints(terrain, briefing, own_key, start, goal) if terrain else None) or [goal]
        retry = {**order, "x": path[0][0], "y": path[0][1], "requested_xy": list(goal), "waypoints": [list(p) for p in path]}
        retry.pop("join_settlement")
        return retry, "settlement_coordinates"
    if terrain is None or observed["status"] not in ("blocked", "writer_rejected", "settlement_not_entered"):
        return None
    aim = sent[-1] if sent else goal
    if terrain.is_open_sea(*goal) or terrain.is_open_sea(*aim):
        return None
    alternate = nearby_land_move(
        terrain, briefing, own_key, start, aim,
        avoid=avoid | set(sent),
    )
    if alternate is None:
        return None
    retry = {**order, "x": alternate[0], "y": alternate[1], "requested_xy": list(goal)}
    retry.pop("waypoints", None)
    retry.pop("join_settlement", None)
    return retry, "nearby_land_tile"
