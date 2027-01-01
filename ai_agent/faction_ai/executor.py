"""Validate AI orders against the briefing and translate them into state_writer commands."""

from __future__ import annotations

from contextlib import nullcontext
import math
import time
from pathlib import Path
from typing import Any

import app_paths

app_paths.ensure_runtime_sys_paths()
REPO_ROOT = app_paths.bundle_root()
STATE_WRITER_DIR = app_paths.state_writer_dir()

import write as sw_write  # noqa: E402
from . import config, settle
from .prompt_format import MAX_RECRUIT_COUNT, expand_recruit_counts
from .terrain_map import (
    TerrainMap, check_cross_sea_embark, city_approach_tiles, collect_astar_obstacles,
    nearby_land_move, nearest_boarding_tile, route_move_waypoints,
)
from .telemetry import TurnTiming

STANCE_MAP = {
    "DEFAULT": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT",
    "SET_CAMP": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_SET_CAMP",
    "MUSTER": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_MUSTER",
    "MARCH": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_MARCH",
    "AMBUSH": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_AMBUSH",
    "RAIDING": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_LAND_RAID",
}
HORDE_CAMP_STANCE_KEY = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_SETTLE"

ARMY_ORDER_TYPES = (
    "move_army",
    "enter_settlement",
    "attack_settlement",
    "attack_army",
    "set_stance",
    "hold",
    "recruit_unit",
    "maintain_siege",
    "build_siege_equipment",
    "appoint_general",
    "disband_unit",
    "disband_army",
    "merge_units",
    "transfer_units",
)
CITY_ORDER_TYPES = ("construct_building", "repair_building", "dismantle_building")
# Rejection reason for city orders when Attila's own AI manages construction (no follow-up call is spent on it).
NATIVE_CONSTRUCTION_REJECT_REASON = "construction is managed by Attila's native AI for this faction"
FORCE_ORDER_TYPES = ("raise_army",)


DIPLOMACY_ORDER_TYPES = ("declare_war", "offer_peace", "propose_deal", "break_treaty")
MAX_TRANSFER_DISTANCE = 8.0
MUSTER_CONFIRM_TIMEOUT_S = 4.0
# An attack sent together with a stance reset is ignored: the engine applies the stance 1-2 ticks later.
STANCE_RESET_POLL_S = 0.15
STANCE_RESET_POLLS = 4
# Multiple cm.attack() calls in one Lua tick drop earlier attacks; separate them across ticks.
ATTACK_BATCH_GAP_S = 0.35

_TREATY_ALIASES = {
    "trade": "trade_agreement",
    "trade_agreement": "trade_agreement",
    "nap": "non_aggression_pact",
    "non_aggression": "non_aggression_pact",
    "non_aggression_pact": "non_aggression_pact",
    "defensive_alliance": "defensive_alliance",
    "military_alliance": "military_alliance",
    "military_access": "military_access",
    "peace": "peace",
    "peace_treaty": "peace",
    "tributary": "make_tributary",
    "make_tributary": "make_tributary",
    "vassal": "make_tributary",
    "payments": "payments",
    "gold": "payments",
}

_BREAK_TREATY_ACTIONS = {
    "non_aggression_pact": "force_break_non_aggression_pact",
    "nap": "force_break_non_aggression_pact",
    "non_aggression": "force_break_non_aggression_pact",
    "defensive_alliance": "force_break_defensive_alliance",
    "military_alliance": "force_break_military_alliance",
    "alliance": "force_break_alliance",
}


def _is_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def deal_action_tokens(order: dict[str, Any]) -> list[str]:
    raw = order.get("actions")
    if raw is None:
        raw = order.get("treaty")
    if isinstance(raw, str):
        raw = raw.split(",")
    if not isinstance(raw, list):
        return []
    return [str(term).strip().lower() for term in raw if str(term).strip()]


def deal_signature(order: dict[str, Any]) -> tuple[str, tuple[str, ...], int, int] | None:
    target = order.get("target_faction_key")
    offer, demand = order.get("offer_gold", 0), order.get("demand_gold", 0)
    if not isinstance(target, str) or not _is_int(offer) or not _is_int(demand) or min(offer, demand) < 0:
        return None
    terms = deal_action_tokens(order)
    if any(term not in _TREATY_ALIASES for term in terms):
        return None
    return target, tuple(sorted({_TREATY_ALIASES[term] for term in terms})), offer, demand


def _is_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _army_has_siege_engines(army: dict[str, Any]) -> bool:
    """Return True if an army contains artillery or siege units able to assault walled cities immediately."""
    roles = army.get("role_summary") or {}
    for role_key, count in roles.items():
        if (count or 0) > 0 and any(tok in str(role_key).lower() for tok in ("artillery", "siege")):
            return True
    siege_tokens = ("onager", "trebuchet", "catapult", "ballista", "bombard", "cannon", "mangonel", "siege")
    comp = army.get("composition") or {}
    for ukey, count in comp.items():
        if (count or 0) > 0 and any(tok in str(ukey).lower() for tok in siege_tokens):
            return True
    for unit in army.get("units") or []:
        if isinstance(unit, dict) and any(tok in str(unit.get("key") or "").lower() for tok in siege_tokens):
            return True
    return False


def _parse_siege_equipment_spec(order: dict[str, Any]) -> str:
    raw = order.get("equipment") if order.get("equipment") is not None else order.get("item_key")
    if isinstance(raw, list):
        parts = [str(item).strip() for item in raw if str(item).strip()]
        return ",".join(parts) if parts else "auto"
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return "auto"


def _extract_unit_selector(
    order: dict[str, Any],
    *,
    min_count: int = 1,
    max_count: int = 20,
) -> tuple[dict[str, Any] | None, str | None]:
    """Parse unit_cqis / unit_indices / unit_keys uniformly into a state_writer selector."""
    raw_cqis = order.get("unit_cqis")
    if raw_cqis is None and order.get("unit_cqi") is not None:
        raw_cqis = [order.get("unit_cqi")]
    if isinstance(raw_cqis, list) and raw_cqis:
        if not all(_is_int(v) for v in raw_cqis):
            return None, "unit_cqis must be integers"
        if len(raw_cqis) < min_count or len(raw_cqis) > max_count:
            return None, f"expected {min_count}..{max_count} unit_cqis"
        return {"unit_cqis": list(raw_cqis)}, None

    raw_idxs = order.get("unit_indices")
    if raw_idxs is None and order.get("unit_index") is not None:
        raw_idxs = [order.get("unit_index")]
    if isinstance(raw_idxs, list) and raw_idxs:
        if not all(_is_int(v) and v >= 0 for v in raw_idxs):
            return None, "unit_indices must be non-negative integers"
        if len(raw_idxs) < min_count or len(raw_idxs) > max_count:
            return None, f"expected {min_count}..{max_count} unit_indices"
        return {"unit_indices": list(raw_idxs)}, None

    raw_keys = order.get("unit_keys")
    if raw_keys is None and isinstance(order.get("unit_key"), str) and order["unit_key"].strip():
        raw_keys = [order["unit_key"].strip()]
    if isinstance(raw_keys, list) and raw_keys:
        if not all(isinstance(v, str) and v.strip() for v in raw_keys):
            return None, "unit_keys must be non-empty strings"
        if len(raw_keys) < min_count or len(raw_keys) > max_count:
            return None, f"expected {min_count}..{max_count} unit_keys"
        return {"unit_keys": [v.strip() for v in raw_keys]}, None

    return None, "requires unit_cqis, unit_indices, or unit_keys"


def _expand_army_cards(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Expand grouped unit-card entries back into per-card records for validation."""
    expanded: list[dict[str, Any]] = []
    for c in cards:
        if not isinstance(c, dict):
            continue
        indices = c.get("indices")
        if isinstance(indices, list) and indices:
            cqis = c.get("cqis") if isinstance(c.get("cqis"), list) else []
            for pos, idx_val in enumerate(indices):
                card: dict[str, Any] = {"idx": idx_val, "key": c.get("key"), "pct": c.get("pct")}
                if pos < len(cqis) and cqis[pos] is not None:
                    card["cqi"] = cqis[pos]
                if c.get("cmd"):
                    card["cmd"] = True
                expanded.append(card)
        else:
            expanded.append(c)
    return expanded


def _match_army_units(army: dict[str, Any], selector: dict[str, Any]) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Validate selected cards against `army['units']` when present; return matched entries."""
    raw_cards = army.get("units")
    if not isinstance(raw_cards, list) or not raw_cards:
        return None, None
    cards = _expand_army_cards(raw_cards)
    matched: list[dict[str, Any]] = []
    used: set[int] = set()
    if "unit_cqis" in selector:
        for tcqi in selector["unit_cqis"]:
            hit = next(((i, c) for i, c in enumerate(cards) if c.get("cqi") == tcqi and i not in used), None)
            if hit is None:
                return None, f"unit_cqi {tcqi} not found in army {army.get('cqi')}"
            idx_i, card = hit
            used.add(idx_i)
            matched.append(card)
    elif "unit_indices" in selector:
        for tidx in selector["unit_indices"]:
            hit = next(((i, c) for i, c in enumerate(cards) if c.get("idx", i) == tidx and i not in used), None)
            if hit is None:
                return None, f"unit_index {tidx} out of range for army {army.get('cqi')}"
            idx_i, card = hit
            used.add(idx_i)
            matched.append(card)
    elif "unit_keys" in selector:
        for tkey in selector["unit_keys"]:
            cands = [(i, c) for i, c in enumerate(cards) if c.get("key") == tkey and i not in used and not c.get("cmd")]
            if not cands:
                return None, f"non-commander unit_key {tkey!r} not found in army {army.get('cqi')}"
            cands.sort(key=lambda ic: (float(ic[1].get("pct") or 100.0), ic[0]))
            idx, card = cands[0]
            used.add(idx)
            matched.append(card)
    return matched, None


def _validate_candidate_choice(
    order: dict[str, Any],
    force_mgmt: dict[str, Any] | None,
    remaining_treasury: int,
    *,
    exclude_cqi: int | None = None,
) -> tuple[int | None, int | None, int, str | None]:
    """Validate optional candidate_cqi/candidate_index against force_management and treasury."""
    cand_cqi = order.get("candidate_cqi")
    cand_idx = order.get("candidate_index")
    if cand_cqi is not None and not _is_int(cand_cqi):
        return None, None, 0, "candidate_cqi must be an integer"
    if cand_idx is not None and (not _is_int(cand_idx) or cand_idx < 0):
        return None, None, 0, "candidate_index must be a non-negative integer"
    if not isinstance(force_mgmt, dict):
        return cand_cqi, cand_idx, 0, None

    cands = force_mgmt.get("candidates")
    if not isinstance(cands, list):
        return cand_cqi, cand_idx, 0, None

    chosen: dict[str, Any] | None = None
    if isinstance(cand_cqi, int) and cand_cqi > 0:
        chosen = next((c for c in cands if c.get("character_cqi") == cand_cqi), None)
        if chosen is None:
            return None, None, 0, f"candidate_cqi {cand_cqi} not in force_management.candidates"
    elif isinstance(cand_idx, int):
        chosen = next((c for c in cands if c.get("index") == cand_idx), None)
        if chosen is None:
            return None, None, 0, f"candidate_index {cand_idx} not in force_management.candidates"
    else:
        chosen = next(
            (
                c
                for c in cands
                if (int(c.get("flags") or 0) & 1) == 0
                and int(c.get("cost") or 0) <= remaining_treasury
                and (exclude_cqi is None or c.get("character_cqi") != exclude_cqi)
            ),
            None,
        )
        if chosen is None:
            return None, None, 0, f"no affordable general candidate available (treasury={remaining_treasury})"

    if exclude_cqi is not None and chosen.get("character_cqi") == exclude_cqi:
        return None, None, 0, f"candidate {exclude_cqi} already commands army {exclude_cqi}"
    if (int(chosen.get("flags") or 0) & 1) != 0:
        return None, None, 0, "selected general candidate is unavailable (flags != 0)"
    cost = int(chosen.get("cost") or 0)
    if cost > remaining_treasury:
        return None, None, 0, f"insufficient treasury ({remaining_treasury} < cost {cost}) for general candidate"
    return (
        chosen.get("character_cqi") if isinstance(chosen.get("character_cqi"), int) and chosen["character_cqi"] > 0 else cand_cqi,
        chosen.get("index") if isinstance(chosen.get("index"), int) else cand_idx,
        cost,
        None,
    )


def _attack_support_error(
    order: dict[str, Any],
    own_armies: dict[int, dict[str, Any]],
    attacker: dict[str, Any],
    target_xy: tuple[float, float] | None,
    radius: float = config.REINFORCEMENT_CANDIDATE_RADIUS,
) -> str | None:
    """Check explicitly requested reinforcements against current reported positions."""
    cqis = order.get("support_cqis", [])
    if not isinstance(cqis, list) or any(not _is_int(cqi) or cqi == order["cqi"] for cqi in cqis):
        return "support_cqis must be a list of integer friendly army CQIs other than the attacker"
    if not cqis:
        return None
    if target_xy is None:
        return "cannot verify support_cqis without the target's coordinates"
    for cqi in cqis:
        supporter = own_armies.get(cqi) or {}
        x, y = supporter.get("x"), supporter.get("y")
        if (
            not (_is_number(x) and _is_number(y))
            or bool(supporter.get("is_navy")) != bool(attacker.get("is_navy"))
            or bool(supporter.get("is_at_sea")) != bool(attacker.get("is_at_sea"))
        ):
            return f"required support army {cqi} is not verified within reinforcement range; stage it and recheck before attacking"
        distance = math.hypot(x - target_xy[0], y - target_xy[1])
        if distance > radius:
            return (f"required support army {cqi} is not verified within reinforcement range: it is {distance:.1f} tiles "
                    f"from the target and must be within {radius:.1f}; stage it and recheck before attacking")
    return None


_ACTING_ORDERS = ("move_army", "enter_settlement", "rally_with", "stage_near_settlement", "attack_army", "attack_settlement")
_RESTING_STANCES = ("MUSTER", "SET_CAMP", "AMBUSH", "RAIDING")


def acting_cqis(orders: list[Any]) -> set[int]:
    """Armies with a move or attack among these orders."""
    return {o["cqi"] for o in orders if isinstance(o, dict) and o.get("type") in _ACTING_ORDERS and _is_int(o.get("cqi"))}


def split_later_orders(orders: list[Any]) -> tuple[list[Any], list[dict[str, Any]]]:
    """Recruits and resting stances of armies that also move or attack: they run after that move or attack."""
    acting = acting_cqis(orders)
    now, later = [], []
    for order in orders:
        waits = isinstance(order, dict) and _is_int(order.get("cqi")) and order["cqi"] in acting and (
            order.get("type") == "recruit_unit"
            or (order.get("type") == "set_stance" and str(order.get("stance") or "").strip().upper() in _RESTING_STANCES)
        )
        (later if waits else now).append(order)
    return now, later


def recruit_cost(orders: list[dict[str, Any]], briefing: dict[str, Any]) -> int:
    """Gold the recruits among these orders will need, by the highest listed price of each unit."""
    prices: dict[str, int] = {}
    for army in (briefing.get("our_faction") or {}).get("armies") or []:
        for option in army.get("recruit_options") or []:
            key = option.get("unit_key")
            prices[key] = max(prices.get(key, 0), int(option.get("cost") or 0))
    recruits = [o for o in expand_recruit_counts(orders) if isinstance(o, dict) and o.get("type") == "recruit_unit"]
    return sum(prices.get(o["unit_key"], 0) for o in recruits if isinstance(o.get("unit_key"), str))


def _step_aside(army: dict[str, Any], briefing: dict[str, Any], terrain_map: TerrainMap | None) -> tuple[int, int] | None:
    """A free land tile next to a field army, or None when it stands in a city, at sea, in a siege, or cannot move."""
    if (army.get("in_settlement") or army.get("is_navy") or army.get("is_at_sea") or army.get("is_besieging")
            or not army.get("can_move")
            or str(army.get("stance") or "").upper() in ("MUSTER", "SET_CAMP", "AMBUSH", "RAIDING")
            or not (_is_number(army.get("x")) and _is_number(army.get("y")))):
        return None
    x, y = int(round(army["x"])), int(round(army["y"]))
    own = briefing.get("our_faction") or {}
    taken = {
        (int(round(o["x"])), int(round(o["y"])))
        for group in (own, *(briefing.get("notable_factions") or []))
        for field in ("armies", "regions", "nearby_armies", "nearby_regions")
        for o in group.get(field) or [] if isinstance(o, dict) and _is_number(o.get("x")) and _is_number(o.get("y"))
    }
    for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, 1), (-1, 1), (1, -1)):
        tile = (x + dx, y + dy)
        if tile not in taken and (terrain_map is None or (
            terrain_map.is_land_passable(*tile) and not terrain_map.is_water(*tile)
        )):
            return tile
    return None


def validate_orders(
    orders: list[dict[str, Any]],
    briefing: dict[str, Any],
    *,
    terrain_map: TerrainMap | None = None,
    recruits_already_queued: dict[int, int] | None = None,
    directed_goal_cqis: set[int] | None = None,
    native_construction: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return `(valid_orders, rejected_orders)` checked against `briefing`.

    With `native_construction` (or a briefing marked `native_construction`) every city order is refused.
    """
    native_construction = native_construction or bool(briefing.get("native_construction"))
    orders = expand_recruit_counts(orders)
    own = briefing.get("our_faction") or {}
    own_key = own.get("key")
    player_key = briefing.get("player_faction_key")
    remaining_treasury = int(own.get("treasury") or 0)

    own_armies = {a["cqi"]: a for a in own.get("armies") or [] if _is_int(a.get("cqi"))}
    own_regions = {r["key"]: r for r in own.get("regions") or [] if r.get("key")}
    city_at = {
        (int(round(r["x"])), int(round(r["y"]))): key
        for key, r in own_regions.items() if _is_number(r.get("x")) and _is_number(r.get("y"))
    }
    effective_war = set(own.get("at_war_with") or [])
    force_mgmt = own.get("force_management") if isinstance(own.get("force_management"), dict) else None
    raised_count = 0
    raised_regions: set[str] = set()

    notable_by_key = {f["key"]: f for f in briefing.get("notable_factions") or [] if f.get("key")}
    for fkey, fac in notable_by_key.items():
        if fac.get("relation") == "at_war" or "rebel" in str(fkey).lower():
            effective_war.add(fkey)
    target_region_owners: dict[str, str] = {}
    target_region_walled: dict[str, bool] = {}
    target_port_regions: set[str] = set()
    target_region_besieged: dict[str, bool] = {}
    target_region_garrison: dict[str, int] = {}
    target_region_coords: dict[str, tuple[float, float]] = {}
    target_army_owners: dict[int, str] = {}
    target_army_info: dict[int, dict[str, Any]] = {}
    for fkey, fac in notable_by_key.items():
        for reg in fac.get("nearby_regions") or []:
            if reg.get("key"):
                rkey = reg["key"]
                target_region_owners[rkey] = fkey
                target_region_walled[rkey] = bool(reg.get("is_walled"))
                if reg.get("has_port"):
                    target_port_regions.add(rkey)
                target_region_besieged[rkey] = bool(reg.get("under_siege"))
                if reg.get("garrison_unit_count") is not None:
                    target_region_garrison[rkey] = int(reg.get("garrison_unit_count") or 0)
                if _is_number(reg.get("x")) and _is_number(reg.get("y")):
                    target_region_coords[rkey] = (float(reg["x"]), float(reg["y"]))
        for army in fac.get("nearby_armies") or []:
            if _is_int(army.get("cqi")):
                target_army_owners[army["cqi"]] = fkey
                target_army_info[army["cqi"]] = army

    # Process diplomacy orders first (break_treaty before declare_war on the same target) so same-turn betrayals & attacks validate cleanly.
    war_targets = {
        o.get("target_faction_key")
        for o in orders
        if isinstance(o, dict) and o.get("type") == "declare_war" and isinstance(o.get("target_faction_key"), str)
    }

    # A city holds one army: a second one entering has its units moved into the first by the game.
    city_holder = {
        str(a["region_key"]): c for c, a in own_armies.items()
        if a.get("in_settlement") and a.get("region_key") in own_regions and not a.get("is_navy")
    }
    holder_cqis = set(city_holder.values())

    def _order_priority(item: tuple[int, Any]) -> tuple[int, int, int]:
        idx, raw = item
        if isinstance(raw, dict):
            ot = raw.get("type")
            tk = raw.get("target_faction_key")
            if ot == "break_treaty" and isinstance(tk, str) and tk in war_targets:
                return (0, 0, idx)
            if ot == "hold":
                return (4, 0, idx)
            if isinstance(ot, str) and ot in DIPLOMACY_ORDER_TYPES:
                return (1, 0, idx)
            if ot == "set_stance" and str(raw.get("stance") or "").strip().upper() in ("DEFAULT", "MARCH"):
                return (2, 0, idx)
            # Disbands run before the other army/region orders, so a raise_army later in the
            # same batch can use the army-cap slot the disband frees, in validation and in game.
            if ot == "disband_army":
                return (3, 0, idx)
            # Validate city-holder departures before another army attempts to enter that city.
            if raw.get("cqi") in holder_cqis and ot in ("move_army", "attack_army", "attack_settlement"):
                return (3, 1, idx)
            if ot == "enter_settlement":
                return (3, 3, idx)
        return (3, 2, idx)

    ordered = sorted(enumerate(orders), key=_order_priority)

    valid: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    seen_cqis: set[int] = set()
    moved_cqis: set[int] = set()
    merged_tokens_by_cqi: dict[int, set[tuple[str, Any]]] = {}
    merged_cqis: set[int] = set()
    roster_mutated_cqis: set[int] = set()
    moved_or_attacked_cqis: set[int] = set()
    transfer_dst_cqis: set[int] = set()
    recruit_counts: dict[int, int] = {}
    muster_cqis: set[int] = set()
    stance_reset_to_default: set[int] = set()
    stance_set_to_march: set[int] = set()
    stance_changed_cqis: set[int] = set()
    seen_slots: set[tuple[str, int]] = set()
    seen_diplomacy_targets: dict[str, str] = {}
    seen_broken_treaties: set[tuple[str, str]] = set()

    for _, order in ordered:
        if not isinstance(order, dict):
            rejected.append({"order": order, "reason": "order is not an object"})
            continue

        otype = order.get("type")
        if otype == "upgrade_building":
            otype = "construct_building"
        if otype == "offer_peace" and (order.get("offer_gold") or order.get("demand_gold")):
            otype = "propose_deal"  # only a deal can carry the gold
            order = {**order, "type": otype, "actions": ["peace"]}

        if otype in DIPLOMACY_ORDER_TYPES:
            target = order.get("target_faction_key")
            if not isinstance(target, str) or not target or target == own_key:
                rejected.append({"order": order, "reason": f"invalid target_faction_key {target!r}"})
                continue
            prev_dip = seen_diplomacy_targets.get(target)
            allow_after_break = prev_dip == "break_treaty" and otype in ("break_treaty", "declare_war")
            if prev_dip is not None and not allow_after_break:
                rejected.append({"order": order, "reason": f"duplicate diplomacy order for {target!r}"})
                continue
            if target not in notable_by_key and target not in effective_war:
                rejected.append({"order": order, "reason": f"target_faction_key {target!r} not in briefing"})
                continue

            if otype == "declare_war":
                if target == config.PEACEFUL_OBSERVER_FACTION:
                    rejected.append({"order": order, "reason": "war with this faction is unavailable under the campaign rules"})
                    continue
                if target in effective_war:
                    rejected.append({"order": order, "reason": f"already at war with {target!r}"})
                    continue
                effective_war.add(target)
                seen_diplomacy_targets[target] = "declare_war"
                valid.append(
                    {
                        "type": "declare_war",
                        "target_faction_key": target,
                        "reason": order.get("reason", ""),
                    }
                )
            elif otype == "offer_peace":
                if target not in effective_war:
                    rejected.append({"order": order, "reason": f"not at war with {target!r}"})
                    continue
                effective_war.discard(target)
                seen_diplomacy_targets[target] = "offer_peace"
                valid.append(
                    {
                        "type": "offer_peace",
                        "target_faction_key": target,
                        "is_human_target": target == player_key,
                        "reason": order.get("reason", ""),
                    }
                )
            elif otype == "propose_deal":
                tok_list = deal_action_tokens(order)

                norm_acts: list[str] = []
                bad_tok: str | None = None
                for tok in tok_list:
                    canon = _TREATY_ALIASES.get(tok)
                    if not canon:
                        bad_tok = tok
                        break
                    if canon not in norm_acts:
                        norm_acts.append(canon)
                if bad_tok is not None:
                    rejected.append({"order": order, "reason": f"unsupported treaty token {bad_tok!r}"})
                    continue

                offer_gold = order.get("offer_gold", 0)
                demand_gold = order.get("demand_gold", 0)
                if not _is_int(offer_gold) or offer_gold < 0 or not _is_int(demand_gold) or demand_gold < 0:
                    rejected.append({"order": order, "reason": "offer_gold and demand_gold must be non-negative integers"})
                    continue
                if offer_gold > 0 and demand_gold > 0:
                    rejected.append({"order": order, "reason": "cannot both offer_gold and demand_gold in one deal"})
                    continue
                if "payments" in norm_acts and offer_gold == 0 and demand_gold == 0:
                    rejected.append({"order": order, "reason": "payments requires a positive offer_gold or demand_gold"})
                    continue
                if not norm_acts and offer_gold == 0 and demand_gold == 0:
                    rejected.append({"order": order, "reason": "propose_deal requires actions/treaty or gold"})
                    continue
                if offer_gold > remaining_treasury:
                    rejected.append({"order": order, "reason": f"insufficient treasury ({remaining_treasury} < {offer_gold}) for offer_gold"})
                    continue
                at_war = target in effective_war
                if "peace" in norm_acts and not at_war:
                    rejected.append({"order": order, "reason": f"cannot propose peace when not at war with {target!r}"})
                    continue
                if at_war and "peace" not in norm_acts:
                    rejected.append({"order": order, "reason": f"at war with {target!r}; include 'peace' in deal actions"})
                    continue

                had_treaty_actions = any(a != "payments" for a in norm_acts)
                active_with_target = set((notable_by_key.get(target) or {}).get("treaties_with_us") or [])
                if target in (own.get("trading_with") or []):
                    active_with_target.add("trade_agreement")
                if active_with_target:
                    filtered_acts = [a for a in norm_acts if a not in active_with_target]
                    removed = [a for a in norm_acts if a in active_with_target]
                    if removed and not any(a != "payments" for a in filtered_acts) and (
                        had_treaty_actions or (offer_gold == 0 and demand_gold == 0)
                    ):
                        rejected.append(
                            {
                                "order": order,
                                "reason": f"treaty {removed} already active with {target!r}",
                            }
                        )
                        continue
                    norm_acts = filtered_acts

                target_info = notable_by_key.get(target) or {}
                cannot_trade_target = (
                    bool(own.get("trade_route_limit_reached"))
                    or target_info.get("can_trade") is False
                    or (
                        isinstance(target_info.get("total_regions"), int)
                        and target_info["total_regions"] > 0
                        and not target_info.get("can_trade")
                    )
                )
                if isinstance(own.get("verified_trade_partners"), list):
                    cannot_trade_target = target not in own["verified_trade_partners"]
                if "trade_agreement" in norm_acts and cannot_trade_target:
                    filtered_trade = [a for a in norm_acts if a != "trade_agreement"]
                    if not any(a != "payments" for a in filtered_trade) and (
                        had_treaty_actions or (offer_gold == 0 and demand_gold == 0)
                    ):
                        reason_msg = (
                            f"own faction trade_route_limit_reached; cannot propose trade_agreement with {target!r}"
                            if own.get("trade_route_limit_reached") and "verified_trade_partners" not in own
                            else f"trade_agreement unavailable with {target!r} (can_trade=false)"
                        )
                        rejected.append({"order": order, "reason": reason_msg})
                        continue
                    norm_acts = filtered_trade

                remaining_treasury -= offer_gold
                seen_diplomacy_targets[target] = "propose_deal"
                valid.append(
                    {
                        "type": "propose_deal",
                        "target_faction_key": target,
                        "actions": norm_acts,
                        "offer_gold": offer_gold,
                        "demand_gold": demand_gold,
                        "is_human_target": target == player_key,
                        "reason": order.get("reason", ""),
                    }
                )
            elif otype == "break_treaty":
                treaty_tok = str(order.get("treaty") or "").strip().lower()
                lua_type = _BREAK_TREATY_ACTIONS.get(treaty_tok)
                if not lua_type:
                    rejected.append({"order": order, "reason": f"unsupported break_treaty type {order.get('treaty')!r}"})
                    continue
                if (target, lua_type) in seen_broken_treaties:
                    rejected.append({"order": order, "reason": f"duplicate break_treaty {treaty_tok!r} for {target!r}"})
                    continue
                seen_broken_treaties.add((target, lua_type))
                seen_diplomacy_targets[target] = "break_treaty"
                valid.append(
                    {
                        "type": "break_treaty",
                        "target_faction_key": target,
                        "treaty": treaty_tok,
                        "state_writer_type": lua_type,
                        "reason": order.get("reason", ""),
                    }
                )
            continue

        if otype in CITY_ORDER_TYPES and native_construction:
            rejected.append({"order": order, "reason": NATIVE_CONSTRUCTION_REJECT_REASON})
            continue

        if otype in CITY_ORDER_TYPES:
            rkey = order.get("region_key")
            sidx = order.get("slot_index")
            if not isinstance(rkey, str) or rkey not in own_regions:
                rejected.append({"order": order, "reason": f"unknown or unowned region_key {rkey!r}"})
                continue
            if not _is_int(sidx):
                rejected.append({"order": order, "reason": f"slot_index must be an integer, got {sidx!r}"})
                continue
            reg = own_regions[rkey]
            slots = reg.get("slots") or []
            slot_by_idx = {
                int(sl["slot_index"]): sl
                for sl in slots
                if isinstance(sl, dict) and _is_int(sl.get("slot_index"))
            }
            known_indices = set(slot_by_idx.keys()) | {
                int(opt["slot_index"])
                for opt in (reg.get("build_options") or [])
                if isinstance(opt, dict) and _is_int(opt.get("slot_index"))
            }
            if sidx < 0 or (known_indices and sidx not in known_indices and otype != "construct_building"):
                rejected.append({"order": order, "reason": f"slot_index {sidx} out of range for {rkey}"})
                continue
            if (rkey, sidx) in seen_slots:
                rejected.append({"order": order, "reason": f"duplicate building order for {rkey}:{sidx}"})
                continue

            if otype == "construct_building":
                bkey = order.get("building_key")
                matching_opt = next(
                    (
                        opt
                        for opt in (reg.get("build_options") or [])
                        if opt.get("slot_index") == sidx and opt.get("building_key") == bkey
                    ),
                    None,
                )
                if not matching_opt:
                    rejected.append(
                        {"order": order, "reason": f"{bkey!r} at slot {sidx} is not in {rkey} build_options"}
                    )
                    continue
                cost = int(matching_opt.get("cost") or 0)
                if cost > remaining_treasury:
                    rejected.append(
                        {"order": order, "reason": f"insufficient treasury ({remaining_treasury} < {cost}) for {bkey}"}
                    )
                    continue
                remaining_treasury -= cost
                seen_slots.add((rkey, sidx))
                valid.append(
                    {
                        "type": "construct_building",
                        "region_key": rkey,
                        "slot_index": sidx,
                        "slot_name": f"{rkey}:{sidx}",
                        "building_key": bkey,
                        "cost": cost,
                        "reason": order.get("reason", ""),
                    }
                )
            elif otype == "repair_building":
                slot = slot_by_idx.get(sidx) or {}
                if not slot.get("has_building"):
                    rejected.append({"order": order, "reason": f"slot {rkey}:{sidx} has no building to repair"})
                    continue
                hp = slot.get("health_pct")
                if hp is None or hp >= 100:
                    rejected.append({"order": order, "reason": f"slot {rkey}:{sidx} is not damaged"})
                    continue
                if reg.get("under_siege"):
                    rejected.append({"order": order, "reason": f"cannot repair {rkey}:{sidx} while settlement is under siege"})
                    continue
                repair = next((o for o in (reg.get("repair_options") or []) if o.get("slot_index") == sidx), {})
                cost = int(repair.get("estimated_cost") or 0)
                if cost > remaining_treasury:
                    rejected.append({
                        "order": order,
                        "reason": f"insufficient treasury ({remaining_treasury} < estimated repair cost {cost}) for {rkey}:{sidx}",
                    })
                    continue
                remaining_treasury -= cost
                seen_slots.add((rkey, sidx))
                valid.append(
                    {
                        "type": "repair_building",
                        "region_key": rkey,
                        "slot_index": sidx,
                        "slot_name": f"{rkey}:{sidx}",
                        "building_key": slot.get("building_key"),
                        "reason": order.get("reason", ""),
                    }
                )
            elif otype == "dismantle_building":
                slot = slot_by_idx.get(sidx) or {}
                if slot.get("type") != "secondary" or not slot.get("has_building"):
                    rejected.append({"order": order, "reason": f"slot {rkey}:{sidx} has no secondary building"})
                    continue
                seen_slots.add((rkey, sidx))
                valid.append(
                    {
                        "type": "dismantle_building",
                        "region_key": rkey,
                        "slot_index": sidx,
                        "slot_name": f"{rkey}:{sidx}",
                        "reason": order.get("reason", ""),
                    }
                )
            continue

        if otype in FORCE_ORDER_TYPES:
            rkey = order.get("region_key")
            if not isinstance(rkey, str) or rkey not in own_regions:
                rejected.append({"order": order, "reason": f"unknown or unowned region_key {rkey!r}"})
                continue
            if rkey in raised_regions:
                rejected.append({"order": order, "reason": f"duplicate raise_army in region {rkey!r}"})
                continue
            if force_mgmt is not None:
                disbanded_count = sum(1 for v in valid if v.get("type") == "disband_army")
                acnt = max(0, int(force_mgmt.get("army_count") or 0) + raised_count - disbanded_count)
                acap = int(force_mgmt.get("army_cap") or 0)
                if acap > 0 and acnt >= acap:
                    rejected.append({"order": order, "reason": f"army cap reached ({acnt}/{acap})"})
                    continue
                if force_mgmt.get("can_raise_army") is False and acnt >= acap:
                    rejected.append({"order": order, "reason": "force_management reports can_raise_army=false"})
                    continue
            cand_cqi, cand_idx, cost, cerr = _validate_candidate_choice(order, force_mgmt, remaining_treasury)
            if cerr:
                rejected.append({"order": order, "reason": cerr})
                continue
            raw_recruits = order.get("recruit_units")
            inline_recruits: list[str] = []
            inline_recruit_cost = 0
            if raw_recruits is not None:
                if not isinstance(raw_recruits, list) or len(raw_recruits) > 19:
                    rejected.append({"order": order, "reason": "raise_army recruit_units must be a list of at most 19 unit keys"})
                    continue
                known_unit_costs: dict[str, int] = {}
                for army_opt in own_armies.values():
                    for ropt in army_opt.get("recruit_options") or []:
                        if isinstance(ropt, dict) and isinstance(ropt.get("unit_key"), str) and ropt.get("cost") is not None:
                            known_unit_costs.setdefault(ropt["unit_key"], int(ropt["cost"] or 0))
                bad_unit: str | None = None
                for uk in raw_recruits:
                    if not isinstance(uk, str) or not uk.strip():
                        bad_unit = repr(uk)
                        break
                    uk_s = uk.strip()
                    uc = int(known_unit_costs.get(uk_s) or 0)
                    if cost + inline_recruit_cost + uc > remaining_treasury:
                        bad_unit = f"insufficient treasury for inline recruit {uk_s!r}"
                        break
                    inline_recruit_cost += uc
                    inline_recruits.append(uk_s)
                if bad_unit is not None:
                    rejected.append({"order": order, "reason": f"invalid raise_army recruit_units: {bad_unit}"})
                    continue
            remaining_treasury -= (cost + inline_recruit_cost)
            raised_count += 1
            raised_regions.add(rkey)
            raise_valid: dict[str, Any] = {
                "type": "raise_army",
                "region_key": rkey,
                "candidate_cqi": cand_cqi,
                "candidate_index": cand_idx,
                "cost": cost + inline_recruit_cost,
                "reason": order.get("reason", ""),
            }
            if inline_recruits:
                raise_valid["recruit_units"] = inline_recruits
            valid.append(raise_valid)
            continue

        if otype not in ARMY_ORDER_TYPES:
            rejected.append({"order": order, "reason": f"unsupported order type {otype!r}"})
            continue

        cqi = order.get("cqi")
        if not _is_int(cqi) or cqi not in own_armies:
            rejected.append({"order": order, "reason": f"unknown or non-mobile army cqi {cqi!r}"})
            continue
        # A hold is a fallback. It has no separate effect once this army
        # accepted a recruit, even when the model listed the hold first.
        if otype == "hold" and recruit_counts.get(cqi, 0):
            continue
        if otype == "set_stance":
            req_stance = str(order.get("stance") or "").strip().upper()
            if (
                cqi in stance_changed_cqis
                or cqi in seen_cqis
                or (cqi in moved_cqis and req_stance not in ("DEFAULT", "MARCH"))
            ):
                rejected.append({"order": order, "reason": f"duplicate order for army cqi {cqi}"})
                continue
        elif otype not in ("recruit_unit", "merge_units") and (cqi in seen_cqis or cqi in moved_cqis):
            rejected.append({"order": order, "reason": f"duplicate order for army cqi {cqi}"})
            continue

        army = own_armies[cqi]
        cur_stance = str(army.get("stance") or "").upper()

        if otype == "recruit_unit":
            if (
                cqi in seen_cqis
                or cqi in stance_set_to_march
                or (cur_stance == "MARCH" and cqi not in stance_reset_to_default)
            ):
                rejected.append({"order": order, "reason": f"army {cqi} already has an incompatible movement/stance order this turn"})
                continue
            unit_key = order.get("unit_key")
            if not isinstance(unit_key, str) or not unit_key:
                rejected.append({"order": order, "reason": "recruit_unit requires non-empty unit_key"})
                continue
            reg_key = army.get("region_key")
            is_horde_army = bool(army.get("is_horde")) or not own_regions
            if not is_horde_army and reg_key not in own_regions:
                rejected.append({"order": order, "reason": f"army {cqi} is not in a friendly owned region (region={reg_key!r})"})
                continue
            if army.get("is_at_sea") and not army.get("in_port"):
                rejected.append({"order": order, "reason": f"army {cqi} is embarked in open sea and cannot recruit outside port"})
                continue
            if "count" in order:  # a usable count was expanded above
                rejected.append({"order": order, "reason": f"recruit_unit count must be a whole number from 1 to {MAX_RECRUIT_COUNT}"})
                continue
            rec_done = recruit_counts.get(cqi, 0)
            recruit_limit = config.MAX_RECRUITS_PER_ARMY_PER_TURN
            if rec_done + (recruits_already_queued or {}).get(cqi, 0) >= recruit_limit:
                rejected.append({"order": order, "reason": f"army {cqi} already reached max {recruit_limit} recruit orders this turn"})
                continue
            cur_units = int(army.get("unit_count") or 0)
            max_units = int(army.get("max_units") or 20)
            if cur_units + rec_done >= max_units:
                ordered = f" units + {rec_done} ordered this turn" if rec_done else ""
                rejected.append({"order": order, "reason": f"army {cqi} is already at unit cap ({cur_units}{ordered}/{max_units})"})
                continue
            rec_opts = army.get("recruit_options")
            if not isinstance(rec_opts, list):
                rejected.append({"order": order, "reason": f"army {cqi} has no recruit_options in briefing"})
                continue
            matched_opt = next((opt for opt in rec_opts if opt.get("unit_key") == unit_key), None)
            if matched_opt is None:
                rejected.append({"order": order, "reason": f"unit_key {unit_key!r} is not in army {cqi} recruit_options"})
                continue
            cost = int(matched_opt.get("cost") or 0)
            if cost > remaining_treasury:
                rejected.append({"order": order, "reason": f"insufficient treasury ({remaining_treasury} < {cost}) for {unit_key}"})
                continue
            remaining_treasury -= cost
            recruit_counts[cqi] = rec_done + 1
            is_instant = bool(matched_opt.get("instant"))
            recruit_stance = "SET_CAMP" if is_horde_army else "MUSTER"
            valid.append(
                {
                    "type": "recruit_unit",
                    "cqi": cqi,
                    "unit_key": unit_key,
                    "cost": cost,
                    "is_horde": is_horde_army,
                    "recruit_stance": recruit_stance,
                    "needs_muster": (
                        not is_instant
                        and (army.get("stance") != recruit_stance or cqi in moved_cqis or cqi in stance_reset_to_default)
                        and cqi not in muster_cqis
                    ),
                    "instant": is_instant,
                    "reason": order.get("reason", ""),
                }
            )
            continue

        if otype != "merge_units" and recruit_counts.get(cqi, 0) > 0:
            req_st = str(order.get("stance") or "").strip().upper() if otype == "set_stance" else ""
            is_horde_army = bool(army.get("is_horde") or not own_regions)
            allowed_rec_stances = ("MUSTER", "SET_CAMP", "DEFAULT") if is_horde_army else ("MUSTER", "DEFAULT")
            allow_with_recruit = (
                (otype == "move_army" and cqi not in muster_cqis)
                or (otype == "set_stance" and req_st in allowed_rec_stances)
            )
            if not allow_with_recruit:
                rejected.append({"order": order, "reason": f"cannot combine {otype} with recruit_unit on army cqi {cqi}"})
                continue

        if otype == "appoint_general":
            if army.get("is_navy"):
                rejected.append({"order": order, "reason": f"appoint_general only supports land armies (cqi {cqi} is a navy)"})
                continue
            cand_cqi, cand_idx, cost, cerr = _validate_candidate_choice(
                order, force_mgmt, remaining_treasury, exclude_cqi=cqi
            )
            if cerr:
                rejected.append({"order": order, "reason": cerr})
                continue
            remaining_treasury -= cost
            seen_cqis.add(cqi)
            valid.append(
                {
                    "type": "appoint_general",
                    "cqi": cqi,
                    "candidate_cqi": cand_cqi,
                    "candidate_index": cand_idx,
                    "cost": cost,
                    "reason": order.get("reason", ""),
                }
            )
            continue

        if otype == "disband_army":
            already_disbanded = sum(1 for v in valid if v.get("type") == "disband_army")
            if len(own_armies) - already_disbanded < 2:
                rejected.append({"order": order, "reason": f"cannot disband_army {cqi}: faction has fewer than 2 remaining mobile armies"})
                continue
            if army.get("is_besieging"):
                rejected.append({"order": order, "reason": f"cannot disband_army {cqi} while besieging"})
                continue
            cur_cnt = int(army.get("unit_count") or 0)
            if cur_cnt > 2:
                rejected.append({"order": order, "reason": f"disband_army only allows 1-2 unit shell armies (army {cqi} has {cur_cnt} units; transfer or disband units first)"})
                continue
            our_fac = briefing.get("our_faction") or {}
            leader_cqi = (our_fac.get("leader") or {}).get("cqi") if isinstance(our_fac.get("leader"), dict) else None
            if army.get("is_faction_leader") or (leader_cqi is not None and cqi == leader_cqi):
                rejected.append({"order": order, "reason": f"cannot disband_army on faction leader cqi {cqi}"})
                continue
            if cqi in merged_cqis or cqi in roster_mutated_cqis:
                rejected.append({"order": order, "reason": f"cannot combine disband_army with other roster orders on army cqi {cqi}"})
                continue
            seen_cqis.add(cqi)
            roster_mutated_cqis.add(cqi)
            valid.append({"type": "disband_army", "cqi": cqi, "reason": order.get("reason", "")})
            continue

        if otype in ("disband_unit", "merge_units", "transfer_units"):
            min_u = 2 if otype == "merge_units" else 1
            selector, sel_err = _extract_unit_selector(order, min_count=min_u)
            if sel_err or not selector:
                rejected.append({"order": order, "reason": sel_err or "invalid unit selector"})
                continue
            matched, match_err = _match_army_units(army, selector)
            if match_err:
                rejected.append({"order": order, "reason": match_err})
                continue

            if otype == "disband_unit":
                if cqi in merged_cqis:
                    rejected.append({"order": order, "reason": f"cannot combine disband_unit with merge_units on army cqi {cqi}"})
                    continue
                req_cnt = len(next(iter(selector.values())))
                cur_cnt = int(army.get("unit_count") or 0)
                if cur_cnt and cur_cnt - req_cnt < 1:
                    rejected.append({"order": order, "reason": f"cannot disband all units of army {cqi}"})
                    continue
                if matched and any(m.get("cmd") for m in matched):
                    rejected.append({"order": order, "reason": f"cannot disband force commander unit of army {cqi}"})
                    continue
                seen_cqis.add(cqi)
                roster_mutated_cqis.add(cqi)
                valid.append({"type": "disband_unit", "cqi": cqi, **selector, "reason": order.get("reason", "")})
                continue

            if otype == "merge_units":
                if cqi in roster_mutated_cqis:
                    rejected.append({"order": order, "reason": f"cannot combine merge_units with disband/transfer on army cqi {cqi}"})
                    continue
                if matched and len({m.get("key") for m in matched if m.get("key")}) > 1:
                    rejected.append({"order": order, "reason": "merge_units requires units of the same unit_key"})
                    continue
                sel_tokens: set[tuple[str, Any]] = set()
                for m in matched or []:
                    if m.get("idx") is not None:
                        sel_tokens.add(("idx", m["idx"]))
                    elif m.get("cqi") is not None:
                        sel_tokens.add(("cqi", m["cqi"]))
                if not sel_tokens:
                    for sk, vals in selector.items():
                        for sv in vals:
                            sel_tokens.add((sk, sv))
                prev_tokens = merged_tokens_by_cqi.setdefault(cqi, set())
                if sel_tokens & prev_tokens:
                    rejected.append({"order": order, "reason": f"duplicate merge_units selection on army {cqi}"})
                    continue
                prev_tokens.update(sel_tokens)
                merged_cqis.add(cqi)
                valid.append({"type": "merge_units", "cqi": cqi, **selector, "reason": order.get("reason", "")})
                continue

            # transfer_units
            if cqi in merged_cqis:
                rejected.append({"order": order, "reason": f"cannot combine transfer_units with merge_units on army cqi {cqi}"})
                continue
            dst_cqi = order.get("target_cqi")
            if not _is_int(dst_cqi) or dst_cqi not in own_armies:
                rejected.append({"order": order, "reason": f"unknown target_cqi {dst_cqi!r} for transfer_units"})
                continue
            if dst_cqi == cqi:
                rejected.append({"order": order, "reason": "transfer_units requires distinct source and target armies"})
                continue
            if dst_cqi in moved_or_attacked_cqis:
                rejected.append({"order": order, "reason": f"target army {dst_cqi} already has a move/attack order this turn"})
                continue
            dst_army = own_armies[dst_cqi]
            if bool(army.get("is_navy")) != bool(dst_army.get("is_navy")):
                rejected.append({"order": order, "reason": "cannot transfer units between land army and navy"})
                continue
            if army.get("x") is not None and army.get("y") is not None and dst_army.get("x") is not None and dst_army.get("y") is not None:
                dist = math.hypot(float(army["x"]) - float(dst_army["x"]), float(army["y"]) - float(dst_army["y"]))
                if dist > MAX_TRANSFER_DISTANCE:
                    rejected.append(
                        {
                            "order": order,
                            "reason": f"armies {cqi} and {dst_cqi} are too far apart ({dist:.1f} > {MAX_TRANSFER_DISTANCE}) for transfer_units",
                        }
                    )
                    continue
            req_cnt = len(next(iter(selector.values())))
            dst_cnt = int(dst_army.get("unit_count") or 0)
            dst_max = int(dst_army.get("max_units") or 20)
            if dst_cnt + req_cnt > dst_max:
                rejected.append({"order": order, "reason": f"target army {dst_cqi} lacks capacity ({dst_cnt}+{req_cnt} > {dst_max})"})
                continue
            if matched and any(m.get("cmd") for m in matched):
                rejected.append({"order": order, "reason": f"cannot transfer force commander unit of army {cqi}"})
                continue
            seen_cqis.add(cqi)
            roster_mutated_cqis.add(cqi)
            transfer_dst_cqis.add(dst_cqi)
            valid.append(
                {
                    "type": "transfer_units",
                    "cqi": cqi,
                    "target_cqi": dst_cqi,
                    **selector,
                    "reason": order.get("reason", ""),
                }
            )
            continue

        if otype == "hold":
            seen_cqis.add(cqi)
            held: dict[str, Any] = {
                "type": "hold",
                "cqi": cqi,
                "is_besieging": bool(army.get("is_besieging") or army.get("is_blockading")),
                "reason": order.get("reason", ""),
            }
            if army.get("unfinished_order") and cqi not in muster_cqis and (step := _step_aside(army, briefing, terrain_map)):
                held["step_to"] = list(step)
            valid.append(held)
            continue

        if otype in ("maintain_siege", "build_siege_equipment"):
            if not (army.get("is_besieging") or army.get("is_blockading")):
                rejected.append(
                    {
                        "order": order,
                        "reason": f"army {cqi} is not currently besieging any settlement; use attack_settlement to initiate a siege first",
                    }
                )
                continue
            spec = _parse_siege_equipment_spec(order)
            siege_info = army.get("siege") or {}
            avail_keys = {
                str(item.get("key"))
                for item in (siege_info.get("available") or [])
                if isinstance(item, dict) and item.get("key")
            }
            if spec != "auto" and avail_keys:
                bad = [k.strip() for k in spec.split(",") if k.strip() and k.strip() not in avail_keys]
                if bad:
                    rejected.append(
                        {
                            "order": order,
                            "reason": f"siege equipment key(s) {bad} not in army {cqi} siege.available ({sorted(avail_keys)})",
                        }
                    )
                    continue
            has_items = bool(siege_info.get("completed") or siege_info.get("queued"))
            explicit_equip = order.get("equipment") is not None or order.get("item_key") is not None
            build_flag = order.get("build_equipment")
            should_build = (
                otype == "build_siege_equipment"
                or build_flag is True
                or explicit_equip
                or (build_flag is not False and not has_items)
            )
            seen_cqis.add(cqi)
            valid.append(
                {
                    "type": otype,
                    "cqi": cqi,
                    "besieging_region_key": army.get("besieging_region_key"),
                    "equipment": spec,
                    "build_equipment": bool(should_build),
                    "reason": order.get("reason", ""),
                }
            )
            continue

        if otype == "set_stance":
            stance = str(order.get("stance") or "").strip().upper()
            if stance not in STANCE_MAP:
                rejected.append(
                    {
                        "order": order,
                        "reason": (
                            f"unsupported stance {order.get('stance')!r}; allowed: "
                            + ", ".join(STANCE_MAP.keys())
                        ),
                    }
                )
                continue
            if (army.get("is_at_sea") or army.get("is_navy")) and stance in ("SET_CAMP", "AMBUSH", "RAIDING"):
                rejected.append(
                    {
                        "order": order,
                        "reason": f"force {cqi} is at sea or naval and cannot enter {stance}",
                    }
                )
                continue
            if army.get("is_at_sea") and not army.get("in_port") and stance == "MUSTER":
                rejected.append(
                    {
                        "order": order,
                        "reason": f"force {cqi} is in open sea and cannot enter MUSTER outside port",
                    }
                )
                continue
            if army.get("in_settlement") and stance in ("SET_CAMP", "AMBUSH", "RAIDING", "MARCH"):
                rejected.append(
                    {
                        "order": order,
                        "reason": f"army {cqi} is inside a settlement and cannot enter {stance} (move out of settlement first)",
                    }
                )
                continue
            if army.get("is_besieging") and stance in ("SET_CAMP", "AMBUSH", "RAIDING", "MARCH", "MUSTER"):
                rejected.append(
                    {
                        "order": order,
                        "reason": f"army {cqi} is currently besieging and cannot enter {stance}",
                    }
                )
                continue
            if stance == "RAIDING" and army.get("region_key") in own_regions:
                rejected.append(
                    {
                        "order": order,
                        "reason": f"army {cqi} is in own region {army.get('region_key')!r} and cannot enter RAIDING",
                    }
                )
                continue
            if stance == "MUSTER":
                arm_rkey = army.get("region_key")
                allied_owners = (
                    set(own.get("allied_with") or [])
                    | set(own.get("defensive_allies_with") or [])
                    | set(own.get("military_allies_with") or [])
                    | set(own.get("vassals") or [])
                    | set(own.get("vassal_of") or [])
                )
                for nfk, nfac in notable_by_key.items():
                    if nfac.get("relation") == "allied" or (
                        set(nfac.get("treaties_with_us") or [])
                        & {"alliance", "defensive_alliance", "military_alliance", "target_is_our_vassal", "we_are_vassal_of"}
                    ):
                        allied_owners.add(nfk)
                foreign_owner = target_region_owners.get(arm_rkey) if isinstance(arm_rkey, str) else None
                if (
                    not own.get("is_horde")
                    and not army.get("in_settlement")
                    and isinstance(arm_rkey, str)
                    and arm_rkey
                    and arm_rkey not in own_regions
                    and foreign_owner is not None
                    and foreign_owner not in allied_owners
                ):
                    rejected.append(
                        {
                            "order": order,
                            "reason": f"army {cqi} is in foreign non-allied region {arm_rkey!r} and cannot enter MUSTER (use SET_CAMP in enemy/neutral territory)",
                        }
                    )
                    continue
                if cqi in muster_cqis:
                    rejected.append({"order": order, "reason": f"duplicate order for army cqi {cqi}"})
                    continue
                muster_cqis.add(cqi)
                stance_reset_to_default.discard(cqi)
                stance_set_to_march.discard(cqi)
            elif stance == "SET_CAMP" and (army.get("is_horde") or not own_regions):
                if cqi in muster_cqis:
                    rejected.append({"order": order, "reason": f"duplicate order for army cqi {cqi}"})
                    continue
                muster_cqis.add(cqi)
                stance_reset_to_default.discard(cqi)
                stance_set_to_march.discard(cqi)
            else:
                if stance in ("DEFAULT", "MARCH"):
                    stance_changed_cqis.add(cqi)
                    if stance == "DEFAULT":
                        stance_reset_to_default.add(cqi)
                        stance_set_to_march.discard(cqi)
                    else:
                        stance_set_to_march.add(cqi)
                        stance_reset_to_default.discard(cqi)
                else:
                    seen_cqis.add(cqi)
                    stance_reset_to_default.discard(cqi)
                    stance_set_to_march.discard(cqi)
            valid.append(
                {
                    "type": "set_stance",
                    "cqi": cqi,
                    "stance": stance,
                    "stance_key": (
                        HORDE_CAMP_STANCE_KEY
                        if stance == "SET_CAMP" and (army.get("is_horde") or not own_regions)
                        else STANCE_MAP[stance]
                    ),
                    "reason": order.get("reason", ""),
                }
            )
            continue

        cur_stance = str(army.get("stance") or "").upper()
        already_besieging_target_now = (
            otype == "attack_settlement"
            and bool(army.get("is_besieging"))
            and army.get("besieging_region_key") == order.get("target_region_key")
        )
        prior_stationary_unlock = (
            cqi in stance_reset_to_default
            and cur_stance in ("SET_CAMP", "MUSTER", "RAIDING", "AMBUSH")
            and not army.get("is_besieging")
            and not army.get("is_at_sea")
            and cqi not in muster_cqis
            and recruit_counts.get(cqi, 0) == 0
            and cqi not in moved_or_attacked_cqis
        )
        can_move_now = (
            bool(army.get("can_move"))
            or already_besieging_target_now
            or prior_stationary_unlock
            or (
                (cqi in stance_reset_to_default or cqi in stance_set_to_march)
                and float(army.get("movement_remaining_pct") or 0) > 0
            )
        )
        if not can_move_now:
            if (
                cur_stance in ("SET_CAMP", "MUSTER", "RAIDING", "AMBUSH")
                and not army.get("is_besieging")
                and not army.get("is_at_sea")
            ):
                rej_msg = (
                    f"army {cqi} cannot move while in {army.get('stance')} stance "
                    f"(movement_remaining_pct={army.get('movement_remaining_pct')}); "
                    f"issue set_stance DEFAULT on cqi {cqi} first to restore movement points before move_army/attack"
                )
                if cur_stance == "MUSTER":
                    rej_msg += ". Its recruits are still in training: until they arrive it can march, but attack only an adjacent enemy"
            else:
                rej_msg = f"army {cqi} cannot move (stance={army.get('stance')}, movement_remaining_pct={army.get('movement_remaining_pct')})"
            rejected.append(
                {
                    "order": order,
                    "reason": rej_msg,
                }
            )
            continue

        if otype in ("move_army", "enter_settlement"):
            if cqi in transfer_dst_cqis:
                rejected.append({"order": order, "reason": f"army {cqi} is receiving transfer_units and cannot move away this turn"})
                continue
            target_city = None
            land_army = not (army.get("is_navy") or army.get("is_at_sea"))
            if otype == "enter_settlement":
                key = order.get("target_region_key")
                if not land_army or not isinstance(key, str) or key not in own_regions:
                    rejected.append({"order": order, "reason": "enter_settlement requires a land army and an owned settlement. Land first if embarked."})
                    continue
                target_city = key
                x, y = own_regions[key].get("x"), own_regions[key].get("y")
            else:
                x, y = order.get("x"), order.get("y")
            if not (_is_number(x) and _is_number(y)):
                rejected.append({"order": order, "reason": "movement destination has no numeric coordinates"})
                continue
            ix, iy = int(round(x)), int(round(y))
            if ix < 0 or iy < 0 or ix > 2000 or iy > 2000:
                rejected.append({"order": order, "reason": f"coordinates ({ix}, {iy}) out of bounds"})
                continue
            if (
                land_army and target_city is None and terrain_map is not None
                and order.get("embark") is True and not terrain_map.is_open_sea(ix, iy)
            ):
                # Live 6 Dec 2026: Venice twice asked to board ships on Crete's cliff tiles; the move was silently
                # snapped to land and reported "arrived", so the model never learned why it was still ashore.
                here = (int(round(army["x"])), int(round(army["y"]))) if (
                    _is_number(army.get("x")) and _is_number(army.get("y"))
                ) else None
                tile = terrain_map.classify(ix, iy)
                kind = (
                    "a mountain or cliff (impassable)" if tile == "#"
                    else "a river or inland water, not open sea" if terrain_map.is_water(ix, iy)
                    else "land"
                )
                board = nearest_boarding_tile(terrain_map, here, (ix, iy)) if here else None
                hint = (
                    f' The nearest sea tile this army can board from is ({board[0]}, {board[1]}); resend move_army with "embark": true there.'
                    if board else " No reachable sea tile was found nearby; move the army to the coast first."
                )
                rejected.append({"order": order, "reason": (
                    f"({ix}, {iy}) is {kind}, so the army cannot board ships there.{hint}")})
                continue
            if (
                land_army and target_city is None and terrain_map is not None
                and terrain_map.is_open_sea(ix, iy) and order.get("embark") is not True
            ):
                # Live 2 Dec 2026: a misread map sent England's Eustace onto open sea; the engine boarded him.
                here = (int(round(army["x"])), int(round(army["y"]))) if (
                    _is_number(army.get("x")) and _is_number(army.get("y"))
                ) else None
                land = nearby_land_move(terrain_map, briefing, str(own_key or ""), here, (ix, iy), avoid=set()) if here else None
                hint = f" The nearest land tile is ({land[0]}, {land[1]})." if land else ""
                rejected.append({"order": order, "reason": (
                    f"({ix}, {iy}) is open sea: moving a land army there boards ships.{hint} "
                    'Resend with "embark": true if you mean to embark.')})
                continue
            if target_city is None and land_army:
                target_city = city_at.get((ix, iy))
            # Only our own goal translation may supply these; the model's fields are ignored.
            is_goal = bool(directed_goal_cqis and cqi in directed_goal_cqis)
            approach = list(order.get("approach") or []) if is_goal else []
            approach_region = order.get("approach_region_key") if is_goal else None
            if (
                target_city is None and land_army and terrain_map is not None
                and not (army.get("is_besieging") or army.get("is_blockading"))
                and not (directed_goal_cqis and cqi in directed_goal_cqis)
                and _is_number(army.get("x")) and _is_number(army.get("y"))
                and not terrain_map.is_open_sea(ix, iy) and not terrain_map.is_water(ix, iy)
            ):
                # The game refuses a field move this close to an enemy city: march up to it as far as it allows.
                here = (int(round(army["x"])), int(round(army["y"])))
                hostile_city = next((
                    (str(r["key"]), city)
                    for fkey in effective_war
                    for r in (notable_by_key.get(fkey) or {}).get("nearby_regions") or []
                    if r.get("key") and _is_number(r.get("x")) and _is_number(r.get("y"))
                    and 0 < math.dist((ix, iy), city := (int(round(r["x"])), int(round(r["y"]))))
                    < (config.closest_staging(briefing.get("campaign_name"), r["key"]) or 5.0)
                    < math.dist(here, city) + 0.1
                ), None)
                if hostile_city is not None:
                    approach_region, city = hostile_city
                    learned = config.closest_staging(briefing.get("campaign_name"), approach_region)
                    blocked, _ = collect_astar_obstacles(briefing, str(own_key or ""))
                    tiles = [] if learned is not None and math.dist(here, city) <= learned + 0.1 else city_approach_tiles(
                        terrain_map, here, city, blocked - {here})
                    if not tiles:
                        rejected.append({"order": order, "reason": (
                            f"army {cqi} is already staged outside {approach_region}; the game refuses field moves closer to a "
                            "hostile city. Attack it with attack_settlement (naming staged supporters) or hold.")})
                        continue
                    (ix, iy), approach = tiles[0], tiles[1:]
            if target_city:
                if army.get("in_settlement") and army.get("region_key") == target_city:
                    rejected.append({"order": order, "reason": f"army {cqi} is already inside {target_city}"})
                    continue
                if own_regions[target_city].get("under_siege"):
                    rejected.append({"order": order, "reason": f"cannot enter {target_city} while it is besieged. Stage nearby or lift the siege."})
                    continue
                holder = city_holder.get(target_city)
                if holder is not None and holder != cqi:
                    rejected.append({"order": order, "reason": (
                        f"army {holder} is already inside {target_city} and a city holds one army; entering would move your "
                        "units into it. Use move_army to a tile beside the city, or merge_units/transfer_units when close.")})
                    continue
            start = (int(round(army["x"])), int(round(army["y"]))) if (
                _is_number(army.get("x")) and _is_number(army.get("y"))
            ) else None
            destination = (ix, iy)
            if target_city is None and start == destination:
                rejected.append({"order": order, "reason": f"army {cqi} is already at {destination}"})
                continue
            routed_waypoints: list[tuple[int, int]] | None = None
            fallback = None
            if terrain_map is not None and land_army and start and not target_city and not terrain_map.is_open_sea(ix, iy):
                if terrain_map.is_land_passable(ix, iy) or terrain_map.classify(ix, iy) == "B":
                    routed_waypoints = route_move_waypoints(terrain_map, briefing, str(own_key or ""), start, destination)
                else:
                    fallback = nearby_land_move(terrain_map, briefing, str(own_key or ""), start, destination, avoid=set())
                    if fallback is None:
                        rejected.append({"order": order, "reason": f"Land destination {destination} is blocked. The terrain map shows no nearby passable approach."})
                        continue
                    routed_waypoints = [fallback]
            if directed_goal_cqis and cqi in directed_goal_cqis and not target_city:
                # No cached path is not proof of no path: the cache lacks some river crossings the
                # engine uses, so the raw destination goes to the engine, as for a coordinate move.
                if fallback is not None:
                    rejected.append({"order": order, "reason": f"movement goal destination {destination} is not walkable land; choose another target or use move_army"})
                    continue
            moved_cqis.add(cqi)
            moved_or_attacked_cqis.add(cqi)
            if city_holder.get(str(army.get("region_key") or "")) == cqi:
                city_holder.pop(str(army["region_key"]), None)
            if recruit_counts.get(cqi, 0) > 0:
                for prev_ord in valid:
                    if prev_ord.get("type") == "recruit_unit" and prev_ord.get("cqi") == cqi and not prev_ord.get("instant"):
                        prev_ord["needs_muster"] = True
            vx, vy = routed_waypoints[0] if routed_waypoints else (ix, iy)
            valid_move: dict[str, Any] = {
                "type": "move_army",
                "cqi": cqi,
                "x": vx,
                "y": vy,
                "reason": order.get("reason", ""),
            }
            if fallback is not None:
                valid_move["terrain_fallback"] = True
            if target_city:
                # The game's own "enter this city" order, from any distance. Aimed at coordinates, an army stops
                # beside the city and can jump from one side to the other every turn (Salona, WRE/ERE run T13-25).
                valid_move["target_region_key"] = target_city
                city_holder[target_city] = cqi
                valid_move["join_settlement"] = True
            if routed_waypoints and routed_waypoints != [(ix, iy)]:
                valid_move["requested_xy"] = [ix, iy]
                valid_move["waypoints"] = [[wx, wy] for wx, wy in routed_waypoints]
            if approach_region:
                # Far to near in one queued march: the game skips refused tiles and keeps the closest accepted one.
                valid_move["requested_xy"] = [ix, iy]
                valid_move["waypoints"] = [*valid_move.get("waypoints", [[vx, vy]]), *(list(tile) for tile in approach)]
                valid_move["approach_region_key"] = approach_region
            valid.append(valid_move)
            continue

        if otype in ("attack_settlement", "attack_army") and (
            (cur_stance == "MARCH" or cqi in stance_set_to_march) and cqi not in stance_reset_to_default
        ):
            rejected.append(
                {
                    "order": order,
                    "reason": f"army {cqi} is in MARCH stance and cannot attack without set_stance DEFAULT first",
                }
            )
            continue

        if otype == "attack_settlement":
            reg_key = order.get("target_region_key")
            if not isinstance(reg_key, str) or not reg_key:
                rejected.append({"order": order, "reason": "attack_settlement requires target_region_key"})
                continue
            if reg_key in own_regions:
                rejected.append({"order": order, "reason": f"cannot attack own region {reg_key}"})
                continue
            owner = target_region_owners.get(reg_key)
            if owner is None:
                rejected.append({"order": order, "reason": f"target_region_key {reg_key!r} not in briefing"})
                continue
            if owner == config.PEACEFUL_OBSERVER_FACTION:
                rejected.append({"order": order, "reason": "attacking this faction is unavailable under the campaign rules"})
                continue
            if owner not in effective_war:
                rejected.append({"order": order, "reason": f"not at war with owner {owner!r} of {reg_key}"})
                continue
            if army.get("is_navy") and reg_key not in target_port_regions:
                rejected.append({"order": order, "reason": f"fleet {cqi} cannot attack settlement {reg_key!r} without a port"})
                continue

            is_walled = bool(target_region_walled.get(reg_key))
            has_engines = _army_has_siege_engines(army)
            already_besieging_target = (
                bool(army.get("is_besieging")) and army.get("besieging_region_key") == reg_key
            )
            rc_check = target_region_coords.get(reg_key)
            support_error = _attack_support_error(
                order, own_armies, army, rc_check,
                config.settlement_support_radius(briefing.get("campaign_name"), reg_key),
            )
            if support_error:
                rejected.append({"order": order, "reason": support_error})
                continue
            if (
                not already_besieging_target
                and terrain_map is not None
                and not army.get("is_navy")
                and not army.get("is_at_sea")
                and rc_check is not None
                and _is_number(army.get("x"))
                and _is_number(army.get("y"))
            ):
                ax_i, ay_i = int(round(float(army["x"]))), int(round(float(army["y"])))
                tx_i, ty_i = int(round(float(rc_check[0]))), int(round(float(rc_check[1])))
                cross_sea, embark_xy = check_cross_sea_embark(terrain_map, (ax_i, ay_i), (tx_i, ty_i))
                if cross_sea:
                    embark_hint = (
                        f'issue move_army on cqi {cqi} with "embark": true to coastal sea tile ({embark_xy[0]}, {embark_xy[1]}) to embark first'
                        if embark_xy is not None
                        else f'issue move_army on cqi {cqi} with "embark": true onto an adjacent ~ sea tile to embark first'
                    )
                    rejected.append(
                        {
                            "order": order,
                            "reason": (
                                f"army {cqi} at ({ax_i}, {ay_i}) has no land route to {reg_key!r} at ({tx_i}, {ty_i}) "
                                f"across sea water (unembarked attack_settlement will not auto-embark); {embark_hint}, "
                                "then attack once embarked or landed"
                            ),
                        }
                    )
                    continue
            if already_besieging_target:
                siege_info = army.get("siege") or {}
                can_assault = bool(siege_info.get("can_assault")) or (not is_walled) or has_engines
                if not can_assault:
                    rejected.append(
                        {
                            "order": order,
                            "reason": (
                                f"army {cqi} is currently besieging walled settlement {reg_key!r} with can_assault=false "
                                "(no completed siege equipment, artillery, or wall breach yet); use maintain_siege or "
                                "build_siege_equipment to continue building rams/towers"
                            ),
                        }
                    )
                    continue
                siege_action = "assault"
                skip_siege_followup = False
            elif is_walled and not has_engines and (army.get("is_navy") or target_region_garrison.get(reg_key, 1) > 0):
                siege_action = "initiate_naval" if army.get("is_navy") else "initiate"
                already_besieged_other = bool(target_region_besieged.get(reg_key))
                rc = target_region_coords.get(reg_key)
                too_far = bool(
                    rc is not None
                    and _is_number(army.get("x"))
                    and _is_number(army.get("y"))
                    and math.hypot(rc[0] - float(army["x"]), rc[1] - float(army["y"])) > 32.0
                )
                skip_siege_followup = already_besieged_other or too_far
            else:
                siege_action = "direct"
                skip_siege_followup = (not army.get("is_navy")) and target_region_garrison.get(reg_key, 1) == 0

            seen_cqis.add(cqi)
            moved_or_attacked_cqis.add(cqi)
            if city_holder.get(str(army.get("region_key") or "")) == cqi:
                city_holder.pop(str(army["region_key"]), None)
            valid.append(
                {
                    "type": "attack_settlement",
                    "cqi": cqi,
                    "target_region_key": reg_key,
                    "target_owner": owner,
                    "is_walled": is_walled,
                    "siege_action": siege_action,
                    "skip_siege_followup": skip_siege_followup,
                    "prefer_naval_garrison": bool(army.get("is_navy")),
                    "equipment": _parse_siege_equipment_spec(order),
                    **({"support_cqis": order["support_cqis"]} if order.get("support_cqis") else {}),
                    "reason": order.get("reason", ""),
                }
            )
            continue

        if otype == "attack_army":
            target_cqi = order.get("target_cqi")
            if not _is_int(target_cqi):
                rejected.append({"order": order, "reason": "attack_army requires integer target_cqi"})
                continue
            owner = target_army_owners.get(target_cqi)
            if owner is None:
                rejected.append({"order": order, "reason": f"target_cqi {target_cqi!r} not in nearby_armies"})
                continue
            if owner == config.PEACEFUL_OBSERVER_FACTION:
                rejected.append({"order": order, "reason": "attacking this faction is unavailable under the campaign rules"})
                continue
            if owner not in effective_war:
                rejected.append({"order": order, "reason": f"not at war with owner {owner!r} of army {target_cqi}"})
                continue
            tinfo = target_army_info.get(target_cqi) or {}
            txy = (tinfo["x"], tinfo["y"]) if _is_number(tinfo.get("x")) and _is_number(tinfo.get("y")) else None
            if (army.get("recruits_in_training") and txy and _is_number(army.get("x")) and _is_number(army.get("y"))
                    and math.dist((army["x"], army["y"]), txy) > 2):
                rejected.append({"order": order, "reason": (
                    f"army {cqi} stays in MUSTER until its recruits arrive, so it cannot march to an attack now. "
                    "It can still march, or another army can attack")})
                continue
            support_error = _attack_support_error(order, own_armies, army, txy)
            if support_error:
                rejected.append({"order": order, "reason": support_error})
                continue
            if army.get("is_navy") and not (tinfo.get("is_navy") or tinfo.get("is_at_sea")):
                rejected.append(
                    {
                        "order": order,
                        "reason": f"navy {cqi} cannot attack inland land army {target_cqi}; target must be at sea/navy or coastal settlement",
                    }
                )
                continue
            if (
                terrain_map is not None
                and not army.get("is_navy")
                and not army.get("is_at_sea")
                and not (tinfo.get("is_navy") or tinfo.get("is_at_sea"))
                and _is_number(army.get("x"))
                and _is_number(army.get("y"))
                and _is_number(tinfo.get("x"))
                and _is_number(tinfo.get("y"))
            ):
                ax_i, ay_i = int(round(float(army["x"]))), int(round(float(army["y"])))
                tx_i, ty_i = int(round(float(tinfo["x"]))), int(round(float(tinfo["y"])))
                cross_sea, embark_xy = check_cross_sea_embark(terrain_map, (ax_i, ay_i), (tx_i, ty_i))
                if cross_sea:
                    embark_hint = (
                        f'issue move_army on cqi {cqi} with "embark": true to coastal sea tile ({embark_xy[0]}, {embark_xy[1]}) to embark first'
                        if embark_xy is not None
                        else f'issue move_army on cqi {cqi} with "embark": true onto an adjacent ~ sea tile to embark first'
                    )
                    rejected.append(
                        {
                            "order": order,
                            "reason": (
                                f"army {cqi} at ({ax_i}, {ay_i}) has no land route to target army {target_cqi} at ({tx_i}, {ty_i}) "
                                f"across sea water (unembarked attack_army will not auto-embark); {embark_hint}, "
                                "then attack once embarked or landed"
                            ),
                        }
                    )
                    continue
            seen_cqis.add(cqi)
            moved_or_attacked_cqis.add(cqi)
            if city_holder.get(str(army.get("region_key") or "")) == cqi:
                city_holder.pop(str(army["region_key"]), None)
            valid.append(
                {
                    "type": "attack_army",
                    "cqi": cqi,
                    "target_cqi": target_cqi,
                    "target_owner": owner,
                    **({"support_cqis": order["support_cqis"]} if order.get("support_cqis") else {}),
                    "reason": order.get("reason", ""),
                }
            )

    return valid, rejected


def build_state_writer_batches(
    valid_orders: list[dict[str, Any]],
    faction_key: str,
    *,
    mid_turn: bool = False,
    protect_next_turn: int | None = None,
    protect_existing_cqis: set[int] | list[int] | None = None,
) -> list[dict[str, Any]]:
    """Build verified Attila state_writer command batches for validated orders.

    When ``mid_turn=False`` (pre-turn mode during the player's turn), army orders
    are scheduled across ``FactionTurnStart``, ``FactionBeginTurnPhaseNormal``, and
    ``FactionTurnEnd`` so native CAI cannot override them. When ``mid_turn=True``
    (held at ``FactionAboutToEndTurn`` after CAI has already run), all executable
    orders run ``immediate`` with faction movement left locked for other armies.
    """
    batches: list[dict[str, Any]] = []

    immediate_actions: list[dict[str, Any]] = []
    ai_deal_actions: list[dict[str, Any]] = []
    human_diplomacy_actions: list[dict[str, Any]] = []
    post_move_muster_actions: list[dict[str, Any]] = []
    recruit_immediate_actions: list[dict[str, Any]] = []
    siege_followup_actions: list[dict[str, Any]] = []
    start_actions: list[dict[str, Any]] = []
    normal_actions: list[dict[str, Any]] = []
    end_unlocks: list[dict[str, Any]] = []
    moved_cqis = {
        o["cqi"] for o in valid_orders if o.get("type") == "move_army" and _is_int(o.get("cqi"))
    }
    auto_muster_added = {
        order["cqi"] for order in valid_orders if order.get("type") == "set_stance" and order.get("stance") == "MUSTER"
    }
    locked_added: set[int] = set()

    def lock_and_unlock(cqi: int) -> None:
        if mid_turn or cqi in locked_added:
            return
        locked_added.add(cqi)
        normal_actions.append(
            {"type": "disable_movement_for_character", "faction_key": faction_key, "character_cqi": cqi}
        )
        end_unlocks.append(
            {"type": "enable_movement_for_character", "faction_key": faction_key, "character_cqi": cqi}
        )

    for order in valid_orders:
        otype = order["type"]
        if otype == "declare_war":
            immediate_actions.append(
                {
                    "type": "force_declare_war",
                    "faction_key": faction_key,
                    "target_faction_key": order["target_faction_key"],
                }
            )
        elif otype == "offer_peace":
            if order.get("is_human_target"):
                immediate_actions.append(
                    {
                        "type": "faction_offers_peace_to_other_faction",
                        "faction_key": faction_key,
                        "target_faction_key": order["target_faction_key"],
                    }
                )
            else:
                ai_deal_actions.append(
                    {
                        "type": "propose_deal",
                        "faction_key": faction_key,
                        "target_faction_key": order["target_faction_key"],
                        "actions": "peace",
                        "offer_gold": 0,
                        "demand_gold": 0,
                    }
                )
        elif otype == "propose_deal":
            deal_act = {
                "type": "propose_deal",
                "faction_key": faction_key,
                "target_faction_key": order["target_faction_key"],
                "actions": ",".join(order.get("actions") or []),
                "offer_gold": int(order.get("offer_gold") or 0),
                "demand_gold": int(order.get("demand_gold") or 0),
            }
            if order.get("is_human_target"):
                human_diplomacy_actions.append(deal_act)
            else:
                ai_deal_actions.append(deal_act)
        elif otype == "break_treaty":
            immediate_actions.append(
                {
                    "type": order["state_writer_type"],
                    "faction_key": faction_key,
                    "target_faction_key": order["target_faction_key"],
                }
            )
        elif otype == "construct_building":
            immediate_actions.append(
                {
                    "type": "construct_building",
                    "faction_key": faction_key,
                    "region_key": order["region_key"],
                    "slot_index": order["slot_index"],
                    "slot_name": order["slot_name"],
                    "building_key": order["building_key"],
                }
            )
        elif otype == "repair_building":
            immediate_actions.append(
                {
                    "type": "repair_building",
                    "faction_key": faction_key,
                    "region_key": order["region_key"],
                    "slot_index": order["slot_index"],
                    "slot_name": order["slot_name"],
                }
            )
        elif otype == "dismantle_building":
            immediate_actions.append(
                {
                    "type": "instantly_dismantle_building",
                    "faction_key": faction_key,
                    "region_key": order["region_key"],
                    "slot_index": order["slot_index"],
                    "slot_name": order["slot_name"],
                }
            )
        elif otype == "raise_army":
            raise_act: dict[str, Any] = {
                "type": "raise_army",
                "faction_key": faction_key,
                "region_key": order["region_key"],
            }
            if order.get("candidate_cqi"):
                raise_act["candidate_cqi"] = order["candidate_cqi"]
            elif order.get("candidate_index") is not None:
                raise_act["candidate_index"] = order["candidate_index"]
            if order.get("recruit_units"):
                raise_act["recruit_units"] = list(order["recruit_units"])
            (immediate_actions if mid_turn else normal_actions).append(raise_act)
        elif otype == "appoint_general":
            app_act: dict[str, Any] = {
                "type": "appoint_general",
                "faction_key": faction_key,
                "character_cqi": order["cqi"],
            }
            if order.get("candidate_cqi"):
                app_act["candidate_cqi"] = order["candidate_cqi"]
            elif order.get("candidate_index") is not None:
                app_act["candidate_index"] = order["candidate_index"]
            (immediate_actions if mid_turn else normal_actions).append(app_act)
        elif otype == "disband_army":
            (immediate_actions if mid_turn else normal_actions).append(
                {
                    "type": "disband_army",
                    "faction_key": faction_key,
                    "character_cqi": order["cqi"],
                }
            )
        elif otype in ("disband_unit", "merge_units", "transfer_units"):
            roster_act: dict[str, Any] = {
                "type": otype,
                "faction_key": faction_key,
                "character_cqi": order["cqi"],
            }
            if otype == "transfer_units":
                roster_act["target_character_cqi"] = order["target_cqi"]
            for sel_key in ("unit_cqis", "unit_indices", "unit_keys"):
                if order.get(sel_key) is not None:
                    roster_act[sel_key] = list(order[sel_key])
            (immediate_actions if mid_turn else normal_actions).append(roster_act)
        elif otype == "set_stance":
            cqi = order["cqi"]
            immediate_actions.append(
                {
                    "type": "force_character_force_into_stance",
                    "faction_key": faction_key,
                    "character_cqi": cqi,
                    "stance_key": order["stance_key"],
                }
            )
            lock_and_unlock(cqi)
        elif otype == "recruit_unit":
            cqi = order["cqi"]
            needs_muster = bool(order.get("needs_muster")) or (not order.get("instant") and cqi in moved_cqis)
            if needs_muster and cqi not in auto_muster_added:
                auto_muster_added.add(cqi)
                rec_stance_key = (
                    HORDE_CAMP_STANCE_KEY
                    if order.get("is_horde")
                    else STANCE_MAP.get(str(order.get("recruit_stance") or "MUSTER"), STANCE_MAP["MUSTER"])
                )
                stance_act = {
                    "type": "force_character_force_into_stance",
                    "faction_key": faction_key,
                    "character_cqi": cqi,
                    "stance_key": rec_stance_key,
                }
                if mid_turn:
                    if cqi in moved_cqis:
                        post_move_muster_actions.append(stance_act)
                    else:
                        immediate_actions.append(stance_act)
                else:
                    if cqi in moved_cqis:
                        normal_actions.append(stance_act)
                    else:
                        start_actions.append(stance_act)
            rec_act = {
                "type": "recruit_unit",
                "faction_key": faction_key,
                "character_cqi": cqi,
                "unit_key": order["unit_key"],
                "force_muster_stance": False,
            }
            if mid_turn:
                rec_act["requires_muster"] = not order.get("instant")
                recruit_immediate_actions.append(rec_act)
            else:
                normal_actions.append(rec_act)
            lock_and_unlock(cqi)
        elif otype == "hold":
            if order.get("step_to"):
                # The game forgets a march or attack left over from last turn only when it gets a new destination.
                step_action = {
                    "type": "move_to", "faction_key": faction_key, "character_cqi": order["cqi"],
                    "x": order["step_to"][0], "y": order["step_to"][1], "queued": False, "enable_movement": True,
                }
                if mid_turn:
                    step_action["enable_faction_movement"] = False
                (immediate_actions if mid_turn else start_actions).append(step_action)
            if mid_turn and order.get("is_besieging"):
                immediate_actions.append(
                    {
                        "type": "maintain_siege",
                        "faction_key": faction_key,
                        "character_cqi": order["cqi"],
                    }
                )
            lock_and_unlock(order["cqi"])
        elif otype in ("maintain_siege", "build_siege_equipment"):
            cqi = order["cqi"]
            if order.get("build_equipment"):
                b_act = {
                    "type": "build_siege_equipment",
                    "faction_key": faction_key,
                    "character_cqi": cqi,
                    "item_key": order.get("equipment") or "auto",
                }
                if mid_turn:
                    immediate_actions.append(b_act)
                else:
                    normal_actions.append(b_act)
            m_act = {
                "type": "maintain_siege",
                "faction_key": faction_key,
                "character_cqi": cqi,
            }
            if mid_turn:
                immediate_actions.append(m_act)
            else:
                normal_actions.append(m_act)
            lock_and_unlock(cqi)
        elif otype == "move_army":
            cqi = order["cqi"]
            wps = order.get("waypoints") or [[order["x"], order["y"]]]
            if order.get("join_settlement"):
                join_action = {
                    "type": "join_garrison",
                    "faction_key": faction_key,
                    "character_cqi": cqi,
                    "region_key": order["target_region_key"],
                    "enable_movement": True,
                }
                if mid_turn:
                    join_action["enable_faction_movement"] = False
                (immediate_actions if mid_turn else start_actions).append(join_action)
                wps = []
            for wp_idx, wp in enumerate(wps):
                move_act: dict[str, Any] = {
                    "type": "move_to",
                    "faction_key": faction_key,
                    "character_cqi": cqi,
                    "x": int(wp[0]),
                    "y": int(wp[1]),
                    "queued": wp_idx > 0,
                    "enable_movement": True,
                }
                if mid_turn:
                    move_act["enable_faction_movement"] = False
                    immediate_actions.append(move_act)
                else:
                    start_actions.append(move_act)
            if not mid_turn:
                lock_and_unlock(cqi)
        elif otype == "attack_settlement":
            cqi = order["cqi"]
            siege_action = order.get("siege_action") or "direct"
            if siege_action == "assault":
                assault_act: dict[str, Any] = (
                    {
                        "type": "initiate_siege_assault",
                        "faction_key": faction_key,
                        "character_cqi": cqi,
                    }
                    if mid_turn
                    else {
                        "type": "attack",
                        "faction_key": faction_key,
                        "character_cqi": cqi,
                        "target_region_key": order["target_region_key"],
                        "queued": True,
                        "enable_movement": True,
                    }
                )
                if mid_turn:
                    immediate_actions.append(assault_act)
                else:
                    normal_actions.append(assault_act)
            else:
                atk_act: dict[str, Any] = {
                    "type": "attack",
                    "faction_key": faction_key,
                    "character_cqi": cqi,
                    "target_region_key": order["target_region_key"],
                    "queued": True,
                    "enable_movement": True,
                }
                if order.get("prefer_naval_garrison"):
                    atk_act["prefer_naval_garrison"] = True
                if mid_turn:
                    atk_act["enable_faction_movement"] = False
                    immediate_actions.append(atk_act)
                    if not order.get("skip_siege_followup"):
                        if siege_action == "initiate":
                            siege_followup_actions.append(
                                {
                                    "type": "build_siege_equipment",
                                    "faction_key": faction_key,
                                    "character_cqi": cqi,
                                    "item_key": order.get("equipment") or "auto",
                                    "only_if_besieging": True,
                                }
                            )
                            siege_followup_actions.append(
                                {
                                    "type": "maintain_siege",
                                    "faction_key": faction_key,
                                    "character_cqi": cqi,
                                    "only_if_besieging": True,
                                }
                            )
                        elif siege_action == "initiate_naval":
                            siege_followup_actions.append(
                                {
                                    "type": "maintain_siege",
                                    "faction_key": faction_key,
                                    "character_cqi": cqi,
                                    "only_if_besieging": True,
                                }
                            )
                else:
                    normal_actions.append(atk_act)
                    if not order.get("skip_siege_followup") and siege_action in ("initiate", "initiate_naval"):
                        if siege_action == "initiate":
                            normal_actions.append(
                                {
                                    "type": "build_siege_equipment",
                                    "faction_key": faction_key,
                                    "character_cqi": cqi,
                                    "item_key": order.get("equipment") or "auto",
                                    "only_if_besieging": True,
                                }
                            )
                        normal_actions.append(
                            {
                                "type": "maintain_siege",
                                "faction_key": faction_key,
                                "character_cqi": cqi,
                                "only_if_besieging": True,
                            }
                        )
        elif otype == "attack_army":
            atk_army_act: dict[str, Any] = {
                "type": "attack",
                "faction_key": faction_key,
                "character_cqi": order["cqi"],
                "target_character_cqi": order["target_cqi"],
                "target_faction_key": order["target_owner"],
                "queued": not mid_turn,
                "enable_movement": True,
            }
            if mid_turn:
                atk_army_act["enable_faction_movement"] = False
                immediate_actions.append(atk_army_act)
            else:
                normal_actions.append(atk_army_act)
            if not mid_turn:
                lock_and_unlock(order["cqi"])

    def _sort_merge_descending(actions_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Sort merge_units per character highest-index-first so removals don't shift earlier indices."""
        merges_by_cqi: dict[Any, list[dict[str, Any]]] = {}
        for act in actions_list:
            if act.get("type") == "merge_units":
                merges_by_cqi.setdefault(act.get("character_cqi"), []).append(act)
        if not any(len(v) > 1 for v in merges_by_cqi.values()):
            return actions_list
        for mlist in merges_by_cqi.values():
            mlist.sort(
                key=lambda a: (
                    max((int(x) for x in (a.get("unit_indices") or []) if isinstance(x, int)), default=-1),
                    min((int(x) for x in (a.get("unit_indices") or []) if isinstance(x, int)), default=-1),
                ),
                reverse=True,
            )
        consumed: dict[Any, int] = {}
        out: list[dict[str, Any]] = []
        for act in actions_list:
            if act.get("type") == "merge_units":
                mcqi = act.get("character_cqi")
                idx = consumed.get(mcqi, 0)
                consumed[mcqi] = idx + 1
                out.append(merges_by_cqi[mcqi][idx])
            else:
                out.append(act)
        return out

    immediate_actions = _sort_merge_descending(immediate_actions)
    normal_actions = _sort_merge_descending(normal_actions)
    stance_reset_cqis = {
        order["cqi"] for order in valid_orders if order.get("type") == "set_stance" and order.get("stance") == "DEFAULT"
    }
    post_reset_attacks = [
        act for act in immediate_actions
        if act["type"] in ("attack", "initiate_siege_assault") and act.get("character_cqi") in stance_reset_cqis
    ]
    immediate_actions = [act for act in immediate_actions if act not in post_reset_attacks]
    # Attila drops earlier cm.attack() calls when multiple attacks run in the same Lua tick:
    # keep at most one attack in the main immediate batch and send each extra attack in its own batch.
    # An attack also halts every army still marching in the same tick (live, 26 Dec 2026: 38 tiles alone, 18 with an
    # attack in the packet), so with marches in the main batch every attack gets its own batch after them.
    extra_immediate_attacks: list[dict[str, Any]] = []
    marches = any(act["type"] in ("move_to", "join_garrison") for act in immediate_actions)
    seen_immediate_attack = False
    kept_immediate: list[dict[str, Any]] = []
    for act in immediate_actions:
        if act["type"] == "attack" or (marches and act["type"] == "initiate_siege_assault"):
            if marches or seen_immediate_attack:
                extra_immediate_attacks.append(act)
                continue
            seen_immediate_attack = True
        kept_immediate.append(act)
    immediate_actions = kept_immediate

    if immediate_actions:
        batches.append(
            sw_write.build_command(
                immediate_actions, turn_phase="immediate", faction_key=faction_key, lite_snap=True, skip_before=True
            )
        )
    for atk_act in extra_immediate_attacks:
        batches.append(
            sw_write.build_command(
                [atk_act], turn_phase="immediate", faction_key=faction_key, lite_snap=True, skip_before=True
            )
        )
    if post_reset_attacks:
        post_reset_tagged = [{**act, "after_stance_reset": True} for act in post_reset_attacks]
        if sum(1 for act in post_reset_tagged if act["type"] == "attack") > 1:
            for act in post_reset_tagged:
                batches.append(
                    sw_write.build_command(
                        [act], turn_phase="immediate", faction_key=faction_key, lite_snap=True, skip_before=True,
                    )
                )
        else:
            batches.append(
                sw_write.build_command(
                    post_reset_tagged,
                    turn_phase="immediate", faction_key=faction_key, lite_snap=True, skip_before=True,
                )
            )
    for deal_act in ai_deal_actions:
        batches.append(
            sw_write.build_command(
                [deal_act], turn_phase="immediate", faction_key=faction_key, lite_snap=True, skip_before=True
            )
        )
    for hum_act in human_diplomacy_actions:
        batches.append(
            sw_write.build_command(
                [hum_act], turn_phase="immediate", faction_key=faction_key, lite_snap=True, skip_before=True
            )
        )
    if post_move_muster_actions:
        batches.append(
            sw_write.build_command(
                post_move_muster_actions, turn_phase="immediate", faction_key=faction_key, lite_snap=True, skip_before=True
            )
        )
    if recruit_immediate_actions:
        batches.append(
            sw_write.build_command(
                recruit_immediate_actions, turn_phase="immediate", faction_key=faction_key, lite_snap=True, skip_before=True
            )
        )
    if siege_followup_actions:
        batches.append(
            sw_write.build_command(
                siege_followup_actions, turn_phase="immediate", faction_key=faction_key, lite_snap=True, skip_before=True
            )
        )
    if start_actions:
        batches.append(
            sw_write.build_command(
                start_actions, turn_phase="FactionTurnStart", faction_key=faction_key, lite_snap=True, skip_before=True
            )
        )
    if normal_actions:
        batches.append(
            sw_write.build_command(
                normal_actions, turn_phase="FactionBeginTurnPhaseNormal", faction_key=faction_key, lite_snap=True, skip_before=True
            )
        )
    if end_unlocks:
        batches.append(
            sw_write.build_command(
                end_unlocks, turn_phase="FactionTurnEnd", faction_key=faction_key, lite_snap=True, skip_before=True
            )
        )

    if mid_turn and protect_next_turn is not None:
        moved_or_atk = {
            o["cqi"]
            for o in valid_orders
            if o.get("type") in ("move_army", "attack_settlement", "attack_army") and _is_int(o.get("cqi"))
        }
        protect_cqis: list[int] = []
        for c in sorted(protect_existing_cqis or ()):
            if _is_int(c) and c not in moved_or_atk and c not in protect_cqis:
                protect_cqis.append(c)
        for o in valid_orders:
            cqi = o.get("cqi")
            if not _is_int(cqi) or cqi in protect_cqis:
                continue
            ot = o.get("type")
            if (ot == "recruit_unit" and not o.get("instant")) or (
                ot == "set_stance" and o.get("stance") in ("MUSTER", "SET_CAMP", "AMBUSH", "RAIDING")
            ):
                protect_cqis.append(cqi)
        if protect_cqis:
            # Lock CAI out of flipping MUSTER -> DEFAULT during next turn's FactionBeginTurnPhaseNormal,
            # then re-enable movement/stance control cleanly at FactionAboutToEndTurn.
            batches.append(
                sw_write.build_command(
                    [
                        {"type": "disable_movement_for_character", "faction_key": faction_key, "character_cqi": c}
                        for c in protect_cqis
                    ],
                    turn_phase="FactionBeginTurnPhaseNormal",
                    faction_key=faction_key,
                    min_turn=protect_next_turn,
                    lite_snap=True,
                    skip_before=True,
                )
            )
            batches.append(
                sw_write.build_command(
                    [
                        {"type": "enable_movement_for_character", "faction_key": faction_key, "character_cqi": c}
                        for c in protect_cqis
                    ],
                    turn_phase="FactionAboutToEndTurn",
                    faction_key=faction_key,
                    min_turn=protect_next_turn,
                    lite_snap=True,
                    skip_before=True,
                )
            )

    return batches


def _write_batches(command, batches, command_path, before_write):
    if before_write is None:
        sw_write.write_command(command, command_path)
    else:
        sw_write.write_command(command, command_path, before_publish=lambda: before_write(batches))


def _retry_transient_immediate_batch(
    batch: dict[str, Any],
    ack: dict[str, Any],
    *,
    error_needle: str,
    prefix: str,
    retry_wait_s: float,
    command_path: Path,
    result_path: Path,
    timeout_s: float,
    sleep_fn: Any,
    max_retries: int = 2,
    before_write: Any = None,
) -> dict[str, Any]:
    """Retry only failed actions matching `error_needle` so already-succeeded actions do not replay."""
    orig_actions = list(batch.get("actions") or [])
    cur_results = list(ack.get("actions") or [])
    cur_ack = ack
    for _ in range(max_retries):
        retry_indices = [
            idx
            for idx, act in enumerate(cur_results)
            if not act.get("ok") and error_needle in str(act.get("message") or "").lower()
        ]
        if not retry_indices or len(cur_results) != len(orig_actions):
            if not retry_indices:
                break
            retry_sub = orig_actions
            retry_indices = list(range(len(orig_actions)))
        else:
            retry_sub = [orig_actions[i] for i in retry_indices]
        if retry_wait_s > 0:
            sleep_fn(retry_wait_s)
        retry_batch = {
            **batch,
            "actions": retry_sub,
            "command_id": sw_write.make_command_id(prefix),
        }
        _write_batches(retry_batch, [retry_batch], command_path, before_write)
        sub_ack = sw_write.wait_for_result(
            retry_batch["command_id"],
            result_path,
            timeout_s=timeout_s,
            accept_queued=False,
        )
        sub_results = list(sub_ack.get("actions") or [])
        if len(cur_results) == len(orig_actions) and len(sub_results) == len(retry_indices):
            for idx, new_res in zip(retry_indices, sub_results):
                cur_results[idx] = new_res
            all_ok = all(bool(a.get("ok")) for a in cur_results)
            any_ok = any(bool(a.get("ok")) for a in cur_results)
            cur_ack = {
                **sub_ack,
                "actions": cur_results,
                "status": "executed" if all_ok else ("partial_error" if any_ok else sub_ack.get("status", "error")),
            }
        else:
            cur_ack = sub_ack
            cur_results = sub_results
    return cur_ack


_RECRUIT_STANCE_KEYS = (STANCE_MAP["MUSTER"], STANCE_MAP["SET_CAMP"], HORDE_CAMP_STANCE_KEY)


def _observed_muster(ack: dict[str, Any]) -> set[int]:
    """Only an engine snapshot can confirm the asynchronous stance change."""
    return {
        char["cqi"]
        for action in ack.get("actions") or []
        if action.get("ok") is True
        and (char := (action.get("after") or {}).get("character") or {}).get("stance") in _RECRUIT_STANCE_KEYS
        and _is_int(char.get("cqi"))
    }


def _wait_for_default_stance(
    waiting_for: set[int],
    *,
    command_path: Path,
    result_path: Path,
    timeout_s: float,
    sleep_fn: Any,
    before_write: Any,
) -> None:
    """Pause until the engine shows DEFAULT, for well under a second.

    An army whose recruits are still in training stays in MUSTER (live 27 Dec 2026): it can march and fight an adjacent
    enemy, but the game ignores an attack that needs a march. The caller attacks even without confirmation.
    """
    pending = set(waiting_for)
    for _ in range(STANCE_RESET_POLLS):
        sleep_fn(STANCE_RESET_POLL_S)
        probe = sw_write.build_command(
            [{"type": "inspect", "character_cqi": cqi} for cqi in sorted(pending)],
            turn_phase="immediate", lite_snap=True, skip_before=True,
        )
        _write_batches(probe, [probe], command_path, before_write)
        try:
            observed = sw_write.wait_for_result(probe["command_id"], result_path, timeout_s=min(timeout_s, 1.0))
        except TimeoutError:
            return
        for action in observed.get("actions") or []:
            char = (action.get("after") or {}).get("character") or {}
            if char.get("stance") == STANCE_MAP["DEFAULT"]:
                pending.discard(char.get("cqi"))
        if not pending:
            return


def _wait_for_moves_before_muster(
    waiting_for: set[int],
    *,
    command_path: Path,
    result_path: Path,
    timeout_s: float,
    sleep_fn: Any,
    before_write: Any,
) -> None:
    """Wait briefly until asynchronous cm:move_to finishes before flipping to MUSTER."""
    pending = set(waiting_for)
    deadline = time.monotonic() + min(timeout_s, MUSTER_CONFIRM_TIMEOUT_S)
    prev_pos: dict[int, tuple[Any, Any, Any]] = {}
    for _ in range(8):
        if not pending or time.monotonic() >= deadline:
            break
        sleep_fn(0.35)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        probe = sw_write.build_command(
            [{"type": "inspect", "character_cqi": cqi} for cqi in sorted(pending)],
            turn_phase="immediate",
            lite_snap=True,
            skip_before=True,
        )
        _write_batches(probe, [probe], command_path, before_write)
        try:
            observed = sw_write.wait_for_result(probe["command_id"], result_path, timeout_s=remaining)
        except TimeoutError:
            break
        for action in observed.get("actions") or []:
            char = (action.get("after") or {}).get("character") or {}
            cqi = char.get("cqi")
            if not _is_int(cqi) or cqi not in pending:
                continue
            pos = (char.get("x"), char.get("y"), char.get("movement_percent"))
            if cqi in prev_pos and prev_pos[cqi] == pos:
                pending.discard(cqi)
            else:
                prev_pos[cqi] = pos


def _submit_recruitment_after_muster(
    batch: dict[str, Any],
    waiting_for: set[int],
    *,
    command_path: Path,
    result_path: Path,
    timeout_s: float,
    sleep_fn: Any,
    before_write: Any,
) -> dict[str, Any]:
    pending = set(waiting_for)
    deadline = time.monotonic() + min(timeout_s, MUSTER_CONFIRM_TIMEOUT_S)
    # Each separate inspect lets the campaign tick before checking the stance again.
    poll_s, polls = (0.1, 14) if config.SETTLE_CHECKS else (0.35, 4)
    for _ in range(polls):
        if not pending or time.monotonic() >= deadline:
            break
        sleep_fn(poll_s)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        probe = sw_write.build_command(
            [{"type": "inspect", "character_cqi": cqi} for cqi in sorted(pending)],
            turn_phase="immediate", lite_snap=True, skip_before=True,
        )
        _write_batches(probe, [probe], command_path, before_write)
        try:
            observed = sw_write.wait_for_result(probe["command_id"], result_path, timeout_s=remaining)
        except TimeoutError:
            break
        pending.difference_update(_observed_muster(observed))

    ready = []
    blocked = {}
    for index, action in enumerate(batch["actions"], 1):
        if action.get("requires_muster") and action.get("character_cqi") in pending:
            blocked[index] = {
                "type": "recruit_unit", "ok": False, "index": index,
                "message": f"Skipped {action['unit_key']} for army {action['character_cqi']}: Muster stance unconfirmed",
            }
        else:
            ready.append((index, action))
    if not blocked:
        _write_batches(batch, [batch], command_path, before_write)
        return sw_write.wait_for_result(batch["command_id"], result_path, timeout_s=timeout_s)

    ack: dict[str, Any] = {"command_id": batch["command_id"]}
    if ready:
        ready_batch = {**batch, "actions": [action for _, action in ready]}
        _write_batches(ready_batch, [ready_batch], command_path, before_write)
        ack = sw_write.wait_for_result(batch["command_id"], result_path, timeout_s=timeout_s)
        for position, result in enumerate(ack.get("actions") or [], 1):
            index = result.get("index", position)
            if _is_int(index) and 1 <= index <= len(ready):
                original_index = ready[index - 1][0]
                blocked[original_index] = {**result, "index": original_index}
    return {
        **ack, "status": "partial_error" if any(result.get("ok") is True for result in blocked.values()) else "error",
        "actions": [blocked[i] for i in sorted(blocked)],
    }


def submit_batches(
    batches: list[dict[str, Any]],
    *,
    command_path: Path = sw_write.DEFAULT_COMMAND_PATH,
    result_path: Path = sw_write.DEFAULT_RESULT_PATH,
    timeout_s: float = 15.0,
    stance_wait_s: float = 0.0,
    siege_wait_s: float = 3.5,
    deal_wait_s: float = 0.0,
    sleep_fn: Any = time.sleep,
    before_write: Any = None,
    timing: TurnTiming | None = None,
    timing_step: int | None = None,
) -> list[dict[str, Any]]:
    """Queue validated command batches into state_writer/command.json (bundling eligible batches)."""
    # Multi-faction LLM-to-LLM deals block Attila inside Hook_CAI_RespondToNeg (up to 45s per deal)
    # while the target LLM decides; extend the default IPC wait so we don't time out prematurely at 15s.
    if timeout_s >= 15.0:
        watched_targets = config.LLM_CONTROLLED_FACTIONS
        if watched_targets:
            watched_deal_count = sum(
                1
                for batch in batches
                for action in (batch.get("actions") or [])
                if action.get("type") == "propose_deal" and action.get("target_faction_key") in watched_targets
            )
            if watched_deal_count:
                timeout_s = max(timeout_s, min(240.0, 15.0 + 50.0 * watched_deal_count))
    def measure(phase: str):
        return timing.measure(phase, step=timing_step) if timing else nullcontext({})
    immediate_actions = [
        action for batch in batches if batch.get("turn_phase") == "immediate" for action in batch.get("actions") or []
    ]
    recruit_cqis = {
        a.get("character_cqi") for a in immediate_actions if a.get("type") == "recruit_unit" and a.get("requires_muster")
    }
    muster_dependencies = recruit_cqis & {
        a.get("character_cqi") for a in immediate_actions
        if a.get("type") == "force_character_force_into_stance" and a.get("stance_key") in _RECRUIT_STANCE_KEYS
    }
    if (
        stance_wait_s <= 0.0
        and deal_wait_s <= 0.0
        and len(batches) >= 2
        and not muster_dependencies
        and not any(a.get("after_stance_reset") for a in immediate_actions)
        and not any(a.get("type") == "raise_army" and a.get("recruit_units") for a in immediate_actions)
        and sum(1 for a in immediate_actions if a.get("type") == "attack") <= 1
        and not (any(a.get("type") in ("move_to", "join_garrison") for a in immediate_actions)
                 and any(a.get("type") in ("attack", "initiate_siege_assault") for a in immediate_actions))
        and callable(getattr(sw_write, "build_command_bundle", None))
    ):
        has_siege_chain = any(
            (a.get("type") == "attack" and a.get("target_region_key"))
            or a.get("type") in ("build_siege_equipment", "maintain_siege")
            for b in batches
            for a in (b.get("actions") or [])
        )
        if not has_siege_chain:
            bundle = sw_write.build_command_bundle(batches, lite_snap=True)
            with measure("command_publish"):
                _write_batches(bundle, batches, command_path, before_write)
            with measure("writer_ack_wait") as span:
                span["command_id"] = bundle["command_id"]
                b_ack = sw_write.wait_for_result(
                    bundle["command_id"], result_path, timeout_s=timeout_s, accept_queued=False,
                )
            results = b_ack.get("results")
            if isinstance(results, list) and len(results) == len(batches):
                unwrapped: list[dict[str, Any]] = []
                for idx, (orig_b, sub_ack) in enumerate(zip(batches, results)):
                    cur_sub = sub_ack if isinstance(sub_ack, dict) else {"command_id": orig_b.get("command_id"), "status": "error", "actions": []}
                    acts = orig_b.get("actions") or []
                    if orig_b.get("turn_phase") == "immediate" and any(a.get("type") == "propose_deal" for a in acts):
                        cur_sub = _retry_transient_immediate_batch(
                            orig_b,
                            cur_sub,
                            error_needle="another negotiation is already active",
                            prefix="deal_retry",
                            retry_wait_s=0.2,
                            command_path=command_path,
                            result_path=result_path,
                            timeout_s=timeout_s,
                            sleep_fn=sleep_fn,
                            before_write=before_write,
                        )
                    unwrapped.append(cur_sub)
                return unwrapped
            return [b_ack]

    move_cqis = {
        a.get("character_cqi") for a in immediate_actions
        if a.get("type") in ("move_to", "join_garrison") and _is_int(a.get("character_cqi"))
    }
    acks: list[dict[str, Any]] = []
    # Recruits of new armies go last in both lists: callers pair batches and acks by position.
    new_army_batches: list[dict[str, Any]] = []
    new_army_acks: list[dict[str, Any]] = []
    saw_move_to = False
    saw_stance_flip = False
    saw_attack = False
    saw_siege_attack = False
    saw_propose_deal = False
    muster_confirmed: set[int] = set()
    undefended_fallback_cqis: set[int] = set()
    for batch in batches:
        acts = batch.get("actions") or []
        if (
            saw_stance_flip
            and stance_wait_s > 0
            and batch.get("turn_phase") == "immediate"
            and acts
            and all(a.get("type") == "recruit_unit" for a in acts)
        ):
            sleep_fn(stance_wait_s)
        is_propose_deal_batch = (
            batch.get("turn_phase") == "immediate"
            and bool(acts)
            and any(a.get("type") == "propose_deal" for a in acts)
        )
        if saw_propose_deal and is_propose_deal_batch and deal_wait_s > 0:
            sleep_fn(deal_wait_s)
        is_siege_followup = (
            saw_siege_attack
            and batch.get("turn_phase") == "immediate"
            and bool(acts)
            and all(a.get("type") in ("build_siege_equipment", "maintain_siege") for a in acts)
        )
        if is_siege_followup and undefended_fallback_cqis:
            acts = [action for action in acts if action.get("character_cqi") not in undefended_fallback_cqis]
            if not acts:
                acks.append({"command_id": batch["command_id"], "status": "skipped", "actions": []})
                continue
            batch = {**batch, "actions": acts}
        if is_siege_followup and siege_wait_s > 0:
            with measure("siege_settle_wait"):
                settle.siege_cannot_start(
                    acks, {a.get("character_cqi") for a in acts}, siege_wait_s, sleep_fn=sleep_fn,
                    command_path=command_path, result_path=result_path,
                )
        waiting_move_cqis = (
            move_cqis
            & {
                a.get("character_cqi")
                for a in acts
                if a.get("type") == "force_character_force_into_stance"
                and a.get("stance_key") in _RECRUIT_STANCE_KEYS
            }
        ) if batch["turn_phase"] == "immediate" and saw_move_to else set()
        if waiting_move_cqis:
            with measure("move_before_muster_wait"):
                _wait_for_moves_before_muster(
                    waiting_move_cqis, command_path=command_path, result_path=result_path,
                    timeout_s=timeout_s, sleep_fn=sleep_fn, before_write=before_write,
                )
        reset_cqis = {a["character_cqi"] for a in acts if a.get("after_stance_reset")}
        if reset_cqis:
            with measure("stance_reset_before_attack_wait"):
                _wait_for_default_stance(
                    reset_cqis, command_path=command_path, result_path=result_path,
                    timeout_s=timeout_s, sleep_fn=sleep_fn, before_write=before_write,
                )
        elif saw_attack and batch.get("turn_phase") == "immediate" and any(a.get("type") == "attack" for a in acts):
            with measure("attack_batch_gap_wait"):
                settle.attack_started(
                    acks, ATTACK_BATCH_GAP_S, sleep_fn=sleep_fn,
                    command_path=command_path, result_path=result_path,
                )
        waiting_for = (muster_dependencies & {
            a.get("character_cqi") for a in acts if a.get("type") == "recruit_unit" and a.get("requires_muster")
        }) - muster_confirmed
        deferred_raise_recruits: dict[int, tuple[str, list[str]]] = {}
        dispatch_batch = batch
        if batch.get("turn_phase") == "immediate":
            for pos, act in enumerate(acts, 1):
                if act.get("type") == "raise_army" and act.get("recruit_units"):
                    deferred_raise_recruits[pos] = (
                        str(act.get("faction_key") or batch.get("faction_key") or ""),
                        [str(u) for u in act["recruit_units"] if u],
                    )
            if deferred_raise_recruits:
                # Lua's inline raise_army recruitment runs in the same tick as MUSTER, before the engine
                # applies the stance; strip it here and recruit after MUSTER confirmation instead.
                dispatch_batch = {
                    **batch,
                    "actions": [
                        {k: v for k, v in a.items() if k != "recruit_units"}
                        if pos in deferred_raise_recruits else a
                        for pos, a in enumerate(acts, 1)
                    ],
                }
        if dispatch_batch["turn_phase"] == "immediate" and waiting_for:
            with measure("muster_confirmation_and_recruit_dispatch") as span:
                span["command_id"] = dispatch_batch["command_id"]
                ack = _submit_recruitment_after_muster(
                    dispatch_batch, waiting_for, command_path=command_path, result_path=result_path,
                    timeout_s=timeout_s, sleep_fn=sleep_fn, before_write=before_write,
                )
        else:
            with measure("command_publish"):
                _write_batches(dispatch_batch, [dispatch_batch], command_path, before_write)
            with measure("writer_ack_wait") as span:
                span["command_id"] = dispatch_batch["command_id"]
                ack = sw_write.wait_for_result(
                    dispatch_batch["command_id"], result_path, timeout_s=timeout_s,
                    accept_queued=dispatch_batch["turn_phase"] != "immediate",
                )
        if is_siege_followup:
            ack = _retry_transient_immediate_batch(
                batch,
                ack,
                error_needle="not besieging",
                prefix="siege_retry",
                retry_wait_s=1.5 if siege_wait_s > 0 else 0.0,
                command_path=command_path,
                result_path=result_path,
                timeout_s=timeout_s,
                sleep_fn=sleep_fn,
                before_write=before_write,
            )
        if is_propose_deal_batch:
            ack = _retry_transient_immediate_batch(
                batch,
                ack,
                error_needle="another negotiation is already active",
                prefix="deal_retry",
                retry_wait_s=max(deal_wait_s, 0.8) if deal_wait_s > 0 else 0.2,
                command_path=command_path,
                result_path=result_path,
                timeout_s=timeout_s,
                sleep_fn=sleep_fn,
                before_write=before_write,
            )
        acks.append(ack)
        if deferred_raise_recruits:
            raised_targets: list[tuple[dict[str, Any], str, int, list[str]]] = []
            for pos, act_res in enumerate(ack.get("actions") or [], 1):
                if not isinstance(act_res, dict) or act_res.get("type") != "raise_army" or act_res.get("ok") is not True:
                    continue
                idx = act_res.get("index", pos)
                if idx not in deferred_raise_recruits:
                    continue
                rv = act_res.get("return_value")
                new_cqi = rv.get("character_cqi") if isinstance(rv, dict) else None
                if _is_int(new_cqi):
                    fk, ukeys = deferred_raise_recruits[idx]
                    if ukeys:
                        raised_targets.append((act_res, fk, int(new_cqi), ukeys))
            if raised_targets:
                stance_acts = [
                    {
                        "type": "force_character_force_into_stance",
                        "faction_key": fk,
                        "character_cqi": new_cqi,
                        "stance_key": STANCE_MAP["MUSTER"],
                    }
                    for _, fk, new_cqi, _ in raised_targets
                ]
                stance_batch = sw_write.build_command(
                    stance_acts, turn_phase="immediate", faction_key=raised_targets[0][1], lite_snap=True, skip_before=True,
                )
                with measure("command_publish"):
                    _write_batches(stance_batch, [stance_batch], command_path, before_write)
                with measure("writer_ack_wait") as span:
                    span["command_id"] = stance_batch["command_id"]
                    sw_write.wait_for_result(stance_batch["command_id"], result_path, timeout_s=timeout_s, accept_queued=False)
                rec_acts: list[dict[str, Any]] = []
                rec_owners: list[tuple[dict[str, Any], str]] = []
                for act_res, fk, new_cqi, ukeys in raised_targets:
                    for ukey in ukeys:
                        rec_acts.append({
                            "type": "recruit_unit",
                            "faction_key": fk,
                            "character_cqi": new_cqi,
                            "unit_key": ukey,
                            "requires_muster": True,
                        })
                        rec_owners.append((act_res, ukey))
                rec_batch = sw_write.build_command(
                    rec_acts, turn_phase="immediate", faction_key=raised_targets[0][1], lite_snap=True, skip_before=True,
                )
                with measure("muster_confirmation_and_recruit_dispatch") as span:
                    span["command_id"] = rec_batch["command_id"]
                    rec_ack = _submit_recruitment_after_muster(
                        rec_batch, {cqi for _, _, cqi, _ in raised_targets},
                        command_path=command_path, result_path=result_path,
                        timeout_s=timeout_s, sleep_fn=sleep_fn, before_write=before_write,
                    )
                for pos, rec_res in enumerate(rec_ack.get("actions") or [], 1):
                    idx = rec_res.get("index", pos) if isinstance(rec_res, dict) else pos
                    if _is_int(idx) and 1 <= idx <= len(rec_owners):
                        owner_res, ukey = rec_owners[idx - 1]
                        rv = owner_res.get("return_value")
                        if isinstance(rv, dict):
                            rv.setdefault("recruited", []).append({
                                "unit_key": ukey,
                                "ok": isinstance(rec_res, dict) and rec_res.get("ok") is True,
                                "message": str(rec_res.get("message") or "") if isinstance(rec_res, dict) else "",
                            })
                new_army_batches.append(rec_batch)
                new_army_acks.append(rec_ack)
        if muster_dependencies:
            muster_confirmed.update(_observed_muster(ack))
        for act_res in ack.get("actions") or []:
            if not isinstance(act_res, dict) or act_res.get("type") != "attack":
                continue
            message = str(act_res.get("message") or "").lower()
            fallback_move = "undefended_settlement_move_to=" in message or "move_to_undefended_settlement" in message
            if act_res.get("ok") is not False and not fallback_move:
                continue
            cqi = act_res.get("character_cqi")
            index = act_res.get("index")
            if not _is_int(cqi) and _is_int(index) and 1 <= index <= len(acts):
                cqi = acts[index - 1].get("character_cqi")
            if _is_int(cqi):
                undefended_fallback_cqis.add(cqi)
        if batch.get("turn_phase") == "immediate" and any(a.get("type") in ("move_to", "join_garrison") for a in acts):
            saw_move_to = True
        if any(a.get("type") == "force_character_force_into_stance" for a in acts):
            saw_stance_flip = True
        if batch.get("turn_phase") == "immediate" and any(a.get("type") == "attack" for a in acts):
            saw_attack = True
        if any(a.get("type") == "attack" and a.get("target_region_key") for a in acts):
            saw_siege_attack = True
        if is_propose_deal_batch:
            saw_propose_deal = True
    batches.extend(new_army_batches)
    return acks + new_army_acks
