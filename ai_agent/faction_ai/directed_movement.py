"""Resolve remembered city and army destinations against the current campaign view."""

from __future__ import annotations

import math

from . import config
from .config import REINFORCEMENT_CANDIDATE_RADIUS, THREAT_1TURN_RADIUS
from .executor import validate_orders
from .terrain_map import TerrainMap, collect_astar_obstacles, exposed_move_tile, route_move_waypoints


GOAL_ORDERS = {"enter_settlement", "rally_with", "stage_near_settlement"}


def _xy(entry: dict) -> tuple[int, int] | None:
    x, y = entry.get("x"), entry.get("y")
    if type(x) in (int, float) and type(y) in (int, float) and 0 <= x <= 2000 and 0 <= y <= 2000:
        return round(x), round(y)
    return None


def _region_targets(briefing: dict) -> dict[str, dict]:
    """Own cities plus every visible foreign city.

    Foreign cities include those of factions we are not at war with yet: models stage an army
    outside a target before declaring war (live 2 Dec 2026: England at Caernarvon, Hungary at Suceava).
    """
    own = briefing["our_faction"]
    targets: dict[str, dict] = {}
    for faction in briefing.get("notable_factions") or []:
        if faction.get("key"):
            targets.update({r["key"]: {**r, "owner": faction["key"]} for r in faction.get("nearby_regions") or []})
    targets.update({r["key"]: {**r, "owner": own["key"]} for r in own.get("regions") or []})
    return targets


def _reach(kind: str, target_owner: str | None, own_key: str, campaign_name: str | None = None) -> float:
    """Distance at which a goal counts as staged: hostile cities refuse closer field moves."""
    if kind == "stage_near_settlement" and target_owner != own_key:
        return config.active_settlement_support_radius(campaign_name)
    return REINFORCEMENT_CANDIDATE_RADIUS


def _goal_target_rejection(kind: str, key: object, briefing: dict) -> str:
    """Say why a city goal target is not usable, so the model does not learn the wrong lesson."""
    if kind == "enter_settlement":
        return "enter_settlement requires one of your own settlements"
    return "movement goal requires an owned or visible hostile settlement"


def current_goals(goals: dict, briefing: dict) -> dict:
    """Drop destinations that have been reached or no longer match the army or target."""
    own = briefing.get("our_faction") or {}
    if not own.get("key") or not isinstance(goals, dict):
        return {}
    armies = {a["cqi"]: a for a in own.get("armies") or []}
    regions = _region_targets(briefing)
    active = {}
    for key, goal in goals.items():
        if not isinstance(goal, dict) or type(goal.get("cqi")) is not int:
            continue
        army = armies.get(goal["cqi"])
        if not army or army.get("force_cqi") != goal.get("force_cqi") or army.get("is_at_sea") or army.get("is_navy"):
            continue
        kind = goal.get("type")
        if kind == "rally_with":
            ally = armies.get(goal.get("target_cqi"))
            if (not ally or ally.get("force_cqi") != goal.get("target_force_cqi")
                    or ally.get("is_navy") or ally.get("is_at_sea")):
                continue
            here, there = _xy(army), _xy(ally)
        elif kind in ("enter_settlement", "stage_near_settlement"):
            region = regions.get(goal.get("target_region_key")) or {}
            if not region or region.get("owner") != goal.get("target_owner"):
                continue
            here, there = _xy(army), _xy(region)
            if kind == "enter_settlement":
                entered = army.get("in_settlement") and (
                    army.get("region_key") == goal["target_region_key"] or (here is not None and here == there)
                )
                if region.get("under_siege") or entered:
                    continue
        else:
            continue
        if (kind != "enter_settlement" and here and there
                and math.dist(here, there) <= _reach(kind, goal.get("target_owner"), own["key"], briefing.get("campaign_name"))):
            continue
        active[key] = goal
    return active


def resolve_orders(
    orders: list, briefing: dict, terrain: TerrainMap | None, goals: dict, *, resume: bool,
) -> tuple[list, list[dict], dict]:
    """Translate intent into the existing movement order and return its original destination."""
    own = briefing.get("our_faction") or {}
    armies = {a["cqi"]: a for a in own.get("armies") or []}
    regions = _region_targets(briefing)
    own_key = own["key"]
    explicit = {o["cqi"] for o in orders if isinstance(o, dict) and type(o.get("cqi")) is int}
    moving_types = GOAL_ORDERS | {"move_army", "attack_settlement", "attack_army"}
    conflicts_with_support = moving_types | {"disband_army", "disband_unit", "transfer_units"}
    if any(isinstance(o, dict) and o.get("support_cqis") for o in orders):
        currently_valid, _ = validate_orders(
            [o for o in orders if isinstance(o, dict) and isinstance(o.get("type"), str) and o["type"] not in GOAL_ORDERS],
            briefing, terrain_map=terrain,
        )
        supporters = {cqi for o in currently_valid for cqi in o.get("support_cqis") or []}
    else:
        supporters = set()
    if resume:
        orders = orders + [g for g in goals.values() if g["cqi"] not in explicit | supporters
                           and armies[g["cqi"]].get("can_move") is True
                           and not armies[g["cqi"]].get("is_besieging")
                           and (g["type"] == "enter_settlement" or not armies[g["cqi"]].get("needs_replenishment"))]
    moving = {o["cqi"] for o in orders if isinstance(o, dict) and type(o.get("cqi")) is int
              and isinstance(o.get("type"), str) and o["type"] in moving_types}
    reserved = {_xy(o) for o in orders if isinstance(o, dict) and o.get("type") == "move_army"}
    blocked, zoc = collect_astar_obstacles(briefing, own_key)
    city_tiles = {_xy(region) for region in regions.values()}
    translated, rejected, proposed = [], [], {}
    for order in orders:
        kind = order.get("type") if isinstance(order, dict) else None
        cqi = order.get("cqi") if isinstance(order, dict) else None
        if type(cqi) is int and cqi in supporters and isinstance(kind, str) and kind in conflicts_with_support:
            rejected.append({"order": order, "reason": "required attack supporter must keep its position and units this step"})
            continue
        if not isinstance(kind, str) or kind not in GOAL_ORDERS:
            translated.append(order)
            continue
        army = armies.get(cqi) if type(cqi) is int else None
        if not army or army.get("is_navy") or army.get("is_at_sea") or army.get("is_besieging"):
            rejected.append({"order": order, "reason": _not_a_land_army(order, army, regions, armies)})
            continue
        if cqi in proposed:
            rejected.append({"order": order, "reason": "duplicate movement goal for this army"})
            continue
        goal = {"type": kind, "cqi": cqi, "force_cqi": army.get("force_cqi")}
        if kind == "rally_with":
            target = order.get("target_cqi")
            anchor = armies.get(target) if type(target) is int else None
            if (not anchor or target == cqi or target in moving
                    or anchor.get("is_navy") or anchor.get("is_at_sea")):
                rejected.append({"order": order, "reason": "rally requires a friendly land army holding position this step"})
                continue
            goal.update(target_cqi=target, target_force_cqi=anchor.get("force_cqi"))
        else:
            key = order.get("target_region_key")
            anchor = regions.get(key) if isinstance(key, str) else None
            if not anchor or (kind == "enter_settlement" and anchor["owner"] != own_key):
                rejected.append({"order": order, "reason": _goal_target_rejection(kind, key, briefing)})
                continue
            goal.update(target_region_key=key, target_owner=anchor["owner"])
            if kind == "enter_settlement":
                proposed[cqi] = goal
                translated.append(order)
                continue

        center, start = _xy(anchor), _xy(army)
        if not terrain or center is None or start is None:
            rejected.append({"order": order, "reason": "rally requires known army positions and a terrain map"})
            continue
        reach = _reach(kind, goal.get("target_owner"), own_key, briefing.get("campaign_name"))
        if 0 < math.dist(start, center) <= reach and start not in zoc:
            rejected.append({"order": order, "reason": "army is already in the rally area"})
            continue
        if kind == "stage_near_settlement" and goal.get("target_owner") != own_key:
            # Inward-first adaptive ring: starts at (5.1, 5.8) and promotes to (7.28, 7.62) if the map's ZoC refuses.
            low, high = config.active_hostile_staging_ring(briefing.get("campaign_name"))
        else:
            low, high = 2.0, 5.0
        span = math.ceil(high)
        candidates = sorted(
            ((center[0] + dx, center[1] + dy) for dx in range(-span, span + 1) for dy in range(-span, span + 1)
             if low * low <= dx * dx + dy * dy <= high * high),
            key=lambda tile: (math.dist(start, tile), math.dist(center, tile)),
        )
        excluded = blocked | zoc | reserved | city_tiles
        free = [p for p in candidates if p not in excluded and terrain.is_land_passable(*p) and not terrain.is_water(*p)]
        # Winter/attrition tiles are allowed (a staging order is never refused for them); a dry tile is
        # only preferred when one exists, nearest first.
        free.sort(key=lambda p: exposed_move_tile(terrain, briefing, p))
        for tile in free[:8]:
            # A missing cached path is not proof of no path; the engine routes the raw tile itself.
            path = route_move_waypoints(terrain, briefing, own_key, start, tile) or []
            if not reserved.intersection(path):
                reserved.add(tile)
                reserved.update(path)
                goal["staging_xy"] = list(tile)
                proposed[cqi] = goal
                translated.append({"type": "move_army", "cqi": cqi, "x": tile[0], "y": tile[1],
                                   "reason": order.get("reason", "")})
                break
        else:
            rejected.append({"order": order, "reason": (
                f"no free tile was found {low:g}-{high:g} tiles from the target: each one is water, impassable, an "
                "enemy zone of control, or already taken; use move_army to a chosen land tile")})
    return translated, rejected, proposed


def _not_a_land_army(order: dict, army: dict | None, regions: dict, armies: dict) -> str:
    reason = "movement goal requires an available land army"
    if not army or army.get("is_besieging"):
        return reason
    region_key, target_cqi = order.get("target_region_key"), order.get("target_cqi")
    target = (regions.get(region_key) if isinstance(region_key, str) else None) or (
        armies.get(target_cqi) if type(target_cqi) is int else None) or {}
    place = f"; the target is at {_xy(target)}" if _xy(target) else ""
    return (f"{reason}: army {order.get('cqi')} is at sea. move_army works at sea, also towards a place that takes "
            f"several turns to reach{place}")


def validated_goals(proposed: dict, orders: list[dict]) -> dict:
    """Bind stored goals only to the actual validated move for each army."""
    selected = {}
    for order in orders:
        goal = proposed.get(order.get("cqi"))
        if order.get("type") != "move_army" or goal is None:
            continue
        if goal["type"] == "enter_settlement":
            matches = order.get("target_region_key") == goal["target_region_key"]
        else:
            matches = order.get("requested_xy", [order["x"], order["y"]]) == goal["staging_xy"]
        if matches:
            selected[goal["cqi"]] = goal
    return selected


def support_staged(outcomes: list[dict], goals: dict, briefing: dict, engaged: set[int]) -> list[dict]:
    """Offer a fresh planning step after observed staging if another army can exploit it."""
    own = briefing["our_faction"]
    if not own.get("at_war_with"):
        return []
    armies = {a["cqi"]: a for a in own.get("armies") or []}
    regions = _region_targets(briefing)
    ready = []
    for outcome in outcomes:
        cqi = outcome["cqi"]
        goal = goals.get(cqi)
        if (not goal or not outcome.get("writer_acknowledged") or not outcome.get("to_xy") or cqi not in armies
                or outcome.get("status") not in ("arrived", "arrived_nearby", "moved", "waypoint_reached")):
            continue
        kind = goal["type"]
        if kind == "stage_near_settlement" and goal["target_owner"] != own["key"]:
            target = regions.get(goal["target_region_key"]) or {}
            center = _xy(target)
            leads = armies.values()
            # The attacker reaches the city through its own attack order, so it need not stand in the ring.
            support_radius = config.active_settlement_support_radius(briefing.get("campaign_name"))
            lead_radius = THREAT_1TURN_RADIUS
        elif kind == "rally_with" and goal["target_cqi"] in armies:
            lead = armies[goal["target_cqi"]]
            center = _xy(lead)
            leads = [lead]
            support_radius = lead_radius = REINFORCEMENT_CANDIDATE_RADIUS
        else:
            continue
        support = _xy(armies[cqi])
        if not center or not support or math.dist(center, support) > support_radius:
            continue
        ready_leads = [
            {"cqi": a["cqi"], "xy": pos, "movement_remaining_pct": a.get("movement_remaining_pct")}
            for a in leads if a["cqi"] != cqi and a["cqi"] not in engaged
            and a.get("can_move") and a.get("stance") != "MARCH"
            and not (a.get("is_navy") or a.get("is_at_sea"))
            and (pos := _xy(a)) is not None and math.dist(center, pos) <= lead_radius
        ]
        if ready_leads:
            entry = {**goal, "observed_support_xy": support, "nearby_mobile_armies": ready_leads}
            if kind == "stage_near_settlement":
                entry["support_distance_to_target"] = round(math.dist(center, support), 1)
            ready.append(entry)
    return ready


def next_goal_leg(
    order: dict, army: dict, observed: dict, briefing: dict, terrain: TerrainMap | None,
    *, avoid: set[tuple[int, int]],
) -> tuple[dict, str] | None:
    """Continue once when the game confirms arrival at a waypoint and available movement."""
    end = observed.get("to_xy")
    sent = observed.get("dispatched_xy") or []
    destination = tuple(observed["requested_xy"])
    sent_tiles = {tuple(tile) for tile in sent}
    left = observed.get("movement_left_pct")
    if (terrain is None or end is None or tuple(end) not in sent_tiles
            or tuple(end) == destination or observed.get("from_xy") == end
            or not observed.get("writer_acknowledged") or type(left) not in (int, float)
            or (left <= 0 and not observed.get("movement_left_unreliable"))
            or observed.get("stance_after") not in ("DEFAULT", "MARCH")
            or army.get("is_at_sea") or army.get("is_navy") or army.get("is_besieging")):
        return None
    if observed.get("inside_settlement") or (army.get("needs_replenishment") and not order.get("target_region_key")):
        return None
    path = route_move_waypoints(terrain, briefing, briefing["our_faction"]["key"], tuple(end), destination)
    if not path or path[0] in avoid or path[0] in sent_tiles:
        return None
    x, y = path[0]
    retry = {**order, "x": x, "y": y, "requested_xy": list(destination)}
    retry.pop("waypoints", None)
    retry.pop("join_settlement", None)
    return retry, "next_waypoint"


def outer_staging_retry(
    order: dict, observed: dict, goal: dict | None, briefing: dict, terrain: TerrainMap | None,
    *, avoid: set[tuple[int, int]],
) -> tuple[dict, str] | None:
    """The closest reachable ring differs per city (7.3 tiles at Philippopolis, 9 at Eblana): step outward once."""
    own_key = (briefing.get("our_faction") or {}).get("key")
    if (not goal or goal.get("type") != "stage_near_settlement" or goal.get("target_owner") == own_key
            or terrain is None or observed.get("status") not in ("blocked", "writer_rejected")
            or observed.get("movement_left_pct") in (None, 0)):
        return None
    city = _xy(_region_targets(briefing).get(goal.get("target_region_key")) or {})
    here = observed.get("to_xy")
    if city is None or here is None:
        return None
    here = tuple(here)
    aimed = math.dist(city, tuple(order.get("requested_xy") or (order["x"], order["y"])))
    blocked, zoc = collect_astar_obstacles(briefing, own_key)
    outer_low, outer_high = config.HOSTILE_SETTLEMENT_STAGING_RING_OUTER
    if aimed < outer_low - 0.5:
        config.promote_hostile_staging_ring(briefing.get("campaign_name"))
        band_low, band_high = outer_low, outer_high
    else:
        band_low, band_high = aimed + 1.2, aimed + 3.0
    span = math.ceil(band_high)
    options = [
        (city[0] + dx, city[1] + dy) for dx in range(-span, span + 1) for dy in range(-span, span + 1)
        if band_low <= math.hypot(dx, dy) <= band_high
    ]
    options = [t for t in options if t not in avoid | blocked | zoc and t != here and terrain.is_land_passable(*t)
               and not terrain.is_water(*t)]
    if not options and band_high < aimed + 3.0:
        span2 = math.ceil(aimed + 3.0)
        options = [
            (city[0] + dx, city[1] + dy) for dx in range(-span2, span2 + 1) for dy in range(-span2, span2 + 1)
            if aimed + 1.2 <= math.hypot(dx, dy) <= aimed + 3.0
        ]
        options = [t for t in options if t not in avoid | blocked | zoc and t != here and terrain.is_land_passable(*t)
                   and not terrain.is_water(*t)]
    if not options:
        return None
    tile = min(options, key=lambda t: (math.dist(here, t), math.dist(city, t)))
    retry = {**order, "x": tile[0], "y": tile[1], "requested_xy": list(tile)}
    retry.pop("waypoints", None)
    retry.pop("join_settlement", None)
    return retry, "outer_staging_ring"
