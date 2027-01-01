"""Build a compact, faction-centered campaign briefing from state_reader/state.json."""

from __future__ import annotations

import math
import re
import threading
from collections import Counter
from typing import Any

from . import config
from .terrain_map import TerrainMap, check_cross_sea_embark, render_briefing_maps, winter_cold_y_threshold

_DERIVED_CACHE_LOCK = threading.Lock()

STANCE_LABELS = {
    "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT": "DEFAULT",
    "MILITARY_FORCE_ACTIVE_STANCE_TYPE_SET_CAMP": "SET_CAMP",
    "MILITARY_FORCE_ACTIVE_STANCE_TYPE_SETTLE": "SET_CAMP",
    "MILITARY_FORCE_ACTIVE_STANCE_TYPE_MUSTER": "MUSTER",
    "MILITARY_FORCE_ACTIVE_STANCE_TYPE_MARCH": "MARCH",
    "MILITARY_FORCE_ACTIVE_STANCE_TYPE_LAND_RAID": "RAIDING",
    "MILITARY_FORCE_ACTIVE_STANCE_TYPE_RAIDING": "RAIDING",
    "MILITARY_FORCE_ACTIVE_STANCE_TYPE_AMBUSH": "AMBUSH",
}

AMBUSH_SPOT_RADIUS = 6.0
FOW_ARMY_SPOT_RADIUS = 25.0
SETTLEMENT_THREAT_RADIUS = 16.0


def _compass_bearing(from_x: float, from_y: float, to_x: float, to_y: float) -> str:
    """Return an 8-way compass label from (`from_x`, `from_y`) to (`to_x`, `to_y`)."""
    deg = math.degrees(math.atan2(to_y - from_y, to_x - from_x))
    dirs = ("E", "NE", "N", "NW", "W", "SW", "S", "SE")
    return dirs[int((deg + 22.5) // 45) % 8]


def _build_nearby_army_entry(army: dict[str, Any], *, dist: float | None) -> dict[str, Any]:
    """Serialize one spotted foreign mobile force for `notable_factions[*].nearby_armies`."""
    entry: dict[str, Any] = {
        "cqi": army["cqi"],
        "name": army["name"],
        "x": army["x"],
        "y": army["y"],
        "stance": army["stance"],
        "unit_count": army["unit_count"],
        "avg_strength_pct": army["avg_strength_pct"],
        "role_summary": army["role_summary"],
        "distance_to_us": dist,
    }
    for qkey in ("tier_summary", "army_value", "avg_unit_cost", "men"):
        if army.get(qkey) is not None:
            entry[qkey] = army[qkey]
    if army.get("region_key"):
        entry["region_key"] = army["region_key"]
        if army.get("region_name"):
            entry["region_name"] = army["region_name"]
    if army.get("besieging_region_key"):
        entry["besieging_region_key"] = army["besieging_region_key"]
    for flag in ("is_navy", "is_at_sea", "in_port", "is_blockading", "is_besieging", "in_settlement"):
        if army.get(flag):
            entry[flag] = True
    return entry


def _build_nearby_region_entry(
    rkey: str,
    reg: dict[str, Any],
    garrison: dict[str, Any],
    *,
    dist: float | None,
    is_adjacent: bool,
    siege_row: Any = None,
) -> dict[str, Any]:
    """Serialize one foreign settlement for `notable_factions[*].nearby_regions`."""
    under_siege = bool(reg.get("under_siege"))
    entry: dict[str, Any] = {
        "key": rkey,
        "name": reg.get("name"),
        "x": reg.get("x"),
        "y": reg.get("y"),
        "garrison_unit_count": garrison["unit_count"],
        "distance_to_us": dist,
    }
    if garrison["unit_count"]:
        entry["land_garrison"] = garrison
    if under_siege:
        entry["under_siege"] = True
        if isinstance(reg.get("can_assault"), bool):
            entry["can_assault"] = reg.get("can_assault")
        n_siege = _format_region_siege(siege_row)
        if n_siege:
            entry["siege"] = n_siege
    if _region_has_walls(reg):
        entry["is_walled"] = True
    if any(s.get("type") == "port" for s in (reg.get("slots") or [])):
        entry["has_port"] = True
    if reg.get("garrison_navy_cqi"):
        entry["has_naval_garrison"] = True
    if is_adjacent:
        entry["is_adjacent_to_us"] = True
    return entry


def _find_rally_opportunities(
    own_armies: list[dict[str, Any]],
    hostile_pts: list[tuple[float, float]],
    *,
    limit: int = 3,
) -> list[dict[str, Any]]:
    """Suggest pairs of medium/small land stacks 6.5..42 tiles apart that can converge near a war front."""
    candidates = [
        a
        for a in own_armies
        if not a.get("is_navy")
        and not a.get("is_at_sea")
        and not a.get("is_besieging")
        and int(a.get("unit_count") or 0) >= 6
        and a.get("x") is not None
        and a.get("y") is not None
    ]
    if len(candidates) < 2:
        return []
    pairs: list[tuple[float, float, dict[str, Any]]] = []
    for i, arm_a in enumerate(candidates):
        ax, ay = float(arm_a["x"]), float(arm_a["y"])
        for arm_b in candidates[i + 1 :]:
            if not (arm_a.get("can_move") or arm_b.get("can_move")):
                continue
            bx, by = float(arm_b["x"]), float(arm_b["y"])
            dist_ab = _distance(ax, ay, bx, by)
            if dist_ab <= config.REINFORCEMENT_CANDIDATE_RADIUS + 0.5 or dist_ab > 42.0:
                continue
            mx, my = (ax + bx) / 2.0, (ay + by) / 2.0
            threat_dist = min((_distance(mx, my, hx, hy) for hx, hy in hostile_pts), default=999.0)
            if hostile_pts and threat_dist > 95.0:
                continue
            pairs.append((
                threat_dist,
                dist_ab,
                {
                    "cqi_a": arm_a["cqi"],
                    "cqi_b": arm_b["cqi"],
                    "dist": round(dist_ab, 1),
                    "units_a": int(arm_a.get("unit_count") or 0),
                    "units_b": int(arm_b.get("unit_count") or 0),
                    "mid_x": int(round(mx)),
                    "mid_y": int(round(my)),
                },
            ))
    pairs.sort(key=lambda item: (item[0], item[1]))
    return [entry for _, _, entry in pairs[:limit]]


def _is_winter_season(season: Any) -> bool:
    """Return True when `season` represents Winter in ATTILA's 4-season cycle."""
    if isinstance(season, bool) or season is None:
        return False
    if isinstance(season, int):
        return season == 3
    tok = str(season).strip().lower()
    return tok in ("3", "winter")


def _is_cold_winter_location(
    y: Any,
    climate_phase: int = 0,
    *,
    campaign_name: str | None = None,
    threshold: float | None = None,
) -> bool:
    """Return True when map Y coordinate lies in cold winter attrition latitude (southward shift as climate cools)."""
    if y is None or isinstance(y, bool):
        return True
    try:
        y_val = float(y)
    except (TypeError, ValueError):
        return True
    if threshold is None:
        if str(campaign_name or "").strip().lower() == "main_attila_map":
            threshold = max(380.0, 545.0 - 40.0 * max(0, int(climate_phase or 0)))
        else:
            threshold = max(300.0, 460.0 - 40.0 * max(0, int(climate_phase or 0)))
    return y_val > threshold


def _nonzero_upkeep(building: dict[str, Any]) -> dict[str, Any]:
    """Most buildings have no upkeep, so the briefing lists it only when there is one."""
    return {"upkeep_cost": building["upkeep_cost"]} if building.get("upkeep_cost") else {}


def _extract_levy_keys(levy_pool: Any) -> set[str]:
    """Normalize faction levy/mercenary pool entries to a set of unit_key strings."""
    keys: set[str] = set()
    if isinstance(levy_pool, dict):
        for k, v in levy_pool.items():
            if isinstance(k, str) and k and (not isinstance(v, (int, float)) or v > 0):
                keys.add(k)
    elif isinstance(levy_pool, list):
        for item in levy_pool:
            if isinstance(item, str) and item:
                keys.add(item)
            elif isinstance(item, dict):
                ukey = item.get("key") or item.get("unit_key")
                cnt = item.get("count", 1)
                if isinstance(ukey, str) and ukey and (not isinstance(cnt, (int, float)) or cnt > 0):
                    keys.add(ukey)
    return keys


def _is_enemy_army_spotted(
    army: dict[str, Any],
    *,
    own_spot_points: list[tuple[float, float]],
    own_region_keys: set[str],
    own_adj_region_keys: set[str],
    respect_fog_of_war: bool,
) -> bool:
    """Filter out unspotted ambushing/hidden forces and deep-FoW field armies (#28)."""
    if not respect_fog_of_war:
        return True
    ax, ay = army.get("x"), army.get("y")
    has_dist = ax is not None and ay is not None and bool(own_spot_points)
    min_dist = min((_distance(ax, ay, ox, oy) for ox, oy in own_spot_points), default=9999.0) if has_dist else None
    if army.get("is_ambushing") or army.get("is_hidden"):
        return min_dist is not None and min_dist <= AMBUSH_SPOT_RADIUS
    rkey = str(army.get("region_key") or "")
    if rkey and (rkey in own_region_keys or rkey in own_adj_region_keys):
        return True
    if min_dist is None:
        return True
    return min_dist <= FOW_ARMY_SPOT_RADIUS

_FOREIGN_SUBCULTURE_TOKENS = ("_irish_", "_norse_", "_slavic_", "_nomad_", "_steppe_")
_NOISE_EVENTS = {
    "PanelOpenedCampaign",
    "PanelClosedCampaign",
    "GovernorshipTaxRateChanged",
    "ResearchStarted",
    "BuildingCompleted",
    "CharacterCreated",
    "GovernorAssignedCharacterEvent",
    "FactionTurnStart",
    "FactionTurnEnd",
    "PositiveDiplomaticEvent",
    "NegativeDiplomaticEvent",
}


def short_stance(raw_stance: str | None) -> str:
    if not raw_stance:
        return "UNKNOWN"
    return STANCE_LABELS.get(raw_stance, raw_stance)


def _char_name(ch: dict[str, Any]) -> str:
    parts = [p.strip() for p in (ch.get("forename"), ch.get("surname")) if isinstance(p, str) and p.strip()]
    return " ".join(parts) if parts else f"Character {ch.get('cqi')}"


def _distance(x1: float, y1: float, x2: float, y2: float) -> float:
    return math.hypot(float(x1) - float(x2), float(y1) - float(y2))


_TIER_RE = re.compile(r"_(t\d+)_", re.IGNORECASE)


def _summarize_units(
    units: list[dict[str, Any]],
    db_units: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    roles = Counter(str(u.get("category") or u.get("class") or "other") for u in units)
    strengths = [float(u["strength_pct"]) for u in units if u.get("strength_pct") is not None]
    avg_strength = round(sum(strengths) / len(strengths), 1) if strengths else None

    tiers: Counter[str] = Counter()
    total_cost = 0.0
    weighted_cost = 0.0
    weighted_men = 0.0
    has_costs = False
    has_men = False
    db = db_units or {}

    for u in units:
        if not isinstance(u, dict):
            continue
        ukey = str(u.get("key") or "")
        tm = _TIER_RE.search(ukey)
        if tm:
            tiers[tm.group(1).lower()] += 1
        uinfo = db.get(ukey) or {}
        pct = float(u["strength_pct"]) / 100.0 if u.get("strength_pct") is not None else 1.0
        rec_cost = uinfo.get("recruitment_cost")
        if isinstance(rec_cost, (int, float)) and rec_cost > 0:
            has_costs = True
            total_cost += float(rec_cost)
            weighted_cost += float(rec_cost) * pct
        n_men = uinfo.get("num_men")
        if isinstance(n_men, (int, float)) and n_men > 0:
            has_men = True
            weighted_men += float(n_men) * pct

    out: dict[str, Any] = {
        "unit_count": len(units),
        "avg_strength_pct": avg_strength,
        "role_summary": dict(sorted(roles.items())),
    }
    if tiers:
        out["tier_summary"] = dict(sorted(tiers.items()))
    if has_costs and units:
        out["army_value"] = int(round(weighted_cost))
        out["avg_unit_cost"] = int(round(total_cost / len(units)))
    if has_men:
        out["men"] = int(round(weighted_men))
    return out


def _is_static_garrison(
    force: dict[str, Any],
    ch: dict[str, Any] | None,
    *,
    governor_cqis: set[int] | None = None,
) -> bool:
    """Distinguish static city/port/governor garrisons from mobile field armies."""
    if ch is None:
        return True
    if governor_cqis and ch.get("cqi") in governor_cqis:
        return True
    if (
        bool(force.get("is_garrison"))
        and bool(ch.get("in_settlement"))
        and isinstance(force.get("upkeep"), (int, float))
        and force["upkeep"] == 0
    ):
        return True
    if ch.get("is_general") or ch.get("is_admiral"):
        return False
    if ch.get("is_colonel"):
        # Replacement colonels temporarily command mobile field armies after a general dies;
        # true static city garrisons are inside a settlement and have zero upkeep.
        if not ch.get("in_settlement"):
            return False
        if (force.get("upkeep") or 0) > 0:
            return False
        return True
    return bool(force.get("is_garrison"))


def _land_garrisons(
    factions: list[dict[str, Any]],
    regions: list[dict[str, Any]],
    db_units: dict[str, dict[str, Any]],
    *,
    governor_cqis: set[int] | None = None,
) -> dict[str, dict[str, Any]]:
    """Use the regional defender count and supplement it with the static land roster."""
    land_regions = {r["garrison_army_cqi"]: r["key"] for r in regions if r.get("garrison_army_cqi")}
    naval_cqis = {r["garrison_navy_cqi"] for r in regions if r.get("garrison_navy_cqi")}
    rosters: dict[str, list[dict[str, Any]]] = {}
    for fac in factions:
        characters = {ch.get("cqi"): ch for ch in fac.get("characters") or [] if ch.get("cqi") is not None}
        for force in fac.get("forces") or []:
            cqi = force.get("force_cqi")
            if force.get("is_navy") or cqi in naval_cqis:
                continue
            if not (force.get("is_garrison") or cqi in land_regions):
                continue
            ch = characters.get(force.get("general_cqi"))
            if not _is_static_garrison(force, ch, governor_cqis=governor_cqis):
                continue
            region = land_regions.get(cqi) or force.get("garrison_region") or (ch or {}).get("region")
            if region:
                rosters.setdefault(region, []).extend(force.get("units") or [])

    garrisons = {}
    for region in regions:
        key = region.get("key")
        if not key:
            continue
        units = rosters.get(key) or []
        count = max(int(region.get("garrison_unit_count") or 0), len(units))
        summary: dict[str, Any] = {"unit_count": count}
        if units:
            roster = _summarize_units(units, db_units=db_units)
            if roster.get("avg_strength_pct") is not None:
                summary["avg_strength_pct"] = roster["avg_strength_pct"]
            if "men" in roster:
                summary["estimated_known_men"] = roster["men"]
            if "army_value" in roster:
                summary["estimated_value"] = roster["army_value"]
        if len(units) < count or (units and region.get("under_siege")):
                summary["units_with_roster_data"] = len(units)
        garrisons[key] = summary
    return garrisons


def _estimate_combat_power(entry: dict[str, Any], *, is_region: bool = False) -> float:
    """Estimate combat power from known army_value/garrison value or fallback unit count."""
    if is_region:
        lg = entry.get("land_garrison") if isinstance(entry.get("land_garrison"), dict) else {}
        if isinstance(lg.get("estimated_value"), (int, float)) and lg["estimated_value"] > 0:
            return float(lg["estimated_value"])
        cnt = int(lg.get("unit_count") or entry.get("garrison_unit_count") or 0)
        raw_pct = lg.get("avg_strength_pct")
        pct = (float(raw_pct) if isinstance(raw_pct, (int, float)) and not isinstance(raw_pct, bool) else 100.0) / 100.0
        return cnt * 350.0 * pct
    if isinstance(entry.get("army_value"), (int, float)) and entry["army_value"] > 0:
        return float(entry["army_value"])
    cnt = int(entry.get("unit_count") or 0)
    raw_pct = entry.get("avg_strength_pct")
    pct = (float(raw_pct) if isinstance(raw_pct, (int, float)) and not isinstance(raw_pct, bool) else 100.0) / 100.0
    return cnt * 400.0 * pct


def _annotate_sally_odds(
    city_regions: list[dict[str, Any]],
    city_armies: list[dict[str, Any]],
    besieger_army_groups: list[list[dict[str, Any]]],
    garrisons: dict[str, dict[str, Any]],
    *,
    for_besieger: bool = False,
) -> None:
    """Compare visible forces in a field sally from the city's perspective."""
    for region in city_regions:
        if not region.get("under_siege"):
            continue
        region_key = region["key"]
        matches = [
            (army, armies)
            for armies in besieger_army_groups
            for army in armies
            if army.get("besieging_region_key") == region_key
            and not (army.get("is_navy") or army.get("is_at_sea"))
            and army.get("x") is not None and army.get("y") is not None
        ]
        if len(matches) != 1:
            continue
        besieger, its_armies = matches[0]
        support = [
            army for army in its_armies
            if army is not besieger
            and not (army.get("is_navy") or army.get("is_at_sea") or army.get("is_besieging"))
            and army.get("unit_count")
            and army.get("x") is not None and army.get("y") is not None
            and _distance(army["x"], army["y"], besieger["x"], besieger["y"])
            <= config.REINFORCEMENT_CANDIDATE_RADIUS
        ]
        besieger_power = _estimate_combat_power(besieger) + sum(_estimate_combat_power(a) for a in support)
        if besieger_power <= 0:
            continue
        inside = [
            army for army in city_armies
            if army.get("region_key") == region_key and army.get("in_settlement")
            and not (army.get("is_navy") or army.get("is_at_sea"))
            and army.get("unit_count")
        ]
        city_power = sum(_estimate_combat_power(a) for a in inside)
        odds = {
            "besieger_cqi": besieger["cqi"],
            "besieger_support_candidates": sorted(a["cqi"] for a in support),
            "city_army_cqis": sorted(a["cqi"] for a in inside),
            "city_vs_besieger": round(city_power / besieger_power, 2) if inside else None,
        }
        garrison = garrisons.get(region_key) or {}
        static_count = garrison.get("units_with_roster_data")
        if static_count:
            static_roster = {**garrison, "unit_count": static_count}
            garrison_power = _estimate_combat_power({"land_garrison": static_roster}, is_region=True)
            odds["city_vs_besieger_if_garrison_joins"] = round((city_power + garrison_power) / besieger_power, 2)
        if inside or static_count:
            entry = besieger if for_besieger else region
            entry["sally_odds"] = odds


def _naval_garrison_power(
    factions: list[dict[str, Any]],
    regions: list[dict[str, Any]],
    db_units: dict[str, dict[str, Any]],
) -> dict[str, float]:
    """Use the roster of the fleet identified by the region's naval garrison CQI."""
    region_by_navy = {r["garrison_navy_cqi"]: r["key"] for r in regions if r.get("garrison_navy_cqi")}
    power = {}
    for faction in factions:
        for force in faction.get("forces") or []:
            region_key = region_by_navy.get(force.get("force_cqi"))
            if region_key and force.get("units"):
                power[region_key] = _estimate_combat_power(_summarize_units(force["units"], db_units))
    return power


def _annotate_naval_assault_odds(
    regions: list[dict[str, Any]],
    own_fleets: list[dict[str, Any]],
    naval_garrison_power: dict[str, float],
) -> None:
    """Estimate a solo fleet attack on a port using the writer's defender preference."""
    for region in regions:
        x, y = region.get("x"), region.get("y")
        if not region.get("has_port") or x is None or y is None:
            continue
        candidates = [
            (_estimate_combat_power(fleet), -_distance(fleet["x"], fleet["y"], x, y), fleet["cqi"])
            for fleet in own_fleets
            if fleet.get("x") is not None and fleet.get("y") is not None
            and _distance(fleet["x"], fleet["y"], x, y) <= config.NEARBY_RADIUS
        ]
        if not candidates:
            continue
        strength, _, cqi = max(candidates)
        if region.get("has_naval_garrison"):
            defender = "naval_garrison"
            defender_power = naval_garrison_power.get(region["key"])
        else:
            defender = "land_garrison"
            defender_power = _estimate_combat_power(region, is_region=True)
        odds: dict[str, Any] = {"best_cqi": cqi, "defender": defender}
        if defender_power is not None and defender_power > 0:
            odds["defender_power"] = int(round(defender_power))
            odds["solo_ratio"] = round(strength / max(100.0, defender_power), 2)
        region["naval_assault_odds"] = odds


def _defending_ally_keys(
    fac_key: str,
    faction_by_key: dict[str, dict[str, Any]],
    own_key: str | None = None,
) -> set[str]:
    raw_fac = faction_by_key.get(fac_key) or {}
    rel_keys: set[str] = set()
    for fld in ("allied_with", "defensive_allies_with", "military_allies_with", "vassals", "vassal_of"):
        for k in raw_fac.get(fld) or []:
            if isinstance(k, str) and k and k != fac_key and k != own_key:
                rel_keys.add(k)
    return rel_keys


def _annotate_assault_odds(
    faction: dict[str, Any],
    own_armies: list[dict[str, Any]],
    *,
    other_by_key: dict[str, dict[str, Any]] | None = None,
    hostile_land_armies: list[dict[str, Any]] | None = None,
    terrain_map: TerrainMap | None = None,
    if_war_declared: bool = False,
    campaign_name: str | None = None,
) -> None:
    """Estimate assault strength and visible relief for current or prospective targets."""
    own_land = [
        a
        for a in own_armies
        if not (a.get("is_navy") or a.get("is_at_sea"))
        and a.get("x") is not None
        and a.get("y") is not None
    ]
    own_amphib = [
        a
        for a in own_armies
        if not a.get("is_navy")
        and a.get("is_at_sea")
        and a.get("x") is not None
        and a.get("y") is not None
    ]
    if not own_land and not own_amphib:
        return

    armies = faction.get("nearby_armies") or []
    regions = faction.get("nearby_regions") or []
    army_by_cqi = {a.get("cqi"): a for a in armies if a.get("cqi") is not None}
    reg_by_key = {r.get("key"): r for r in regions if r.get("key")}

    for is_reg, target in [*[(True, r) for r in regions], *[(False, a) for a in armies]]:
        if target.get("is_navy") or target.get("is_at_sea") or target.get("x") is None or target.get("y") is None:
            continue
        tx, ty = float(target["x"]), float(target["y"])
        pool = own_land + own_amphib if (is_reg and target.get("has_port")) else own_land
        near_own = [a for a in pool if _distance(a["x"], a["y"], tx, ty) <= 65.0]
        if not near_own:
            continue

        def_power = _estimate_combat_power(target, is_region=is_reg)
        pot = target.get("potential_reinforcements") if isinstance(target.get("potential_reinforcements"), dict) else {}
        for da in pot.get("defending_armies") or []:
            da_fk = da.get("faction")
            src = (
                (other_by_key.get(da_fk) or {}).get("nearby_armies")
                if da_fk and other_by_key and da_fk != faction.get("key")
                else armies
            )
            src_map = {a.get("cqi"): a for a in (src or []) if a.get("cqi") is not None} if src is not armies else army_by_cqi
            match = src_map.get(da.get("cqi"))
            if match is not None:
                def_power += _estimate_combat_power(match, is_region=False)
        for dr in pot.get("defending_garrisons") or []:
            src = reg_by_key.get(dr.get("region_key"))
            if src is not None:
                def_power += _estimate_combat_power(src, is_region=True)
        if is_reg and target.get("is_walled"):
            def_power *= 1.15
        denom = max(100.0, def_power)

        best_cqi = None
        best_oa: dict[str, Any] | None = None
        best_solo = 0.0
        best_cluster = 0.0
        best_support: list[int] = []
        best_dist = float("inf")
        support_radius = (
            config.settlement_support_radius(campaign_name, target.get("key"))
            if is_reg
            else config.REINFORCEMENT_CANDIDATE_RADIUS
        )
        in_reach = [a for a in near_own if _distance(a["x"], a["y"], tx, ty) <= config.THREAT_1TURN_RADIUS]
        for oa in in_reach or near_own:
            d_t = _distance(oa["x"], oa["y"], tx, ty)
            solo_v = _estimate_combat_power(oa, is_region=False)
            cluster = [oa]
            if d_t <= support_radius:
                cluster.extend(
                    other for other in pool
                    if other is not oa
                    and bool(other.get("is_at_sea")) == bool(oa.get("is_at_sea"))
                    and _distance(other["x"], other["y"], tx, ty) <= support_radius
                )
            cluster_v = sum(_estimate_combat_power(x, is_region=False) for x in cluster)
            if (cluster_v, solo_v, -d_t) > (best_cluster, best_solo, -best_dist):
                best_cqi = oa.get("cqi")
                best_oa = oa
                best_solo = solo_v
                best_cluster = cluster_v
                best_support = [other["cqi"] for other in cluster[1:]]
                best_dist = d_t

        best_cluster_n = 1 + len(best_support)
        solo_ratio = round(best_solo / denom, 2)
        grouped_ratio = round(best_cluster / denom, 2)
        eff_ratio = grouped_ratio if best_cluster_n > 1 else solo_ratio
        # Check multi-stack rally potential within 35 tiles so nearby armies can converge to besiege/overwhelm.
        rally_pool = sorted(
            (a for a in pool
             if bool(a.get("is_at_sea")) == bool(best_oa and best_oa.get("is_at_sea"))
             and _distance(a["x"], a["y"], tx, ty) <= 35.0),
            key=lambda a: _distance(a["x"], a["y"], tx, ty),
        )[:3]
        rally_power = sum(_estimate_combat_power(x, is_region=False) for x in rally_pool) if len(rally_pool) > best_cluster_n else 0.0
        rally_ratio = round(rally_power / denom, 2) if rally_power > 0 else 0.0
        is_walled_reg = bool(is_reg and target.get("is_walled"))
        can_besiege = False
        if eff_ratio >= 1.25:
            verdict = "FAVORABLE"
        elif eff_ratio >= 0.9:
            verdict = "WINNABLE"
        elif is_walled_reg and (eff_ratio >= 0.72 or rally_ratio >= 1.05):
            verdict = "SIEGE_VIABLE"
            can_besiege = True
        elif eff_ratio >= 0.65:
            verdict = "RISKY_REINFORCE"
        else:
            verdict = "OUTNUMBERED"
        odds: dict[str, Any] = {
            "best_cqi": best_cqi,
            "defender_power": int(round(def_power)),
            "solo_ratio": solo_ratio,
            "verdict": verdict,
        }
        if if_war_declared:
            odds["if_war_declared"] = True
        if not in_reach:
            odds["far_tiles"] = int(round(best_dist))
        if best_cluster_n > 1:
            odds["grouped_ratio"] = grouped_ratio
            odds["support_cqis"] = best_support
        # The strongest army is often not the one standing at the city: name the others that could win alone.
        others = sorted((
            (round(_estimate_combat_power(a, is_region=False) / denom, 2), a["cqi"]) for a in in_reach
            if a.get("cqi") is not None and a is not best_oa and a["cqi"] not in best_support
        ), reverse=True)[:2]
        if also := {cqi: ratio for ratio, cqi in others if ratio >= 0.9}:
            odds["also"] = also
        if rally_ratio > eff_ratio and len(rally_pool) > best_cluster_n:
            odds["rally_ratio"] = rally_ratio
            odds["rally_cqis"] = [x.get("cqi") for x in rally_pool if x.get("cqi") is not None]
        if can_besiege:
            odds["can_besiege"] = True
        if (
            terrain_map is not None
            and best_oa is not None
            and not best_oa.get("is_navy")
            and not best_oa.get("is_at_sea")
            and not (is_reg and best_oa.get("is_besieging") and best_oa.get("besieging_region_key") == target.get("key"))
        ):
            cross_sea, embark_xy = check_cross_sea_embark(
                terrain_map,
                (int(round(float(best_oa["x"]))), int(round(float(best_oa["y"])))),
                (int(round(tx)), int(round(ty))),
            )
            if cross_sea:
                odds["requires_sea_embark"] = True
                if embark_xy is not None:
                    odds["embark_xy"] = [embark_xy[0], embark_xy[1]]

        # Use the straight-line planning radius outside immediate reinforcement range.
        # Keep the nearest substantial visible force beyond it as a separate warning.
        already_counted_cqis = {
            da.get("cqi") for da in (pot.get("defending_armies") or []) if da.get("cqi") is not None
        }
        if not is_reg and target.get("cqi") is not None:
            already_counted_cqis.add(target.get("cqi"))
        threat_pool = hostile_land_armies if hostile_land_armies is not None else [
            a for a in armies if not (a.get("is_navy") or a.get("is_at_sea"))
        ]
        relief_units = 0
        relief_stacks = 0
        relief_power = 0.0
        nearest_relief: float | None = None
        farther_relief: tuple[float, int, dict[str, Any]] | None = None
        for ha in threat_pool:
            if ha.get("is_navy") or ha.get("is_at_sea") or ha.get("x") is None or ha.get("y") is None:
                continue
            hcqi = ha.get("cqi")
            if hcqi is not None and hcqi in already_counted_cqis:
                continue
            d_h = _distance(ha["x"], ha["y"], tx, ty)
            hu = int(ha.get("unit_count") or 0)
            if hu <= 0:
                continue
            if config.REINFORCEMENT_CANDIDATE_RADIUS < d_h <= config.THREAT_1TURN_RADIUS:
                relief_units += hu
                relief_stacks += 1
                relief_power += _estimate_combat_power(ha, is_region=False)
                if nearest_relief is None or d_h < nearest_relief:
                    nearest_relief = d_h
            elif hu >= 6 and config.THREAT_1TURN_RADIUS < d_h <= config.NEARBY_RADIUS:
                if farther_relief is None or (d_h, -hu) < (farther_relief[0], -farther_relief[1]):
                    farther_relief = (d_h, hu, ha)
        if farther_relief is not None:
            distance, units, army = farther_relief
            odds["farther_relief_candidate"] = {
                "cqi": army.get("cqi"), "name": army.get("name"),
                "unit_count": units, "distance": round(distance, 1),
            }
        if relief_units >= 6 and nearest_relief is not None:
            t1_ratio = round(best_cluster / max(100.0, def_power + relief_power), 2)
            odds["enemy_1turn_units"] = relief_units
            odds["enemy_1turn_stacks"] = relief_stacks
            odds["enemy_1turn_nearest_dist"] = round(nearest_relief, 1)
            odds["threat_1turn_ratio"] = t1_ratio

        target["assault_odds"] = odds


def _add_defending_reinforcements(
    faction: dict[str, Any],
    *,
    other_by_key: dict[str, dict[str, Any]] | None = None,
    faction_by_key: dict[str, dict[str, Any]] | None = None,
    own_key: str | None = None,
) -> None:
    """Annotate visible land targets with enemy and allied forces near the battle site."""
    armies = faction.get("nearby_armies") or []
    regions = faction.get("nearby_regions") or []
    fk = str(faction.get("key") or "")
    ally_armies: list[tuple[str, dict[str, Any]]] = []
    if other_by_key and faction_by_key and fk:
        for ally_k in sorted(_defending_ally_keys(fk, faction_by_key, own_key=own_key)):
            ally_fac = other_by_key.get(ally_k)
            if not ally_fac:
                continue
            for aa in ally_fac.get("nearby_armies") or []:
                if not (aa.get("is_navy") or aa.get("is_at_sea")):
                    ally_armies.append((ally_k, aa))

    for target in [*armies, *regions]:
        if target.get("is_navy") or target.get("is_at_sea") or target.get("x") is None or target.get("y") is None:
            continue
        groups = {
            "defending_armies": [
                (army, {"cqi": army["cqi"], "unit_count": army["unit_count"]})
                for army in armies
                if army is not target and not (army.get("is_navy") or army.get("is_at_sea"))
            ] + [
                (army, {"cqi": army["cqi"], "unit_count": army["unit_count"], "faction": ally_k})
                for ally_k, army in ally_armies
            ],
            "defending_garrisons": [
                (region, {"region_key": region["key"], **region["land_garrison"]})
                for region in regions
                if region is not target and (region.get("land_garrison") or {}).get("unit_count")
            ],
        }
        candidates = {}
        for side, entries in groups.items():
            nearby = []
            for entry, details in entries:
                if entry.get("x") is None or entry.get("y") is None:
                    continue
                distance = _distance(entry["x"], entry["y"], target["x"], target["y"])
                if distance <= config.REINFORCEMENT_CANDIDATE_RADIUS:
                    nearby.append({**details, "distance": round(distance, 1)})
            if nearby:
                candidates[side] = sorted(nearby, key=lambda entry: entry["distance"])
        if candidates:
            target["potential_reinforcements"] = candidates
        defending_support = sum(
            entry["unit_count"]
            for group in ("defending_armies", "defending_garrisons")
            for entry in candidates.get(group, [])
        )
        if defending_support:
            primary = target.get("unit_count", target.get("garrison_unit_count", 0))
            target["defender_units_if_candidates_join"] = primary + defending_support


CITY_EXPOSURE_RATIO = 1.25
CITY_EXPOSURE_MIN_ENEMY_UNITS = 6
CITY_DEFENDER_RADIUS = 2.5
CITY_EXPOSURE_RADIUS = 22.0


def _annotate_city_exposure(
    own_regions: list[dict[str, Any]],
    own_armies: list[dict[str, Any]],
    hostile_land_armies: list[dict[str, Any]],
    garrisons: dict[str, Any],
    region_by_key: dict[str, Any],
    hostile_embarked_armies: list[dict[str, Any]] = (),
) -> None:
    """Mark own cities whose garrison ALONE could not hold against visible enemies within one turn.

    Adds `exposure_1t` to the city and `holds_city` to each own army standing in it. This states the
    counterfactual the old `threatened` flag hid (it ignores enemies beyond 16 tiles and is switched off
    while an own army is present). It is recomputed every turn from visible armies only and never blocks
    an order: the prompt rule says attacking the threat, swapping armies or accepting the risk are valid.
    Armies aboard ships count for port cities, which they can assault straight from the sea.
    """
    if not hostile_land_armies and not hostile_embarked_armies:
        return
    land_armies = [
        a for a in own_armies
        if not (a.get("is_navy") or a.get("is_at_sea")) and a.get("x") is not None and a.get("y") is not None
    ]
    for reg in own_regions:
        rk = str(reg.get("key") or "")
        rx, ry = reg.get("x"), reg.get("y")
        if not rk or rx is None or ry is None:
            continue
        near = []
        for ha in [*hostile_land_armies, *(hostile_embarked_armies if reg.get("has_port") else ())]:
            if ha.get("x") is None or ha.get("y") is None:
                continue
            d = _distance(rx, ry, ha["x"], ha["y"])
            if d <= CITY_EXPOSURE_RADIUS and int(ha.get("unit_count") or 0) > 0:
                near.append((d, ha))
        enemy_units = sum(int(ha.get("unit_count") or 0) for _, ha in near)
        if enemy_units < CITY_EXPOSURE_MIN_ENEMY_UNITS:
            continue
        gar_units = int(reg.get("garrison_unit_count") or 0)
        gar_power = _estimate_combat_power(
            {"land_garrison": garrisons.get(rk) or {}, "garrison_unit_count": gar_units}, is_region=True
        ) * (1.15 if _region_has_walls(region_by_key.get(rk) or {}) else 1.0)
        enemy_power = sum(_estimate_combat_power(ha, is_region=False) for _, ha in near)
        if enemy_power <= CITY_EXPOSURE_RATIO * max(100.0, gar_power):
            continue
        holders = [
            a for a in land_armies
            if (a.get("in_settlement") and str(a.get("region_key") or "") == rk)
            or _distance(a["x"], a["y"], rx, ry) <= CITY_DEFENDER_RADIUS
        ]
        d0, h0 = min(near, key=lambda item: item[0])
        exposure: dict[str, Any] = {
            "enemy_units": enemy_units,
            "garrison_units": gar_units,
            "nearest": f"{h0.get('name') or h0.get('cqi')} {int(h0.get('unit_count') or 0)}u@{round(d0, 1)}t",
        }
        at_sea_units = sum(int(ha.get("unit_count") or 0) for _, ha in near if ha.get("is_at_sea"))
        if at_sea_units:
            exposure["enemy_units_at_sea"] = at_sea_units
        if holders:
            exposure["held_by"] = [a.get("cqi") for a in holders]
        reg["exposure_1t"] = exposure
        for a in holders:
            a["holds_city"] = {"region_key": rk, "enemy_units": enemy_units, "garrison_units": gar_units}


NEUTRAL_THREAT_MIN_UNITS = 15
NEUTRAL_THREAT_RADIUS = 25.0


def _annotate_neutral_threats(
    own_regions: list[dict[str, Any]],
    own_armies: list[dict[str, Any]],
    other_factions: list[dict[str, Any]],
    garrisons: dict[str, Any],
    region_by_key: dict[str, Any],
    *,
    war_keys: set[str],
    protected_keys: set[str],
    attitudes: dict[str, Any],
    llm_keys: set[str] | None = None,
    player_key: str | None = None,
) -> None:
    """Flag big armies of factions we are NOT at war with (and have no pact with) that could strike a city.

    Live 6 Dec 2026: Wales' 20-unit army stood 22 -> 11 tiles from Edinburgh (7-unit garrison) for three turns
    while neutral; Scotland moved both armies to Ireland, Wales declared war and took Edinburgh the same turn.
    Kept rare on purpose (~2% of city-turns in 793 captured ones): army >= 15 units, within about one turn,
    stronger than the garrison alone, no NAP/alliance/military access/vassal tie (a trade agreement does not
    exempt), and for native-AI factions an attitude below NEUTRAL_THREAT_MAX_ATTITUDE (LLM courts and the
    human player are flagged at any attitude). Written as `neutral_threat_1t` (a possible threat, not an order) so factions do not turn passive.
    """
    land_armies = [
        a for a in own_armies
        if not (a.get("is_navy") or a.get("is_at_sea")) and a.get("x") is not None and a.get("y") is not None
    ]
    candidates: list[tuple[str, dict[str, Any]]] = []
    for fac in other_factions:
        fk = str(fac.get("key") or "")
        if not fk or fk in war_keys or fk in protected_keys or "rebel" in fk.lower() or fac.get("relation") == "at_war":
            continue
        unbound = fk in (llm_keys or set()) or (player_key is not None and fk == player_key)
        att = attitudes.get(fk)
        if (
            not unbound
            and isinstance(att, (int, float)) and not isinstance(att, bool)
            and att >= config.NEUTRAL_THREAT_MAX_ATTITUDE
        ):
            continue  # a friendly native AI rarely attacks out of the blue
        for na in fac.get("nearby_armies") or []:
            if (
                isinstance(na, dict) and not (na.get("is_navy") or na.get("is_at_sea"))
                and na.get("x") is not None and na.get("y") is not None
                and int(na.get("unit_count") or 0) >= NEUTRAL_THREAT_MIN_UNITS
            ):
                candidates.append((fk, na))
    if not candidates:
        return
    for reg in own_regions:
        rk = str(reg.get("key") or "")
        rx, ry = reg.get("x"), reg.get("y")
        if not rk or rx is None or ry is None:
            continue
        gar_units = int(reg.get("garrison_unit_count") or 0)
        gar_power = _estimate_combat_power(
            {"land_garrison": garrisons.get(rk) or {}, "garrison_unit_count": gar_units}, is_region=True
        ) * (1.15 if _region_has_walls(region_by_key.get(rk) or {}) else 1.0)
        threats = []
        for fk, na in candidates:
            d = _distance(rx, ry, na["x"], na["y"])
            if d <= NEUTRAL_THREAT_RADIUS and _estimate_combat_power(na, is_region=False) > CITY_EXPOSURE_RATIO * max(100.0, gar_power):
                threats.append((d, fk, na))
        if not threats:
            continue
        threats.sort(key=lambda item: item[0])
        holders = [
            a for a in land_armies
            if (a.get("in_settlement") and str(a.get("region_key") or "") == rk)
            or _distance(a["x"], a["y"], rx, ry) <= CITY_DEFENDER_RADIUS
        ]
        entries = []
        for d, fk, na in threats[:2]:
            entry = {
                "faction": fk,
                "army": f"{na.get('name') or na.get('cqi')} {int(na.get('unit_count') or 0)}u@{round(d, 1)}t",
            }
            att = attitudes.get(fk)
            if isinstance(att, (int, float)) and not isinstance(att, bool):
                entry["att"] = format_attitude_tag(att)
            if player_key is not None and fk == player_key:
                entry["controlled_by"] = "human"  # attitude does not bind a human player
            elif fk in (llm_keys or set()):
                entry["controlled_by"] = "llm"  # attitude does not bind another LLM court
            entries.append(entry)
        info: dict[str, Any] = {"armies": entries, "garrison_units": gar_units}
        if holders:
            info["held_by"] = [a.get("cqi") for a in holders]
        reg["neutral_threat_1t"] = info
        for a in holders:
            a.setdefault("guards_city", {"region_key": rk, "possible_threat": entries[0]["faction"]})


def _region_has_walls(reg: dict[str, Any]) -> bool:
    """Return True if a settlement's buildings indicate walls/fortifications requiring siege engines."""
    for slot in reg.get("slots") or []:
        binfo = slot.get("building") or {}
        bkey = str(binfo.get("key") or "").lower()
        chain = str(binfo.get("chain") or "").lower()
        if not bkey or bkey.endswith("_ruins"):
            continue
        if (
            "_walled_" in bkey
            or "_city_major_" in bkey
            or "city_major" in chain
            or bkey.startswith("rom_settlement_")
            or chain.startswith("rom_chain_settlement_")
            or bkey.endswith(("_castle_2", "_castle_3", "_city_2", "_city_3", "_city_4"))
        ):
            return True
    return False


def _format_force_units(units: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Format army unit cards, grouping identical non-commander cards to save prompt tokens."""
    singles: list[dict[str, Any]] = []
    for idx, unit in enumerate(units):
        if not isinstance(unit, dict):
            continue
        pct_raw = unit.get("strength_pct")
        pct_val = round(float(pct_raw), 1) if isinstance(pct_raw, (int, float)) else pct_raw
        entry: dict[str, Any] = {
            "idx": int(unit["index"]) if isinstance(unit.get("index"), int) else idx,
            "key": unit.get("key"),
            "pct": pct_val,
        }
        if unit.get("cqi") is not None:
            entry["cqi"] = unit.get("cqi")
        if unit.get("unit_commander_cqi") is not None:
            entry["cmd"] = True
        singles.append(entry)

    grouped: dict[tuple[Any, Any], list[dict[str, Any]]] = {}
    order_tokens: list[tuple[bool, tuple[Any, Any] | dict[str, Any]]] = []
    for entry in singles:
        if entry.get("cmd"):
            order_tokens.append((True, entry))
            continue
        gkey = (entry.get("key"), entry.get("pct"))
        if gkey not in grouped:
            grouped[gkey] = []
            order_tokens.append((False, gkey))
        grouped[gkey].append(entry)

    formatted: list[dict[str, Any]] = []
    for is_cmd, payload in order_tokens:
        if is_cmd:
            formatted.append(payload)  # type: ignore[arg-type]
            continue
        items = grouped[payload]  # type: ignore[index]
        if len(items) == 1:
            formatted.append(items[0])
            continue
        grp: dict[str, Any] = {
            "key": items[0]["key"],
            "count": len(items),
            "indices": [it["idx"] for it in items],
            "pct": items[0]["pct"],
        }
        cqis = [it["cqi"] for it in items if it.get("cqi") is not None]
        if len(cqis) == len(items):
            grp["cqis"] = cqis
        formatted.append(grp)
    return formatted


def _attach_recruit_options(
    armies: list[dict[str, Any]],
    *,
    recruit_pools_by_cqi: dict[int, list[dict[str, Any]]] | None,
    own_region_keys: set[str],
    db_units: dict[str, dict[str, Any]],
    treasury: int,
    levy_keys: set[str] | None = None,
) -> None:
    """Attach affordable settled/horde recruit_options to friendly mobile armies."""
    if not recruit_pools_by_cqi:
        return
    lkeys = levy_keys or set()
    for army in armies:
        cqi = army.get("cqi")
        if cqi is None or cqi not in recruit_pools_by_cqi:
            continue
        if int(army.get("unit_count") or 0) >= int(army.get("max_units") or 20):
            army["recruit_options"] = []
            continue
        is_horde_army = bool(army.get("is_horde")) or not own_region_keys
        if (not is_horde_army and army.get("region_key") not in own_region_keys) or (
            army.get("is_at_sea") and not army.get("in_port")
        ):
            army["recruit_options"] = []
            continue
        opts: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        for entry in recruit_pools_by_cqi.get(cqi) or []:
            ukey = entry.get("key")
            if not isinstance(ukey, str) or not ukey or ukey in seen_keys:
                continue
            flags = int(entry.get("flags") or 0)
            # Flag bit 0x4000 (16384) marks non-MUSTER / queue-slot state; other bits mean blocked.
            if (flags & ~0x4000) != 0:
                continue
            cost = int(entry.get("cost") or 0)
            if cost <= 0 or cost > treasury:
                continue
            seen_keys.add(ukey)
            uinfo = db_units.get(ukey) or entry  # db_units has only units already on the map or in the levy pool
            low_k = ukey.lower()
            is_instant = (
                bool(entry.get("instant"))
                or ukey in lkeys
                or "_merc" in low_k
                or low_k.startswith("merc_")
            )
            opt: dict[str, Any] = {
                "unit_key": ukey,
                "cost": cost,
                "create_time": uinfo.get("create_time"),
                "upkeep_cost": uinfo.get("upkeep_cost", 0),
                "needs_muster": False if is_instant else ((flags & 0x4000) != 0),
            }
            if is_instant:
                opt["instant"] = True
            opts.append(opt)
        opts.sort(key=lambda o: (o["cost"], o["unit_key"]))
        army["recruit_options"] = opts


def _movement_reading_is_wrong(faction: dict[str, Any]) -> bool:
    """True when every force, garrisons included, reads as having spent its movement.

    Garrisons never march. Live 26 Dec 2026: Rohan (Dawnless Days) read 0 left everywhere on turns when its script
    swaps faction bonuses, yet its armies could march a full turn. In 769 recorded turns only those looked like this.
    """
    spent = {c.get("cqi"): c.get("movement_percent") for c in faction.get("characters") or []}
    forces = [f for f in faction.get("forces") or [] if f.get("general_cqi") in spent]
    return sum(bool(f.get("is_garrison")) for f in forces) >= 2 and all(spent[f["general_cqi"]] == 100 for f in forces)


def _extract_mobile_armies(
    faction: dict[str, Any],
    region_by_key: dict[str, dict[str, Any]],
    db_units: dict[str, dict[str, Any]] | None = None,
    *,
    is_winter: bool = False,
    climate_phase: int = 0,
    cold_y_threshold: float | None = None,
    campaign_name: str | None = None,
    governor_cqis: set[int] | None = None,
    terrain_map: TerrainMap | None = None,
) -> list[dict[str, Any]]:
    char_by_cqi = {ch.get("cqi"): ch for ch in (faction.get("characters") or []) if ch.get("cqi") is not None}
    armies: list[dict[str, Any]] = []

    for force in faction.get("forces") or []:
        if not (force.get("is_army") or force.get("is_navy")):
            continue
        gen_cqi = force.get("general_cqi")
        ch = char_by_cqi.get(gen_cqi)
        if not ch or _is_static_garrison(force, ch, governor_cqis=governor_cqis):
            continue

        stance = short_stance(force.get("stance"))
        # In ATTILA, movement_percent is inverted (0 = full AP, 100 = exhausted).
        spent_pct = int(ch.get("movement_percent") or 0)
        remaining_pct = max(0, min(100, 100 - spent_pct))
        reg_key = ch.get("region")
        reg_info = region_by_key.get(reg_key) if reg_key else None

        raw_units = force.get("units") or []
        unit_summary = _summarize_units(raw_units, db_units=db_units)
        is_besieging = bool(ch.get("is_besieging"))
        is_navy = bool(force.get("is_navy"))
        in_port = bool(ch.get("in_port"))
        in_settlement = bool(ch.get("in_settlement"))
        turns_at_sea = int(ch.get("turns_at_sea") or 0)
        on_water_tile = False
        if terrain_map is not None and not in_settlement and not in_port:
            cx, cy = ch.get("x"), ch.get("y")
            if isinstance(cx, (int, float)) and isinstance(cy, (int, float)):
                on_water_tile = terrain_map.is_water(int(round(float(cx))), int(round(float(cy))))
        is_at_sea = bool(
            (turns_at_sea > 0)
            or (is_navy and not in_port)
            or (not reg_key and not in_settlement)
            or on_water_tile
        )
        can_move = remaining_pct > 0 and stance in ("DEFAULT", "MARCH")
        entry: dict[str, Any] = {
            "cqi": gen_cqi,
            "force_cqi": force.get("force_cqi"),
            "name": _char_name(ch),
            "x": ch.get("x"),
            "y": ch.get("y"),
            "stance": stance,
            "movement_remaining_pct": remaining_pct,
            "can_move": can_move,
            "max_units": 20,
            **unit_summary,
            "units": _format_force_units(raw_units),
        }
        if stance == "MARCH":
            entry["cannot_attack_in_march"] = True
        elif stance in ("SET_CAMP", "MUSTER", "RAIDING", "AMBUSH") and not ch.get("is_besieging") and not is_at_sea:
            entry["can_restore_move_via_default"] = True
            if stance == "MUSTER":  # the game keeps it there until the last recruit arrives (83 of 86 armies, 28 Dec 2026)
                entry["recruits_in_training"] = True
        if isinstance(force.get("upkeep"), (int, float)) and force["upkeep"] > 0:
            entry["upkeep"] = int(round(force["upkeep"]))
        if reg_key:
            entry["region_key"] = reg_key
            if reg_info and reg_info.get("name"):
                entry["region_name"] = reg_info.get("name")
        if is_navy:
            entry["is_navy"] = True
        if is_at_sea:
            entry["is_at_sea"] = True
        if turns_at_sea > 0:
            entry["turns_at_sea"] = turns_at_sea
        if in_port:
            entry["in_port"] = True
        if ch.get("is_blockading"):
            entry["is_blockading"] = True
        if in_settlement:
            entry["in_settlement"] = True
        if ch.get("is_ambushing"):
            entry["is_ambushing"] = True
        if ch.get("is_hidden"):
            entry["is_hidden"] = True
        if is_besieging:
            entry["is_besieging"] = True
            if reg_key:
                entry["besieging_region_key"] = reg_key
        in_open_field = (not in_settlement) and (not in_port) and (not is_navy) and (not is_at_sea)
        in_cold_zone = _is_cold_winter_location(
            ch.get("y"),
            climate_phase,
            campaign_name=campaign_name,
            threshold=cold_y_threshold,
        )
        on_attrition_tile = False
        if terrain_map is not None and in_open_field:
            cx, cy = ch.get("x"), ch.get("y")
            if isinstance(cx, (int, float)) and isinstance(cy, (int, float)):
                on_attrition_tile = terrain_map.is_attrition_tile(
                    int(round(float(cx))), int(round(float(cy))), is_winter=is_winter
                )
        if in_open_field and stance != "SET_CAMP" and ((is_winter and in_cold_zone) or on_attrition_tile):
            entry["winter_attrition_risk"] = True
        avg_pct = unit_summary.get("avg_strength_pct")
        low_card = any(
            u.get("strength_pct") is not None and float(u["strength_pct"]) < 35.0
            for u in raw_units
            if isinstance(u, dict)
        )
        if avg_pct is not None and (float(avg_pct) < 50.0 or (float(avg_pct) < 65.0 and low_card)):
            entry["needs_replenishment"] = True
        armies.append(entry)
    return armies


def attitude_tier(score: Any) -> str | None:
    """Map Attila's numeric diplomatic attitude score to a clear human-readable tier."""
    if not isinstance(score, (int, float)) or isinstance(score, bool):
        return None
    val = int(round(score))
    if val <= -60:
        return "bitter_enemy"
    if val <= -25:
        return "hostile"
    if val <= -8:
        return "unfriendly"
    if val < 15:
        return "neutral"
    if val < 50:
        return "friendly"
    return "trusted_ally"


def format_attitude_tag(score: Any, tier: str | None = None) -> str | None:
    """Format attitude compactly as e.g. '+35(friendly)' or '-42(hostile)'."""
    if not isinstance(score, (int, float)) or isinstance(score, bool):
        return None
    val = int(round(score))
    sign = "+" if val > 0 else ""
    resolved_tier = tier or attitude_tier(val)
    return f"{sign}{val}({resolved_tier})" if resolved_tier else f"{sign}{val}"


def extract_leader_profile(faction: dict[str, Any]) -> dict[str, Any] | None:
    """Extract the faction leader's observed stats and factual profile tags from state."""
    chars = [ch for ch in (faction.get("characters") or []) if isinstance(ch, dict)]
    if not chars:
        return None
    leader_cqi = faction.get("leader_cqi")
    leader = next((ch for ch in chars if ch.get("is_faction_leader") is True), None)
    if leader is None and leader_cqi is not None:
        leader = next((ch for ch in chars if ch.get("cqi") == leader_cqi), None)
    if leader is None:
        return None

    name_parts = [str(leader.get(k) or "").strip() for k in ("forename", "surname")]
    full_name = " ".join(p for p in name_parts if p) or f"Leader #{leader.get('cqi')}"
    out: dict[str, Any] = {"name": full_name}
    if leader.get("cqi") is not None:
        out["cqi"] = leader["cqi"]
    if isinstance(leader.get("age"), (int, float)) and not isinstance(leader.get("age"), bool):
        out["age"] = int(leader["age"])
    if isinstance(leader.get("rank"), (int, float)) and not isinstance(leader.get("rank"), bool):
        out["rank"] = int(leader["rank"])
    if isinstance(leader.get("gravitas"), (int, float)) and not isinstance(leader.get("gravitas"), bool):
        out["gravitas"] = int(leader["gravitas"])
    if isinstance(leader.get("loyalty"), (int, float)) and not isinstance(leader.get("loyalty"), bool):
        out["loyalty"] = int(leader["loyalty"])
    if leader.get("force_cqi") is not None:
        out["role"] = "field_commander"
    elif leader.get("is_politician"):
        out["role"] = "statesman"
    elif leader.get("is_general"):
        out["role"] = "general"

    def _int(key: str) -> int:
        v = leader.get(key)
        return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0

    bf = _int("battles_fought")
    bw = _int("battles_won")
    obw = _int("offensive_battles_won")
    dbw = _int("defensive_battles_won")
    osw = _int("offensive_sieges_won")
    dsw = _int("defensive_sieges_won")
    amb = _int("offensive_ambush_battles_won")
    nav = _int("offensive_naval_battles_won") + _int("defensive_naval_battles_won")
    ntraits = _int("number_of_traits")

    if bf > 0:
        out["battles_fought"] = bf
        out["battles_won"] = bw
    if obw > 0:
        out["offensive_battles_won"] = obw
    if dbw > 0:
        out["defensive_battles_won"] = dbw
    if osw + dsw > 0:
        out["sieges_won"] = osw + dsw
    if amb > 0:
        out["ambushes_won"] = amb
    if nav > 0:
        out["naval_battles_won"] = nav
    if ntraits > 0:
        out["number_of_traits"] = ntraits

    # Strictly factual profile tags derived from observed ruler stats (no fabricated lore).
    tags: list[str] = []
    age = out.get("age")
    rank = out.get("rank", 0)
    gravitas = out.get("gravitas")
    if obw >= 3:
        tags.append("proven_conqueror")
    elif bw >= 2 and bw >= bf - 1:
        tags.append("victorious_commander")
    elif bf >= 3 and bw == 0:
        tags.append("battle_scarred_underdog")
    if osw >= 2:
        tags.append("siege_veteran")
    if amb >= 1:
        tags.append("ambush_tactician")
    if nav >= 2:
        tags.append("naval_commander")
    if isinstance(rank, int) and rank >= 5:
        tags.append("high_rank_veteran")
    if isinstance(gravitas, int) and gravitas >= 50:
        tags.append("commanding_authority")
    if isinstance(age, int):
        if age < 26 and bf == 0:
            tags.append("young_untested_ruler")
        elif age >= 55:
            tags.append("elder_sovereign")
    if out.get("role") == "statesman":
        tags.append("court_statesman")
    if tags:
        out["profile_tags"] = tags
    return out


def proposer_diplomatic_standing(
    state: dict[str, Any] | None,
    faction_key: str,
    other_key: str,
) -> dict[str, Any] | None:
    """Build exact diplomatic standing of `other_key` from `faction_key`'s perspective directly from state."""
    if not isinstance(state, dict) or not faction_key or not other_key:
        return None
    factions = state.get("factions") or []
    own = next((f for f in factions if isinstance(f, dict) and f.get("key") == faction_key), None)
    if not own:
        return None
    other = next((f for f in factions if isinstance(f, dict) and f.get("key") == other_key), None)
    att = (own.get("attitudes") or {}).get(other_key)
    tier = attitude_tier(att)
    standing: dict[str, Any] = {
        "faction_key": other_key,
        "relation": _relation_to(own, other_key),
    }
    if other and other.get("name"):
        standing["name"] = other["name"]
    if att is not None:
        standing["attitude"] = int(round(att)) if isinstance(att, (int, float)) and not isinstance(att, bool) else att
    if tier is not None:
        standing["attitude_tier"] = tier
    treaties = _treaties_with(own, other_key)
    if treaties:
        standing["treaties_with_us"] = treaties
    if other:
        standing["total_regions"] = len(other.get("regions") or [])
        if other.get("at_war_with"):
            standing["at_war_with"] = list(other["at_war_with"])
        if other.get("allied_with"):
            standing["allied_with"] = list(other["allied_with"])
        if other.get("vassals"):
            standing["vassals"] = list(other["vassals"])
        if other.get("vassal_of"):
            standing["vassal_of"] = list(other["vassal_of"])
    return standing


def _relation_to(own_faction: dict[str, Any], other_key: str) -> str:
    if other_key in (own_faction.get("at_war_with") or []):
        return "at_war"
    if other_key in (own_faction.get("allied_with") or []):
        return "allied"
    if other_key in (own_faction.get("trading_with") or []):
        return "trading"
    if other_key in (own_faction.get("non_aggression_pacts_with") or []):
        return "non_aggression"
    return "neutral"


def _treaties_with(own_faction: dict[str, Any], other_key: str) -> list[str]:
    treaties: list[str] = []
    if other_key in (own_faction.get("military_allies_with") or []):
        treaties.append("military_alliance")
    if other_key in (own_faction.get("defensive_allies_with") or []):
        treaties.append("defensive_alliance")
    if other_key in (own_faction.get("allied_with") or []) and "military_alliance" not in treaties and "defensive_alliance" not in treaties:
        treaties.append("alliance")
    if other_key in (own_faction.get("non_aggression_pacts_with") or []):
        treaties.append("non_aggression_pact")
    if other_key in (own_faction.get("trading_with") or []):
        treaties.append("trade_agreement")
    if other_key in (own_faction.get("military_access_with") or []):
        treaties.append("military_access")
    if other_key in (own_faction.get("vassals") or []):
        treaties.append("target_is_our_vassal")
    if other_key in (own_faction.get("vassal_of") or []):
        treaties.append("we_are_vassal_of")
    return treaties


_SANITATION_TOKENS = (
    "water", "sanit", "aqueduct", "sewer", "cistern", "bath", "well",
    "fountain", "bimaristan", "hygiene", "latrine", "drain", "reservoir",
    "plumb", "hospital", "healer", "apothec",
)
_CIVIC_ECONOMY_BRANCH_TOKENS = (
    "bazaar", "market", "estate", "merchant", "commerce", "mint", "bank",
    "trade", "caravan", "toll", "custom", "slaves", "manor",
)
_CIVIC_FOOD_BRANCH_TOKENS = ("bakery", "butcher", "granary", "mill")
_PUBLIC_ORDER_TOKENS = (
    "religion", "church", "mosque", "sunni", "shia", "catholic", "orthodox",
    "islamic", "judaism", "jewish", "pagan", "zoroast", "arian", "christian",
    "temple", "chapel", "monastery", "monestary", "abbey", "cathedral",
    "shrine", "altar", "madrasa", "prison", "security", "watchtower",
    "watch", "guard", "garrison", "tavern", "inn", "alehouse", "arena",
    "amphitheat", "circus", "theatre", "theater", "monument", "statue",
    "greathall", "chieftain", "court", "palace",
)
_RESOURCE_PORT_TOKENS = (
    "port", "harbour", "harbor", "dock", "resource", "gold", "silver",
    "iron", "copper", "lead", "gem", "marble", "salt", "silk", "spice",
    "dye", "fur", "timber", "wine", "mine", "quarry",
)
_FOOD_TOKENS = (
    "agri", "farm", "grain", "wheat", "corn", "barley", "cattle", "sheep",
    "goat", "pig", "swine", "camel", "herd", "pasture", "ranch", "orchard",
    "olive", "fish", "whal", "granary", "food", "mill",
)
_ECONOMY_TOKENS = (
    "industr", "artisan", "craft", "workshop", "carpenter", "textile",
    "cloth", "potter", "glass", "leather", "brick", "mason", "trade",
    "market", "bazaar", "merchant", "caravan", "commerce", "estate",
    "manor", "mint", "bank", "toll", "custom", "slaves",
)
_MILITARY_TOKENS = (
    "military", "barrack", "infantry", "cavalry", "ranged", "archery",
    "siege", "stable", "smith", "forge", "armour", "armor", "weapon",
    "fletcher", "camp", "bedouin", "muster", "training", "warrior", "levy",
)


def _is_building_swap(old_key: str, new_key: str, db_buildings: dict[str, dict[str, Any]]) -> bool:
    """True when `new_key` would replace `old_key` without a higher level (grain_2 -> sheep_2)."""
    numbers = [re.search(r"_(\d+)(?:_[a-z]+)?$", key) for key in (old_key, new_key)]
    if all(numbers):
        old, new = (int(m[1]) for m in numbers)
    else:  # keys without a level number, in some mods
        old, new = ((db_buildings.get(key) or {}).get("level") for key in (old_key, new_key))
    return old is not None and new is not None and int(new) <= int(old)


def classify_building_category(
    building_key: str,
    chain: str = "",
    *,
    slot_type: str | None = None,
    slot_index: int | None = None,
) -> str:
    """Classify a building into a universal functional bucket across Vanilla, MK1212, and overhauls."""
    bk = str(building_key or "").lower()
    ch = str(chain or "").lower()
    combined = f"{ch} {bk}"

    if slot_type == "primary" or (
        slot_index == 0
        and any(t in combined for t in ("_city_", "_castle", "settlement", "stronghold", "keep"))
    ):
        return "primary"
    if slot_type == "port":
        return "food" if "fish" in bk else "resource_port"
    if any(t in combined for t in _SANITATION_TOKENS):
        return "sanitation"
    # Distinguish wealth/food sub-branches inside multi-branch civic chains before checking PO/civic
    if any(t in bk for t in _CIVIC_FOOD_BRANCH_TOKENS):
        return "food"
    if any(t in bk for t in _CIVIC_ECONOMY_BRANCH_TOKENS):
        return "economy"
    if any(t in combined for t in _PUBLIC_ORDER_TOKENS):
        return "public_order"
    if any(t in combined for t in _RESOURCE_PORT_TOKENS):
        return "food" if "fish" in bk else "resource_port"
    if any(t in combined for t in _FOOD_TOKENS):
        return "food"
    if any(t in combined for t in _ECONOMY_TOKENS):
        return "economy"
    if any(t in combined for t in _MILITARY_TOKENS):
        return "military"
    if "civic" in combined:
        return "civic_po_econ"
    return "other"


def _building_diversity_group(building_key: str, chain: str = "", slot_index: int | None = None) -> str:
    """Return a mod-agnostic chain/stem group key so round-robin works even for unknown mod chains."""
    if chain:
        return str(chain).lower()
    bk = str(building_key or "").lower()
    parts = [p for p in bk.split("_") if p and not p.isdigit() and p not in ("major", "minor")]
    if len(parts) >= 4:
        return "_".join(parts[:4])
    return f"slot{slot_index}:{bk}"


def hand_construction_to_native_ai(briefing: dict[str, Any]) -> dict[str, Any]:
    """Return a prompt copy without construction choices, for factions whose buildings Attila's AI manages.

    Existing `slots` stay (what a city already has still matters for recruitment and defence); build and
    repair options, the demolition hint and Hybrid's interior build suggestions are removed.
    """
    own = briefing.get("our_faction")
    if not isinstance(own, dict):
        return {**briefing, "native_construction": True}
    our = {k: v for k, v in own.items() if k != "redevelop_for_military_hint"}
    if isinstance(our.get("regions"), list):
        our["regions"] = [
            {k: v for k, v in reg.items() if k not in ("build_options", "repair_options")}
            if isinstance(reg, dict) else reg
            for reg in our["regions"]
        ]
    if isinstance(our.get("interior_summary"), dict):
        our["interior_summary"] = {
            k: v for k, v in our["interior_summary"].items()
            if k not in ("top_interior_upgrades", "native_ai_handles_routine_builds")
        }
    return {**briefing, "our_faction": our, "native_construction": True}


def rank_and_diversify_build_options(
    reg: dict[str, Any],
    options: list[dict[str, Any]],
    *,
    max_options: int = 6,
    db_buildings: dict[str, dict[str, Any]] | None = None,
    slot_types_by_idx: dict[int, str] | None = None,
    prior_rank_by_key: dict[str, tuple[Any, ...]] | None = None,
    has_food_shortage: bool = False,
    losing_money: bool = False,
) -> list[dict[str, Any]]:
    """Rank and diversify region build_options by regional need, upgrade value, and chain/category variety."""
    if max_options <= 0 or not options:
        return []

    raw_po = reg.get("public_order")
    po = float(raw_po) if isinstance(raw_po, (int, float)) and not isinstance(raw_po, bool) else 0.0
    raw_san = reg.get("sanitation")
    raw_sq = reg.get("squalor")
    has_san_pair = (
        isinstance(raw_san, (int, float))
        and not isinstance(raw_san, bool)
        and isinstance(raw_sq, (int, float))
        and not isinstance(raw_sq, bool)
    )
    san = float(raw_san) if has_san_pair else 0.0
    sq = float(raw_sq) if has_san_pair else 0.0

    reb_risk = str(reg.get("rebellion_risk") or "")
    needs_san = has_san_pair and san < sq
    tight_san = has_san_pair and san == sq and sq > 0
    severe_po = po <= -35.0 or reb_risk in ("high", "imminent")
    needs_po = severe_po or po <= -10.0

    # Derive slot types from reg['slots'] when not explicitly passed (e.g. called from imperial.py).
    if slot_types_by_idx is None:
        slot_types_by_idx = {}
        for sl in reg.get("slots") or []:
            if isinstance(sl, dict) and isinstance(sl.get("slot_index"), int) and sl.get("type"):
                slot_types_by_idx[int(sl["slot_index"])] = str(sl["type"])

    calm_upg_cat_order = {
        "primary": 0,
        "resource_port": 1,
        "economy": 2,
        "civic_po_econ": 2,
        "food": 3,
        "sanitation": 3 if tight_san else 4,
        "public_order": 4,
        "military": 5,
        "other": 6,
    }
    calm_new_cat_order = {
        "resource_port": 0,
        "economy": 1,
        "civic_po_econ": 1,
        "food": 2,
        "sanitation": 2 if tight_san else 3,
        "public_order": 3 if po < 0 else 4,
        "military": 4,
        "primary": 0,
        "other": 5,
    }

    enriched: list[dict[str, Any]] = []
    for opt in options:
        if not isinstance(opt, dict):
            continue
        bk = str(opt.get("building_key") or "")
        sidx = int(opt.get("slot_index") or 0)
        binfo = (db_buildings or {}).get(bk) or {}
        chain = str(opt.get("chain") or binfo.get("chain") or "")
        stype = slot_types_by_idx.get(sidx)
        cat = classify_building_category(bk, chain, slot_type=stype, slot_index=sidx)
        div_group = _building_diversity_group(bk, chain, sidx)
        cost = int(opt.get("cost") or 0)
        upkeep = int(opt.get("upkeep_cost") if opt.get("upkeep_cost") is not None else (binfo.get("upkeep_cost") or 0))
        prior = (prior_rank_by_key or {}).get(bk, (0,))
        is_swap = opt.get("kind") == "swap"
        old_key = str(opt.get("from_building") or "")
        # Grain for sheep does not end a food shortage: such a swap is never urgent.
        same_use = is_swap and cat == classify_building_category(old_key, slot_type=stype, slot_index=sidx)

        urgency = 0
        if same_use:
            pass
        elif needs_san and cat == "sanitation":
            urgency = -32 if (sq - san >= 2.0 or severe_po) else -30
        elif severe_po and cat == "public_order":
            urgency = -29
        elif severe_po and cat == "civic_po_econ":
            urgency = -26
        elif has_food_shortage and cat == "food":
            urgency = -25
        elif needs_po and cat == "public_order":
            urgency = -23
        elif needs_po and cat == "civic_po_econ":
            urgency = -20

        upkeep_pen = 1 if (losing_money and urgency == 0 and upkeep > 0) else 0
        is_upg = opt.get("kind") == "upgrade"
        if is_swap:  # full price for no higher level: after upgrades and new buildings
            sort_key = (urgency, 2, calm_upg_cat_order.get(cat, 6), upkeep_pen, -cost, sidx, bk)
        elif is_upg:
            cat_rank = calm_upg_cat_order.get(cat, 6)
            # Prefer higher-tier / higher-impact investments over cheap filler when calm,
            # while putting upgrades ahead of non-urgent new buildings.
            sort_key = (urgency, 0, cat_rank, upkeep_pen, -cost, sidx, bk)
        else:
            cat_rank = calm_new_cat_order.get(cat, 5)
            # Keep structural slot/culture priorities (e.g. port/resource non-secondary before secondary,
            # native faction chains before unfamiliar ones), then category need, then higher-return investment.
            sort_key = (urgency, 1, prior, upkeep_pen, cat_rank, -cost, sidx, bk)

        enriched.append(
            {
                "opt": opt,
                "bk": bk,
                "sidx": sidx,
                "cat": cat,
                "group": div_group,
                "urgency": urgency,
                "is_upg": is_upg,
                "is_swap": is_swap,
                "sort_key": sort_key,
            }
        )

    enriched.sort(key=lambda item: item["sort_key"])

    upgrades = [it for it in enriched if it["is_upg"]]
    new_blds = [it for it in enriched if not it["is_upg"] and not it["is_swap"]]
    swaps = [it for it in enriched if it["is_swap"]]

    # 1. Deduplicate branching upgrades: Pass-1 takes best 1 upgrade per occupied slot; extras go to overflow.
    upg_pass1: list[dict[str, Any]] = []
    upg_overflow: list[dict[str, Any]] = []
    seen_upg_slots: set[int] = set()
    for it in upgrades:
        if it["sidx"] not in seen_upg_slots:
            seen_upg_slots.add(it["sidx"])
            upg_pass1.append(it)
        else:
            upg_overflow.append(it)

    # 2. Diversify new_building candidates: Pass-1 takes at most 1 per distinct chain/group,
    #    preferring unseen functional categories first so civic_major never crowds out water/religion/economy.
    new_by_cat_unseen: list[dict[str, Any]] = []
    new_other_groups: list[dict[str, Any]] = []
    new_overflow: list[dict[str, Any]] = []
    seen_groups: set[str] = set()
    seen_cats: set[str] = set()
    for it in new_blds:
        if it["group"] not in seen_groups:
            seen_groups.add(it["group"])
            if it["cat"] not in seen_cats:
                seen_cats.add(it["cat"])
                new_by_cat_unseen.append(it)
            else:
                new_other_groups.append(it)
        else:
            new_overflow.append(it)
    new_pass1 = new_by_cat_unseen + new_other_groups

    # 3. Allocate max_options fairly so empty buildable slots are never starved to 0 options by upgrades,
    #    and urgent regional needs (sanitation < squalor, PO crisis, food shortage) always make the cut.
    selected: list[dict[str, Any]] = []
    selected_ids: set[int] = set()

    def _take(item: dict[str, Any]) -> None:
        oid = id(item["opt"])
        if oid not in selected_ids and len(selected) < max_options:
            selected_ids.add(oid)
            selected.append(item)

    # First lock in urgent crisis solutions (at most 1 best per urgent category first so both san + PO fit!).
    urgent_cats_taken: set[str] = set()
    for it in [*upg_pass1, *new_pass1, *swaps]:
        if it["urgency"] < 0 and it["cat"] not in urgent_cats_taken:
            urgent_cats_taken.add(it["cat"])
            _take(it)

    # Reserve 2 slots for diversified empty-slot new buildings on full briefings (max_options >= 5)
    # so branching upgrades never starve an empty slot to 0 options (urgent new fixes are already locked in above).
    if new_pass1 and max_options >= 5:
        min_new_quota = 2
        already_new = sum(1 for it in selected if not it["is_upg"] and not it["is_swap"])
        need_more_new = max(0, min(len(new_pass1) - already_new, min_new_quota - already_new))
        upg_cap_now = max(0, max_options - len(selected) - need_more_new)
    else:
        upg_cap_now = max_options - len(selected)

    added_upg = 0
    for it in upg_pass1:
        if added_upg >= upg_cap_now:
            break
        before = len(selected)
        _take(it)
        if len(selected) > before:
            added_upg += 1

    for it in new_pass1:
        _take(it)
    for it in upg_pass1:
        _take(it)
    for it in upg_overflow:
        _take(it)
    for it in [*new_overflow, *swaps]:
        _take(it)

    # Return in final priority order (urgent crisis fixes first, then upgrades, then diversified new buildings).
    selected.sort(key=lambda item: item["sort_key"])
    return [it["opt"] for it in selected[:max_options]]


def _build_region_slots_and_options(
    reg: dict[str, Any],
    *,
    treasury: int,
    db_buildings: dict[str, dict[str, Any]],
    by_chain: dict[str, list[tuple[str, dict[str, Any]]]],
    faction_secondary_chains: list[str],
    non_secondary_chains: set[str],
    locked_slots: dict[str, str] | None = None,
    busy_slots: set[str] | None = None,
    unbuilt_locked_slots: set[str] | None = None,
    major_only_chains: set[str] | None = None,
    minor_only_chains: set[str] | None = None,
    excluded_bkey_prefixes: set[str] | None = None,
    buildable_by_slot: dict[str, list[str]] | None = None,
    buildable_cost_by_slot: dict[str, dict[str, int]] | None = None,
    max_options: int = 6,
    has_food_shortage: bool = False,
    losing_money: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Summarize a region's building slots and valid affordable build/upgrade options."""
    raw_slots = reg.get("slots") or []
    slot_summaries: list[dict[str, Any]] = []
    options: list[dict[str, Any]] = []

    reg_key = str(reg.get("key") or "")
    region_probed = bool(
        isinstance(buildable_by_slot, dict)
        and any(str(k).startswith(f"{reg_key}:") for k in buildable_by_slot)
    )
    primary_key = raw_slots[0].get("building", {}).get("key") if raw_slots and raw_slots[0].get("has_building") else None
    primary_chain = raw_slots[0].get("building", {}).get("chain") if raw_slots and raw_slots[0].get("has_building") else None
    primary_lvl = max(1, int(db_buildings.get(primary_key or "", {}).get("level", 1)))
    pk_low = f"{primary_key or ''} {primary_chain or ''}".lower()
    is_major_city = "city_major" in pk_low or "city_walled" in pk_low
    is_minor_city = "city_minor" in pk_low or "city_unwalled" in pk_low

    prefixes: set[str] = set()
    reg_chains: set[str] = set()
    reg_building_keys: set[str] = set()
    first_empty_sec_idx: int | None = None
    stop_empty_sec = False
    probed_upgrades_by_slot: list[list[dict[str, Any]]] = []
    probed_new_candidates: list[tuple[tuple[int, int, str], dict[str, Any]]] = []

    for idx, slot in enumerate(raw_slots):
        has_bld = bool(slot.get("has_building"))
        bld = slot.get("building") or {}
        bkey = bld.get("key") if has_bld else None
        chain = bld.get("chain") if has_bld else None
        if bkey:
            reg_building_keys.add(bkey)
            parts = bkey.split("_")
            if len(parts) >= 3:
                prefixes.add("_".join(parts[:3]) + "_")
        if chain:
            reg_chains.add(chain)
        is_known_locked = bool(
            (
                locked_slots
                and primary_key
                and locked_slots.get(f"{reg_key}:{idx}") == primary_key
            )
            or (unbuilt_locked_slots and f"{reg_key}:{idx}" in unbuilt_locked_slots)
        )
        is_busy = bool(busy_slots and f"{reg_key}:{idx}" in busy_slots)
        if not has_bld and slot.get("type") == "secondary":
            if is_known_locked:
                stop_empty_sec = True
            elif not is_busy and not stop_empty_sec and first_empty_sec_idx is None:
                first_empty_sec_idx = idx

        if has_bld:
            hp = bld.get("health_pct")
            slot_entry: dict[str, Any] = {
                "slot_index": idx,
                "type": slot.get("type"),
                "has_building": True,
                "building_key": bkey,
                "chain": chain,
            }
            if isinstance(hp, (int, float)) and hp < 100:
                slot_entry["health_pct"] = round(float(hp), 1) if isinstance(hp, float) and not hp.is_integer() else hp
            slot_summaries.append(slot_entry)

        if region_probed:
            slot_probe_key = f"{reg_key}:{idx}"
            if is_busy or is_known_locked or slot_probe_key not in (buildable_by_slot or {}):
                continue
            legal_keys = (buildable_by_slot or {}).get(slot_probe_key) or []
            if not isinstance(legal_keys, list) or not legal_keys:
                continue
            if (not has_bld) and slot.get("type") == "secondary" and idx != first_empty_sec_idx:
                continue
            real_costs = (buildable_cost_by_slot or {}).get(slot_probe_key) or {}
            seen_slot_keys: set[str] = set()
            slot_upgrades: list[dict[str, Any]] = []
            for cand_key in legal_keys:
                ckey = str(cand_key or "").strip()
                if not ckey or ckey in seen_slot_keys or ckey in reg_building_keys:
                    continue
                seen_slot_keys.add(ckey)
                if busy_slots and (f"{reg_key}:{ckey}" in busy_slots or f"*:{ckey}" in busy_slots):
                    continue
                cinfo = db_buildings.get(ckey) or {}
                cost = int(real_costs.get(ckey, cinfo.get("create_cost", 0)))
                if cost > 0 and cost > treasury:
                    continue
                if has_bld:
                    slot_upgrades.append(
                        {
                            "kind": "swap" if _is_building_swap(str(bkey or ""), ckey, db_buildings) else "upgrade",
                            "slot_index": idx,
                            "from_building": bkey,
                            "building_key": ckey,
                            "cost": cost,
                            "create_time": cinfo.get("create_time"),
                            **_nonzero_upkeep(cinfo),
                        }
                    )
                else:
                    c_chain = str(cinfo.get("chain") or "")
                    in_fac = 0 if c_chain and c_chain in faction_secondary_chains else 1
                    non_sec_prio = 0 if slot.get("type") != "secondary" else 1
                    probed_new_candidates.append(
                        (
                            (non_sec_prio, in_fac, ckey),
                            {
                                "kind": "new_building",
                                "slot_index": idx,
                                "building_key": ckey,
                                "cost": cost,
                                "create_time": cinfo.get("create_time"),
                                **_nonzero_upkeep(cinfo),
                            },
                        )
                    )
            if slot_upgrades:
                probed_upgrades_by_slot.append(slot_upgrades)
            continue

        # Fallback (unprobed/offline): check direct next-level upgrade for occupied slots.
        if has_bld and bkey and chain and bkey in db_buildings and not is_busy:
            cur_lvl = int(db_buildings[bkey].get("level", 0))
            is_primary = slot.get("type") == "primary"
            stem_parts = bkey.rsplit("_", 1)
            has_lvl_suffix = len(stem_parts) == 2 and stem_parts[1].isdigit()
            cur_stem = stem_parts[0] if has_lvl_suffix else bkey
            for next_key, next_info in by_chain.get(chain, []):
                next_lvl = int(next_info.get("level", 0))
                cost = int(next_info.get("create_cost", 0))
                if next_lvl != cur_lvl + 1 or cost <= 0 or cost > treasury:
                    continue
                if not is_primary and next_lvl > primary_lvl:
                    continue
                if (is_primary or has_lvl_suffix) and not next_key.startswith(cur_stem + "_"):
                    continue
                if next_key in reg_building_keys:
                    continue
                if next_key.endswith(("_generic", "_generic_1")):
                    continue
                if busy_slots and (f"{reg_key}:{next_key}" in busy_slots or f"*:{next_key}" in busy_slots):
                    continue
                if excluded_bkey_prefixes and any(next_key.startswith(ep) for ep in excluded_bkey_prefixes):
                    continue
                if any(tok in next_key for tok in _FOREIGN_SUBCULTURE_TOKENS):
                    continue
                options.append(
                    {
                        "kind": "upgrade",
                        "slot_index": idx,
                        "from_building": bkey,
                        "building_key": next_key,
                        "cost": cost,
                        "create_time": next_info.get("create_time"),
                        **_nonzero_upkeep(next_info),
                    }
                )
                break

    slot_types_by_idx: dict[int, str] = {
        idx: str(sl.get("type"))
        for idx, sl in enumerate(raw_slots)
        if isinstance(sl, dict) and sl.get("type")
    }

    if region_probed:
        all_probed: list[dict[str, Any]] = []
        for sl_opts in probed_upgrades_by_slot:
            all_probed.extend(sl_opts)
        prior_map: dict[str, tuple[Any, ...]] = {}
        for pr_key, opt in probed_new_candidates:
            # Strip trailing alphabetical ckey from structural priority tuple (non_sec_prio, in_fac)
            prior_map[str(opt.get("building_key") or "")] = pr_key[:2]
            all_probed.append(opt)
        ranked_probed = rank_and_diversify_build_options(
            reg,
            all_probed,
            max_options=max_options,
            db_buildings=db_buildings,
            slot_types_by_idx=slot_types_by_idx,
            prior_rank_by_key=prior_map,
            has_food_shortage=has_food_shortage,
            losing_money=losing_money,
        )
        return slot_summaries, ranked_probed

    # Add base building options for the lowest empty secondary slot (unprobed/offline fallback).
    prior_fallback: dict[str, tuple[Any, ...]] = {}
    if first_empty_sec_idx is not None and db_buildings:
        _universal_prefixes = ("att_bld_all_", "att_bld_religion_", "mk_bld_all_", "mk_bld_religion_", "rom_bld_all_")
        culture_prefixes = {p for p in prefixes if not p.startswith(_universal_prefixes)}
        primary_culture_prefix: str | None = None
        if primary_key:
            p_parts = str(primary_key).split("_")
            if len(p_parts) >= 3:
                cand_pref = "_".join(p_parts[:3]) + "_"
                if not cand_pref.startswith(_universal_prefixes):
                    primary_culture_prefix = cand_pref
        ordered_chains = list(faction_secondary_chains) + [
            c for c in sorted(by_chain) if c not in faction_secondary_chains
        ]
        for chain in ordered_chains:
            ch_low = chain.lower()
            if (
                chain in reg_chains
                or chain in non_secondary_chains
                or chain.startswith("att_bch_resources_")
                or "resource_" in ch_low
                or "_resource" in ch_low
            ):
                continue
            if is_minor_city and ("_major" in ch_low or (major_only_chains and chain in major_only_chains)):
                continue
            if is_major_city and ("_minor" in ch_low or (minor_only_chains and chain in minor_only_chains)):
                continue
            entries = by_chain.get(chain, [])
            if not entries:
                continue
            min_lvl = int(entries[0][1].get("level", 0))
            if min_lvl > 1:
                continue
            if min_lvl == 1:
                # Reject Tier-2+ chain roots (e.g. '*_2') when Tier-1 wasn't seen on map, while allowing '*_1' base chains.
                has_t1_key = any(
                    not (
                        len(bk.rsplit("_", 1)) == 2
                        and bk.rsplit("_", 1)[1].isdigit()
                        and int(bk.rsplit("_", 1)[1]) >= 2
                    )
                    for bk, binfo in entries
                    if int(binfo.get("level", 0)) == 1
                )
                if not has_t1_key:
                    continue
            in_faction_chains = 0 if chain in faction_secondary_chains else 1
            for bkey, binfo in entries:
                cost = int(binfo.get("create_cost", 0))
                if int(binfo.get("level", 0)) != min_lvl or cost <= 0 or cost > treasury:
                    continue
                if bkey.endswith(("_generic", "_generic_1")):
                    continue
                if busy_slots and (f"{reg_key}:{bkey}" in busy_slots or f"*:{bkey}" in busy_slots):
                    continue
                if excluded_bkey_prefixes and any(bkey.startswith(ep) for ep in excluded_bkey_prefixes):
                    continue
                if primary_culture_prefix and not bkey.startswith(_universal_prefixes):
                    bk_parts = str(bkey).split("_")
                    if len(bk_parts) >= 3:
                        bk_pref = "_".join(bk_parts[:3]) + "_"
                        if bk_pref != primary_culture_prefix:
                            continue
                if in_faction_chains > 0 and not any(bkey.startswith(p) for p in culture_prefixes):
                    continue
                foreign_pen = 1 if any(tok in bkey for tok in _FOREIGN_SUBCULTURE_TOKENS) else 0
                prefix_pen = 0 if any(bkey.startswith(p) for p in prefixes) else 1
                prior_fallback[bkey] = (in_faction_chains, foreign_pen, prefix_pen)
                options.append(
                    {
                        "kind": "new_building",
                        "slot_index": first_empty_sec_idx,
                        "building_key": bkey,
                        "cost": cost,
                        "create_time": binfo.get("create_time"),
                        **_nonzero_upkeep(binfo),
                    }
                )

    ranked_fallback = rank_and_diversify_build_options(
        reg,
        options,
        max_options=max_options,
        db_buildings=db_buildings,
        slot_types_by_idx=slot_types_by_idx,
        prior_rank_by_key=prior_fallback,
        has_food_shortage=has_food_shortage,
        losing_money=losing_money,
    )
    return slot_summaries, ranked_fallback


def _format_army_siege(
    probe: dict[str, Any] | None,
    reg: dict[str, Any] | None,
) -> dict[str, Any] | None:
    if isinstance(probe, dict) and probe.get("has_siege"):
        return {
            "has_siege": True,
            "can_assault": bool(probe.get("can_assault")),
            "turns_besieged": probe.get("turns_besieged"),
            "turns_until_attrition": probe.get("turns_until_attrition"),
            "turns_until_surrender": probe.get("turns_until_surrender"),
            "remaining_build_points": probe.get("remaining_build_points"),
            "completed": list(probe.get("completed") or []),
            "queued": [
                {
                    "key": q.get("key"),
                    "progress": q.get("progress"),
                    "cost": q.get("cost"),
                }
                for q in (probe.get("queued") or [])
                if isinstance(q, dict)
            ],
            "available": list(probe.get("available") or []),
        }
    if isinstance(reg, dict) and reg.get("under_siege"):
        can_assault_val = reg.get("can_assault")
        return {
            "has_siege": True,
            "can_assault": can_assault_val if isinstance(can_assault_val, bool) else (not _region_has_walls(reg)),
        }
    return None


def _format_region_siege(probe: dict[str, Any] | None) -> dict[str, Any] | None:
    if not (isinstance(probe, dict) and probe.get("has_siege")):
        return None
    can_assault = bool(probe.get("can_assault"))
    queued_count = int(probe.get("queued_count") or len(probe.get("queued") or []))
    out: dict[str, Any] = {
        "can_assault": can_assault,
        "turns_besieged": probe.get("turns_besieged"),
        "turns_until_attrition": probe.get("turns_until_attrition"),
        "turns_until_surrender": probe.get("turns_until_surrender"),
        "completed": list(probe.get("completed") or []),
        "queued_count": queued_count,
    }
    if not can_assault and queued_count > 0:
        out["can_assault_next_turn"] = True
    return out


def _compute_power_ranks(
    factions: list[dict[str, Any]],
    db_units: dict[str, dict[str, Any]],
    *,
    governor_cqis: set[int] | None = None,
) -> dict[str, int]:
    """Rank all active factions (1 = strongest) from mobile force value and region count."""
    scored: list[tuple[float, str]] = []
    for fac in factions:
        fkey = fac.get("key")
        if not fkey:
            continue
        char_by_cqi = {ch.get("cqi"): ch for ch in (fac.get("characters") or []) if ch.get("cqi") is not None}
        army_score = 0.0
        for force in fac.get("forces") or []:
            if not (force.get("is_army") or force.get("is_navy")):
                continue
            ch = char_by_cqi.get(force.get("general_cqi"))
            if _is_static_garrison(force, ch, governor_cqis=governor_cqis):
                continue
            for u in force.get("units") or []:
                if not isinstance(u, dict):
                    continue
                uinfo = db_units.get(str(u.get("key") or "")) or {}
                cost = float(uinfo.get("recruitment_cost") or 400.0)
                pct = float(u["strength_pct"]) / 100.0 if u.get("strength_pct") is not None else 1.0
                army_score += cost * pct
        total_score = army_score + 1500.0 * len(fac.get("regions") or [])
        scored.append((-total_score, str(fkey)))
    scored.sort()
    return {fkey: idx + 1 for idx, (_, fkey) in enumerate(scored)}


def build_briefing(
    state: dict[str, Any],
    faction_key: str,
    *,
    player_faction_key: str | None = None,
    nearby_radius: float = config.NEARBY_RADIUS,
    war_nearby_radius: float = config.WAR_NEARBY_RADIUS,
    diplomacy_radius: float = config.DIPLOMACY_RADIUS,
    max_diplomacy_factions: int = config.MAX_DIPLOMACY_FACTIONS,
    locked_slots: dict[str, str] | None = None,
    busy_slots: set[str] | None = None,
    unbuilt_locked_slots: set[str] | None = None,
    buildable_by_slot: dict[str, list[str]] | None = None,
    buildable_cost_by_slot: dict[str, dict[str, int]] | None = None,
    buildable_meta: dict[str, dict[str, Any]] | None = None,
    faction_finance: dict[str, Any] | None = None,
    incoming_offers: list[dict[str, Any]] | None = None,
    recruit_pools_by_cqi: dict[int, list[dict[str, Any]]] | None = None,
    siege_by_cqi: dict[int, dict[str, Any]] | None = None,
    siege_by_region: dict[str, dict[str, Any]] | None = None,
    force_management: dict[str, Any] | None = None,
    terrain_map: TerrainMap | None = None,
    respect_fog_of_war: bool = True,
    include_map: bool = True,
    derived_cache: dict[str, Any] | None = None,
    include_leader_profile: bool = True,
) -> dict[str, Any]:
    """Extract a compact strategic, economic, and diplomatic briefing for `faction_key`."""
    factions = state.get("factions") or []
    faction_by_key = {f.get("key"): f for f in factions if f.get("key")}
    if faction_key not in faction_by_key:
        raise ValueError(f"Faction {faction_key!r} not found in state.json")

    own = faction_by_key[faction_key]
    player_key = player_faction_key or state.get("player_faction")
    regions = state.get("regions") or []
    db_buildings_raw: dict[str, dict[str, Any]] = state.get("db_buildings") or {}
    db_units: dict[str, dict[str, Any]] = state.get("db_units") or {}
    cache_sig = (
        id(regions),
        id(db_buildings_raw),
        id(db_units),
        len(factions),
        state.get("turn"),
        state.get("request_id"),
    )
    cached_entry: dict[str, Any] | None = None
    if derived_cache is not None:
        with _DERIVED_CACHE_LOCK:
            cand = derived_cache.get("_entry")
            if isinstance(cand, dict) and cand.get("_sig") == cache_sig:
                cached_entry = cand
            elif derived_cache.get("_sig") == cache_sig:
                cached_entry = dict(derived_cache)
    if cached_entry is not None:
        region_by_key = cached_entry["region_by_key"]
        governor_cqis = cached_entry["governor_cqis"]
        garrisons = cached_entry["garrisons"]
        base_by_chain = cached_entry["by_chain"]
        non_secondary_chains = cached_entry["non_secondary_chains"]
        major_only_chains = cached_entry["major_only_chains"]
        minor_only_chains = cached_entry["minor_only_chains"]
        power_ranks = cached_entry["power_ranks"]
    else:
        region_by_key = {r.get("key"): r for r in regions if r.get("key")}
        governor_cqis = {
            r["governor_cqi"]
            for r in regions
            if isinstance(r, dict) and r.get("governor_cqi") is not None
        }
        garrisons = _land_garrisons(factions, regions, db_units, governor_cqis=governor_cqis)
        base_by_chain: dict[str, list[tuple[str, dict[str, Any]]]] = {}
        for bkey, binfo in db_buildings_raw.items():
            base_by_chain.setdefault(binfo.get("chain", ""), []).append((bkey, binfo))
        for items in base_by_chain.values():
            items.sort(key=lambda kv: (int(kv[1].get("level", 0)), int(kv[1].get("create_cost", 0)), kv[0]))

        non_secondary_chains = {
            slot.get("building", {}).get("chain")
            for r in regions
            for slot in (r.get("slots") or [])
            if slot.get("type") != "secondary" and slot.get("has_building") and slot.get("building", {}).get("chain")
        }

        major_sec_seen: set[str] = set()
        minor_sec_seen: set[str] = set()
        for r in regions:
            r_slots = r.get("slots") or []
            if not r_slots or not r_slots[0].get("has_building"):
                continue
            p_bld = r_slots[0].get("building") or {}
            p_tag = f"{p_bld.get('key') or ''} {p_bld.get('chain') or ''}".lower()
            target_set = (
                major_sec_seen
                if ("city_major" in p_tag or "city_walled" in p_tag)
                else (minor_sec_seen if ("city_minor" in p_tag or "city_unwalled" in p_tag) else None)
            )
            if target_set is None:
                continue
            for sl in r_slots[1:]:
                ch = sl.get("building", {}).get("chain") if sl.get("has_building") else None
                if ch:
                    target_set.add(ch)
        major_only_chains = (major_sec_seen - minor_sec_seen) if (major_sec_seen and minor_sec_seen) else set()
        minor_only_chains = (minor_sec_seen - major_sec_seen) if (major_sec_seen and minor_sec_seen) else set()
        power_ranks = _compute_power_ranks(factions, db_units, governor_cqis=governor_cqis)
        if derived_cache is not None:
            new_entry = {
                "_sig": cache_sig,
                # Hold strong references so CPython cannot recycle id() addresses while cached.
                "_refs": (regions, db_buildings_raw, db_units),
                "region_by_key": region_by_key,
                "governor_cqis": governor_cqis,
                "garrisons": garrisons,
                "by_chain": base_by_chain,
                "non_secondary_chains": non_secondary_chains,
                "major_only_chains": major_only_chains,
                "minor_only_chains": minor_only_chains,
                "power_ranks": power_ranks,
            }
            with _DERIVED_CACHE_LOCK:
                derived_cache["_entry"] = new_entry
    if isinstance(buildable_meta, dict) and buildable_meta:
        db_buildings = {**db_buildings_raw, **{str(k): v for k, v in buildable_meta.items() if isinstance(v, dict)}}
        by_chain: dict[str, list[tuple[str, dict[str, Any]]]] = {ch: list(items) for ch, items in base_by_chain.items()}
        touched_chains: set[str] = set()
        for raw_k, binfo in buildable_meta.items():
            if not isinstance(binfo, dict):
                continue
            bkey = str(raw_k)
            ch = binfo.get("chain", "")
            existing = [pair for pair in by_chain.get(ch, []) if pair[0] != bkey]
            existing.append((bkey, binfo))
            by_chain[ch] = existing
            touched_chains.add(ch)
        for ch in touched_chains:
            by_chain[ch].sort(key=lambda kv: (int(kv[1].get("level", 0)), int(kv[1].get("create_cost", 0)), kv[0]))
    else:
        db_buildings = db_buildings_raw
        by_chain = base_by_chain
    treasury = int(own.get("treasury") or 0)
    is_winter = _is_winter_season(state.get("season"))
    climate_phase = int(state.get("climate_phase_index") or 0)
    campaign_name = state.get("campaign_name")
    cold_y_threshold = winter_cold_y_threshold(
        {"season": state.get("season"), "is_winter": is_winter, "climate_phase_index": climate_phase, "campaign_name": campaign_name},
        terrain_map=terrain_map,
    )
    # Only marks matching recruit_options as instant. The pool itself stays out of the briefing: units that
    # are missing from an army's recruit_options cannot be ordered.
    levy_keys = _extract_levy_keys(own.get("levy_pool"))
    own_religion = own.get("state_religion")
    own_armies = _extract_mobile_armies(
        own,
        region_by_key,
        db_units=db_units,
        is_winter=is_winter,
        climate_phase=climate_phase,
        cold_y_threshold=cold_y_threshold,
        campaign_name=campaign_name,
        governor_cqis=governor_cqis,
        terrain_map=terrain_map,
    )
    if _movement_reading_is_wrong(own):
        for army in own_armies:
            if army["stance"] in ("DEFAULT", "MARCH") and not army.get("is_besieging"):
                army.update(movement_remaining_pct=100, can_move=True, movement_estimated=True)
    own_region_keys = set(own.get("regions") or [])
    _attach_recruit_options(
        own_armies,
        recruit_pools_by_cqi=recruit_pools_by_cqi,
        own_region_keys=own_region_keys,
        db_units=db_units,
        treasury=treasury,
        levy_keys=levy_keys,
    )

    faction_secondary_chains: list[str] = []
    faction_building_keys: set[str] = set()
    for rkey in sorted(own_region_keys):
        reg = region_by_key.get(rkey)
        if not reg:
            continue
        for slot in reg.get("slots") or []:
            if slot.get("has_building"):
                bk = slot.get("building", {}).get("key")
                if bk:
                    faction_building_keys.add(str(bk))
                if slot.get("type") == "secondary":
                    chain = slot.get("building", {}).get("chain")
                    if chain and chain not in faction_secondary_chains:
                        faction_secondary_chains.append(chain)

    # Detect opposite directional subculture splits sharing a 3-token prefix (e.g. att_bld_roman_west_ vs att_bld_roman_east_).
    excluded_bkey_prefixes: set[str] = set()
    _opposite_pairs = (("_west_", "_east_"), ("_east_", "_west_"), ("_north_", "_south_"), ("_south_", "_north_"))
    for own_tok, opp_tok in _opposite_pairs:
        own_stems = {
            bk.split(own_tok, 1)[0]
            for bk in faction_building_keys
            if own_tok in bk
        }
        for stem in own_stems:
            opp_prefix = f"{stem}{opp_tok}"
            if not any(bk.startswith(opp_prefix) for bk in faction_building_keys):
                excluded_bkey_prefixes.add(opp_prefix)

    own_regions: list[dict[str, Any]] = []
    adjacent_other_keys: set[str] = set()
    reference_points: list[tuple[float, float]] = []
    region_refs: list[tuple[float, float, str]] = []
    army_refs: list[tuple[float, float, str]] = []

    for rkey in sorted(own_region_keys):
        reg = region_by_key.get(rkey)
        if not reg:
            continue
        if reg.get("x") is not None and reg.get("y") is not None:
            rx, ry = float(reg["x"]), float(reg["y"])
            reference_points.append((rx, ry))
            region_refs.append((rx, ry, str(reg.get("name") or rkey)))
        adj_summary = []
        for adj_key in reg.get("adjacent") or []:
            adj_reg = region_by_key.get(adj_key)
            if adj_reg:
                if adj_reg.get("owner") and adj_reg["owner"] != faction_key:
                    adjacent_other_keys.add(adj_key)
                adj_summary.append(
                    {
                        "key": adj_key,
                        "name": adj_reg.get("name"),
                        "owner": adj_reg.get("owner"),
                    }
                )
        slots_summary, build_options = _build_region_slots_and_options(
            reg,
            treasury=treasury,
            db_buildings=db_buildings,
            by_chain=by_chain,
            faction_secondary_chains=faction_secondary_chains,
            non_secondary_chains=non_secondary_chains,
            locked_slots=locked_slots,
            busy_slots=busy_slots,
            unbuilt_locked_slots=unbuilt_locked_slots,
            major_only_chains=major_only_chains,
            minor_only_chains=minor_only_chains,
            excluded_bkey_prefixes=excluded_bkey_prefixes or None,
            buildable_by_slot=buildable_by_slot,
            buildable_cost_by_slot=buildable_cost_by_slot,
            has_food_shortage=bool(own.get("has_food_shortage")),
            losing_money=bool(own.get("losing_money")),
        )
        own_reg_entry: dict[str, Any] = {
            "key": rkey,
            "name": reg.get("name"),
            "x": reg.get("x"),
            "y": reg.get("y"),
            "public_order": reg.get("public_order"),
            "sanitation": reg.get("sanitation"),
            "squalor": reg.get("squalor"),
            # The game's own count is the field army standing inside, if there is one. Show what stays when it leaves.
            "garrison_unit_count": garrisons[rkey].get("units_with_roster_data", garrisons[rkey]["unit_count"]),
            "slots": slots_summary,
            "build_options": build_options,
        }
        if isinstance(reg.get("wealth"), (int, float)) and not isinstance(reg.get("wealth"), bool):
            own_reg_entry["wealth"] = int(round(reg["wealth"]))
        if isinstance(reg.get("town_wealth_growth"), (int, float)) and not isinstance(reg.get("town_wealth_growth"), bool):
            own_reg_entry["town_wealth_growth"] = int(round(reg["town_wealth_growth"]))
        if reg.get("under_siege"):
            own_reg_entry["under_siege"] = True
            own_reg_entry["siege_attrition_risk"] = True
            gar_info = garrisons.get(rkey) or {}
            if isinstance(gar_info.get("avg_strength_pct"), (int, float)):
                own_reg_entry["garrison_avg_strength_pct"] = gar_info["avg_strength_pct"]
            if isinstance(gar_info.get("estimated_known_men"), (int, float)):
                own_reg_entry["garrison_men"] = gar_info["estimated_known_men"]
        repair_options = []
        if not reg.get("under_siege"):
            for slot in slots_summary:
                health = slot.get("health_pct")
                if health is None or (busy_slots and f"{rkey}:{slot['slot_index']}" in busy_slots):
                    continue
                building = slot["building_key"]
                repair = {"slot_index": slot["slot_index"], "building_key": building, "health_pct": health}
                base_cost = (db_buildings.get(building) or {}).get("create_cost")
                if isinstance(base_cost, (int, float)) and base_cost >= 0:
                    # Live debits matched the damaged share of base cost, before local discounts.
                    est_cost = math.ceil(base_cost * (100 - max(health, 0)) / 100)
                    if est_cost > treasury:
                        continue
                    repair["estimated_cost"] = est_cost
                repair_options.append(repair)
        if repair_options:
            own_reg_entry["repair_options"] = repair_options
        if any(s.get("type") == "port" for s in (reg.get("slots") or [])):
            own_reg_entry["has_port"] = True
        if adj_summary:
            own_reg_entry["adjacent"] = adj_summary
        own_siege = _format_region_siege((siege_by_region or {}).get(rkey))
        if own_siege:
            own_reg_entry["siege"] = own_siege
        own_regions.append(own_reg_entry)

    for army in own_armies:
        if army.get("is_besieging"):
            breg_key = army.get("besieging_region_key")
            probe = (siege_by_cqi or {}).get(army["cqi"]) or ((siege_by_region or {}).get(breg_key) if breg_key else None)
            siege_info = _format_army_siege(probe, region_by_key.get(breg_key) if breg_key else None)
            if siege_info:
                army["siege"] = siege_info
        if army.get("x") is not None and army.get("y") is not None:
            ax, ay = float(army["x"]), float(army["y"])
            reference_points.append((ax, ay))
            army_refs.append((ax, ay, str(army.get("region_name") or army.get("name") or army["cqi"])))

    own_spot_points: list[tuple[float, float]] = list(reference_points)
    for ch in own.get("characters") or []:
        if (
            isinstance(ch, dict)
            and ch.get("x") is not None
            and ch.get("y") is not None
            and (ch.get("force_cqi") is not None or ch.get("is_agent") or ch.get("agent_type"))
        ):
            own_spot_points.append((float(ch["x"]), float(ch["y"])))

    def nearest_own_ref(x: Any, y: Any) -> tuple[float | None, str | None]:
        anchor_refs = region_refs or army_refs
        if x is None or y is None or not reference_points or not anchor_refs:
            return None, None
        tx, ty = float(x), float(y)
        dist_r = round(min(_distance(tx, ty, rx, ry) for rx, ry in reference_points), 1)
        ax, ay, rlabel = min(anchor_refs, key=lambda ref: _distance(tx, ty, ref[0], ref[1]))
        anchor_d = _distance(tx, ty, ax, ay)
        if anchor_d < 1.0:
            return dist_r, f"at {rlabel}"
        return dist_r, f"{_compass_bearing(ax, ay, tx, ty)} of {rlabel}"

    attitudes = own.get("attitudes") or {}
    war_set = set(own.get("at_war_with") or [])
    ally_set = set(own.get("allied_with") or [])
    trade_set = set(own.get("trading_with") or [])
    verified_trade_partners = set(own.get("verified_trade_partners") or []) - trade_set - war_set
    nap_set = set(own.get("non_aggression_pacts_with") or [])
    def_ally_set = set(own.get("defensive_allies_with") or [])
    mil_ally_set = set(own.get("military_allies_with") or [])
    vassal_set = set(own.get("vassals") or [])
    overlord_set = set(own.get("vassal_of") or [])
    offer_proposers = {
        str(o.get("proposer"))
        for o in (incoming_offers or [])
        if isinstance(o, dict) and o.get("proposer")
    }

    other_factions: list[dict[str, Any]] = []
    diplomatic_ring_candidates: list[tuple[float, str, dict[str, Any]]] = []
    for other_key, other in sorted(faction_by_key.items()):
        if other_key == faction_key:
            continue

        other_armies_raw = [
            army
            for army in _extract_mobile_armies(
                other,
                region_by_key,
                db_units=db_units,
                governor_cqis=governor_cqis,
                terrain_map=terrain_map,
            )
            if _is_enemy_army_spotted(
                army,
                own_spot_points=own_spot_points,
                own_region_keys=own_region_keys,
                own_adj_region_keys=adjacent_other_keys,
                respect_fog_of_war=respect_fog_of_war,
            )
        ]
        eff_nearby_radius = max(nearby_radius, war_nearby_radius) if other_key in war_set else nearby_radius
        nearby_armies: list[dict[str, Any]] = []
        min_other_dist: float | None = None
        min_other_compass: str | None = None
        closest_war_target: tuple[float, str, Any] | None = None
        for army in other_armies_raw:
            dist, bearing = nearest_own_ref(army.get("x"), army.get("y"))
            if dist is not None:
                if min_other_dist is None or dist < min_other_dist:
                    min_other_dist = dist
                    min_other_compass = bearing
                if closest_war_target is None or dist < closest_war_target[0]:
                    closest_war_target = (dist, "army", army)
            if dist is not None and dist <= eff_nearby_radius:
                nearby_armies.append(_build_nearby_army_entry(army, dist=dist))

        is_rebel_fac = "rebel" in str(other_key).lower()
        nearby_regions: list[dict[str, Any]] = []
        for rkey in other.get("regions") or []:
            reg = region_by_key.get(rkey)
            if not reg:
                continue
            dist, bearing = nearest_own_ref(reg.get("x"), reg.get("y"))
            if dist is not None:
                if min_other_dist is None or dist < min_other_dist:
                    min_other_dist = dist
                    min_other_compass = bearing
                if closest_war_target is None or dist <= closest_war_target[0]:
                    closest_war_target = (dist, "region", (rkey, reg))
            if rkey in adjacent_other_keys or (dist is not None and dist <= eff_nearby_radius):
                nr_entry = _build_nearby_region_entry(
                    rkey,
                    reg,
                    garrisons[rkey],
                    dist=dist,
                    is_adjacent=rkey in adjacent_other_keys,
                    siege_row=(siege_by_region or {}).get(rkey),
                )
                if is_rebel_fac and int(nr_entry.get("garrison_unit_count") or 0) == 0:
                    nr_entry["is_ruin"] = True
                nearby_regions.append(nr_entry)

        if other_key in war_set and not nearby_armies and not nearby_regions and closest_war_target is not None:
            t_dist, t_kind, t_obj = closest_war_target
            if t_kind == "region":
                rk_t, reg_t = t_obj
                nearby_regions.append(
                    _build_nearby_region_entry(
                        rk_t,
                        reg_t,
                        garrisons[rk_t],
                        dist=t_dist,
                        is_adjacent=rk_t in adjacent_other_keys,
                        siege_row=(siege_by_region or {}).get(rk_t),
                    )
                )
            else:
                nearby_armies.append(_build_nearby_army_entry(t_obj, dist=t_dist))

        is_tactical = (
            other_key in war_set
            or other_key in ally_set
            or other_key in trade_set
            or other_key in nap_set
            or other_key in def_ally_set
            or other_key in mil_ally_set
            or other_key in vassal_set
            or other_key in overlord_set
            or other_key in offer_proposers
            or bool(nearby_armies)
            or bool(nearby_regions)
        )
        in_diplomacy_ring = (
            not is_tactical
            and max_diplomacy_factions > 0
            and diplomacy_radius > nearby_radius
            and min_other_dist is not None
            and min_other_dist <= diplomacy_radius
        )
        can_trade = other_key in verified_trade_partners
        if not is_tactical and not in_diplomacy_ring and not can_trade:
            continue

        relation = _relation_to(own, other_key)
        if is_rebel_fac and relation == "neutral":
            relation = "at_war"
        other_entry: dict[str, Any] = {
            "key": other_key,
            "name": other.get("name"),
            "relation": relation,
            "total_regions": len(other.get("regions") or []),
        }
        if other_key in power_ranks:
            other_entry["power_rank"] = power_ranks[other_key]
        if min_other_dist is not None:
            other_entry["distance"] = min_other_dist
        if min_other_compass:
            other_entry["compass"] = min_other_compass
        if attitudes.get(other_key) is not None:
            att_val = attitudes.get(other_key)
            other_entry["attitude"] = att_val
            tier_val = attitude_tier(att_val)
            if tier_val is not None:
                other_entry["attitude_tier"] = tier_val
        if can_trade:
            other_entry["can_trade"] = True
        other_rel = other.get("state_religion")
        if other_rel and own_religion and other_rel != own_religion:
            other_entry["religion"] = other_rel
        treaties_us = _treaties_with(own, other_key)
        if treaties_us:
            other_entry["treaties_with_us"] = treaties_us
        is_nearby_or_active = (
            other_key in war_set
            or other_key in ally_set
            or other_key in def_ally_set
            or other_key in mil_ally_set
            or other_key in offer_proposers
            or bool(nearby_armies)
            or bool(nearby_regions)
        )
        for fld, val in (
            ("at_war_with", list(other.get("at_war_with") or []) if is_nearby_or_active else []),
            ("allied_with", list(other.get("allied_with") or []) if is_nearby_or_active else []),
            ("vassals", list(other.get("vassals") or [])),
            ("vassal_of", list(other.get("vassal_of") or [])),
            ("nearby_regions", nearby_regions if is_tactical else []),
            ("nearby_armies", nearby_armies if is_tactical else []),
        ):
            if val:
                other_entry[fld] = val
        if is_tactical or can_trade:
            other_factions.append(other_entry)
        else:
            diplomatic_ring_candidates.append((float(min_other_dist), other_key, other_entry))

    # state_reader does not export the `rebels` faction in `factions`, so ruined or rebel-held
    # regions owned by `rebels` would otherwise be invisible as targets.
    unlisted_rebel_regs = [
        (rkey, reg)
        for rkey, reg in sorted(region_by_key.items())
        if (owner_k := str(reg.get("owner") or "")) and "rebel" in owner_k.lower() and owner_k not in faction_by_key
    ]
    if unlisted_rebel_regs:
        rebel_nearby: list[dict[str, Any]] = []
        rebel_min_dist: float | None = None
        for rkey, reg in unlisted_rebel_regs:
            dist, _ = nearest_own_ref(reg.get("x"), reg.get("y"))
            if rkey in adjacent_other_keys or (dist is not None and dist <= nearby_radius):
                if dist is not None and (rebel_min_dist is None or dist < rebel_min_dist):
                    rebel_min_dist = dist
                entry = _build_nearby_region_entry(
                    rkey,
                    reg,
                    garrisons[rkey],
                    dist=dist,
                    is_adjacent=rkey in adjacent_other_keys,
                    siege_row=(siege_by_region or {}).get(rkey),
                )
                if int(entry.get("garrison_unit_count") or 0) == 0:
                    entry["is_ruin"] = True
                rebel_nearby.append(entry)
        if rebel_nearby:
            rebel_key = str(unlisted_rebel_regs[0][1].get("owner") or "rebels")
            rebel_entry: dict[str, Any] = {
                "key": rebel_key,
                "name": "Rebels / Ruins",
                "relation": "at_war",
                "total_regions": len(unlisted_rebel_regs),
                "nearby_regions": rebel_nearby,
            }
            if rebel_min_dist is not None:
                rebel_entry["distance"] = rebel_min_dist
            other_factions.append(rebel_entry)

    if diplomatic_ring_candidates:
        diplomatic_ring_candidates.sort(key=lambda item: (item[0], item[1]))
        other_factions.extend(entry for _, _, entry in diplomatic_ring_candidates[:max_diplomacy_factions])

    # Annotate rebellion/threat alerts on own regions (#29/#30).
    rebel_in_regions: set[str] = set()
    hostile_in_regions: set[str] = set()
    hostile_army_pts: list[tuple[float, float]] = []
    hostile_front_pts: list[tuple[float, float]] = []
    other_by_key = {str(f["key"]): f for f in other_factions if f.get("key")}
    hostile_land_armies: list[dict[str, Any]] = []
    hostile_embarked_armies: list[dict[str, Any]] = []
    seen_hostile_cqis: set[int] = set()
    own_fleets = [army for army in own_armies if army.get("is_navy")]
    naval_garrison_power = _naval_garrison_power(factions, regions, db_units) if own_fleets else {}
    hostile_army_groups: list[list[dict[str, Any]]] = []
    for fac in other_factions:
        fk = str(fac.get("key") or "")
        is_rebel_fac = "rebel" in fk.lower()
        if not (fac.get("relation") == "at_war" or fk in war_set or is_rebel_fac):
            continue
        nearby_armies = fac.get("nearby_armies") or []
        hostile_army_groups.append(nearby_armies)
        for na in nearby_armies:
            if (
                isinstance(na, dict)
                and not na.get("is_navy")
                and na.get("x") is not None
                and na.get("y") is not None
            ):
                ncqi = na.get("cqi")
                if ncqi is None or ncqi not in seen_hostile_cqis:
                    if ncqi is not None:
                        seen_hostile_cqis.add(ncqi)
                    (hostile_embarked_armies if na.get("is_at_sea") else hostile_land_armies).append(na)
    friendly_partners = ally_set | def_ally_set | mil_ally_set | vassal_set | overlord_set
    for fac in other_factions:
        fk = str(fac.get("key") or "")
        is_rebel_fac = "rebel" in fk.lower()
        is_hostile = fac.get("relation") == "at_war" or fk in war_set or is_rebel_fac
        if not is_hostile and (
            fk in friendly_partners or not (fac.get("nearby_regions") or fac.get("nearby_armies"))
        ):
            continue
        relief_pool = hostile_land_armies
        if not is_hostile:
            coalition = _defending_ally_keys(fk, faction_by_key, own_key=faction_key) | {fk}
            relief_pool = [
                army for key in sorted(coalition)
                for army in (other_by_key.get(key, {}).get("nearby_armies") or [])
            ]
        _add_defending_reinforcements(
            fac,
            other_by_key=other_by_key,
            faction_by_key=faction_by_key,
            own_key=faction_key,
        )
        _annotate_assault_odds(
            fac,
            own_armies,
            other_by_key=other_by_key,
            hostile_land_armies=relief_pool,
            # Run embarkation routing for active wars. Pre-war odds assume forces can reach the target.
            terrain_map=terrain_map if is_hostile else None,
            if_war_declared=not is_hostile,
            campaign_name=campaign_name,
        )
        if own_fleets:
            _annotate_naval_assault_odds(fac.get("nearby_regions") or [], own_fleets, naval_garrison_power)
            if not is_hostile:
                for reg in fac.get("nearby_regions") or []:
                    if "naval_assault_odds" in reg:
                        reg["naval_assault_odds"]["if_war_declared"] = True
        if not is_hostile:
            continue
        _annotate_sally_odds(
            fac.get("nearby_regions") or [], fac.get("nearby_armies") or [],
            [own_armies], garrisons, for_besieger=True,
        )
        for reg in fac.get("nearby_regions") or []:
            if reg.get("x") is not None and reg.get("y") is not None:
                rx, ry = float(reg["x"]), float(reg["y"])
                hostile_front_pts.append((rx, ry))
        for na in fac.get("nearby_armies") or []:
            na_reg = na.get("region_key")
            if is_rebel_fac and na_reg in own_region_keys:
                rebel_in_regions.add(str(na_reg))
            if na_reg in own_region_keys:
                hostile_in_regions.add(str(na_reg))
                na["raiding_home_soil"] = True
            if na.get("x") is not None and na.get("y") is not None:
                nx, ny = float(na["x"]), float(na["y"])
                hostile_army_pts.append((nx, ny))
                hostile_front_pts.append((nx, ny))
    _annotate_sally_odds(own_regions, own_armies, hostile_army_groups, garrisons)

    own_armies_in_region = {
        str(a.get("region_key")) for a in own_armies if a.get("region_key") in own_region_keys
    }
    for own_reg_entry in own_regions:
        rk = str(own_reg_entry.get("key") or "")
        po = own_reg_entry.get("public_order")
        if isinstance(po, (int, float)) and not isinstance(po, bool):
            if po <= -75:
                own_reg_entry["rebellion_risk"] = "imminent"
            elif po <= -50:
                own_reg_entry["rebellion_risk"] = "high"
        if rk in rebel_in_regions:
            own_reg_entry["rebel_army_present"] = True
        rx, ry = own_reg_entry.get("x"), own_reg_entry.get("y")
        nearby_enemy_close = (
            rx is not None
            and ry is not None
            and any(_distance(rx, ry, hx, hy) <= SETTLEMENT_THREAT_RADIUS for hx, hy in hostile_army_pts)
        )
        if own_reg_entry.get("under_siege") or rk in hostile_in_regions or (nearby_enemy_close and rk not in own_armies_in_region):
            own_reg_entry["threatened"] = True

    _annotate_city_exposure(
        own_regions, own_armies, hostile_land_armies, garrisons, region_by_key, hostile_embarked_armies,
    )
    protected_keys = (
        ally_set | nap_set | def_ally_set | mil_ally_set | vassal_set | overlord_set
        | set(own.get("military_access_with") or [])
    )
    _annotate_neutral_threats(
        own_regions, own_armies, other_factions, garrisons, region_by_key,
        war_keys=war_set, protected_keys=protected_keys, attitudes=attitudes,
        llm_keys=set(config.LLM_CONTROLLED_FACTIONS) - {faction_key},
        player_key=player_key,
    )

    # Native CAI-style 1-turn danger zone check for each of our own land armies:
    # compares actual combat power (health + quality + nearby/containing own settlement garrison & walls).
    if hostile_land_armies:
        own_land_for_threat = [
            a for a in own_armies
            if not (a.get("is_navy") or a.get("is_at_sea")) and a.get("x") is not None and a.get("y") is not None
        ]
        own_reg_defense: list[tuple[str, float, float, float, bool]] = []
        for oreg in own_regions:
            ork = str(oreg.get("key") or "")
            ox, oy = oreg.get("x"), oreg.get("y")
            if ox is None or oy is None:
                continue
            raw_reg = region_by_key.get(ork) or {}
            gar_info = garrisons.get(ork) or {}
            is_w = _region_has_walls(raw_reg)
            gar_pow = _estimate_combat_power({"land_garrison": gar_info, "garrison_unit_count": oreg.get("garrison_unit_count")}, is_region=True)
            own_reg_defense.append((ork, float(ox), float(oy), gar_pow, is_w))
        for army in own_land_for_threat:
            ax, ay = float(army["x"]), float(army["y"])
            threat_u = 0
            threat_st = 0
            threat_power = 0.0
            min_td: float | None = None
            for ha in hostile_land_armies:
                d_h = _distance(ax, ay, float(ha["x"]), float(ha["y"]))
                if d_h <= config.THREAT_1TURN_RADIUS:
                    hu = int(ha.get("unit_count") or 0)
                    if hu > 0:
                        threat_u += hu
                        threat_st += 1
                        threat_power += _estimate_combat_power(ha, is_region=False)
                        if min_td is None or d_h < min_td:
                            min_td = d_h
            if threat_u >= 8 and min_td is not None:
                in_walled_settlement = False
                friendly_local_power = 0.0
                for ork, rx_o, ry_o, gar_pow, is_w in own_reg_defense:
                    is_here = bool(army.get("in_settlement")) and str(army.get("region_key") or "") == ork
                    if is_here or _distance(ax, ay, rx_o, ry_o) <= config.REINFORCEMENT_CANDIDATE_RADIUS:
                        friendly_local_power += gar_pow * (1.15 if (is_here and is_w) else 1.0)
                        if is_here and is_w:
                            in_walled_settlement = True
                for oa in own_land_for_threat:
                    if _distance(ax, ay, float(oa["x"]), float(oa["y"])) <= config.REINFORCEMENT_CANDIDATE_RADIUS:
                        p_oa = _estimate_combat_power(oa, is_region=False)
                        if oa is army and in_walled_settlement:
                            p_oa *= 1.15
                        friendly_local_power += p_oa
                if threat_power > max(100.0, friendly_local_power) * 1.25:
                    army["enemy_1turn_threat"] = {
                        "units": threat_u,
                        "stacks": threat_st,
                        "nearest_dist": round(min_td, 1),
                    }

    relevant_factions = {faction_key} | {f["key"] for f in other_factions}
    relevant_region_keys = own_region_keys | {
        str(r.get("key"))
        for f in other_factions
        for r in (f.get("nearby_regions") or [])
        if isinstance(r, dict) and r.get("key")
    }
    char_to_faction: dict[int, str] = {
        int(ch["cqi"]): str(fk)
        for fk, fac in faction_by_key.items()
        if fk
        for ch in (fac.get("characters") or [])
        if isinstance(ch, dict) and isinstance(ch.get("cqi"), int) and not isinstance(ch.get("cqi"), bool)
    }
    cleaned_events: list[dict[str, Any]] = []
    seen_event_sigs: set[tuple[Any, ...]] = set()
    for evt in state.get("recent_events") or []:
        if not isinstance(evt, dict):
            continue
        ev_name = evt.get("event")
        if not ev_name or ev_name in _NOISE_EVENTS:
            continue
        raw_cqi = evt.get("char_cqi")
        cqi_int = int(raw_cqi) if isinstance(raw_cqi, int) and not isinstance(raw_cqi, bool) else None
        ev_fac = evt.get("faction") or (char_to_faction.get(cqi_int) if cqi_int is not None else None)
        other_fac = evt.get("other_faction")
        battle_obj = evt.get("battle") if isinstance(evt.get("battle"), dict) else None
        ev_reg = evt.get("region") or (battle_obj.get("contested_region") if battle_obj else None)

        if ev_fac or other_fac:
            if ev_fac not in relevant_factions and other_fac not in relevant_factions:
                continue
        elif ev_reg:
            if ev_reg not in relevant_region_keys:
                continue
        elif cqi_int is not None:
            # Character-scoped event from an unknown/distant faction outside our theater
            continue

        item: dict[str, Any] = {}
        for k, v in evt.items():
            if k in ("battle", "char_type"):
                continue
            if k == "str" and (v == "" or v is None or v == ev_fac):
                continue
            item[k] = v
        if ev_fac and "faction" not in item:
            item["faction"] = ev_fac
        if ev_reg and "region" not in item:
            item["region"] = ev_reg
        if battle_obj and char_to_faction.get(battle_obj.get("defender_cqi")) == faction_key:
            item.update(char_cqi=battle_obj["defender_cqi"], faction=faction_key, defence=battle_obj.get("defender_battle_result"))

        # Collapse duplicate battle/event records (e.g. attacker + defender firing two identical CharacterCompletedBattle entries)
        dedup_sig = (
            item.get("turn"),
            ev_name,
            item.get("region"),
            item.get("faction") if ev_name != "CharacterCompletedBattle" else None,
            item.get("other_faction"),
            item.get("str"),
            item["char_cqi"] if "defence" in item else None,
        )
        if dedup_sig in seen_event_sigs:
            continue
        seen_event_sigs.add(dedup_sig)
        cleaned_events.append(item)
    recent_events = cleaned_events[-10:]

    total_army_upkeep = sum(
        int(round(mf.get("upkeep") or 0))
        for mf in (own.get("forces") or [])
        if isinstance(mf, dict) and isinstance(mf.get("upkeep"), (int, float)) and mf["upkeep"] > 0
    )
    our_entry: dict[str, Any] = {
        "key": faction_key,
        "name": own.get("name"),
        "region_count": len(own_regions),
        "treasury": treasury,
        "regions": own_regions,
        "armies": own_armies,
        "verified_trade_partners": sorted(
            f["key"] for f in other_factions if f.get("can_trade")
        ),
    }
    if own.get("trade_eligibility_status"):
        our_entry["trade_eligibility_status"] = own["trade_eligibility_status"]
    for id_key in ("culture", "subculture", "state_religion", "home_region"):
        if own.get(id_key):
            our_entry[id_key] = own[id_key]
    if own.get("is_horde"):
        our_entry["is_horde"] = True
    elif len(own_regions) == 0:
        our_entry["homeless_survival_crisis"] = True
    leader_profile = extract_leader_profile(own)
    resolved_leader_cqi = (leader_profile or {}).get("cqi") or own.get("leader_cqi")
    if resolved_leader_cqi is not None:
        for arm in own_armies:
            if arm.get("cqi") == resolved_leader_cqi:
                arm["is_faction_leader"] = True
    if include_leader_profile and leader_profile:
        our_entry["leader"] = leader_profile
    if isinstance(faction_finance, dict):
        inc_val = faction_finance.get("income")
        exp_val = faction_finance.get("expenses")
        net_val = faction_finance.get("net_income")
        if isinstance(inc_val, (int, float)) and not isinstance(inc_val, bool):
            our_entry["income"] = int(round(inc_val))
        if isinstance(exp_val, (int, float)) and not isinstance(exp_val, bool):
            our_entry["expenses"] = int(round(exp_val))
        if isinstance(net_val, (int, float)) and not isinstance(net_val, bool):
            our_entry["net_income"] = int(round(net_val))
        elif "income" in our_entry and "expenses" in our_entry:
            our_entry["net_income"] = our_entry["income"] - our_entry["expenses"]
    if total_army_upkeep > 0:
        our_entry["total_army_upkeep"] = total_army_upkeep
    if isinstance(own.get("trade_value"), (int, float)) and own["trade_value"] > 0:
        our_entry["trade_value"] = int(round(own["trade_value"]))
    if own.get("trade_route_limit_reached"):
        our_entry["trade_route_limit_reached"] = True
    if faction_key in power_ranks:
        our_entry["power_rank"] = power_ranks[faction_key]
        our_entry["total_factions"] = len(power_ranks)
    if own.get("losing_money"):
        our_entry["losing_money"] = True
    if war_set:
        rally_ops = _find_rally_opportunities(own_armies, hostile_front_pts)
        if rally_ops:
            our_entry["rally_opportunities"] = rally_ops
    net_inc = our_entry.get("net_income")
    in_active_conflict = (
        bool(war_set)
        or any(f.get("relation") == "at_war" for f in other_factions)
        or any(bool(a.get("is_besieging") or a.get("is_blockading")) for a in own_armies)
        or any(
            bool(r.get("under_siege") or r.get("rebel_army_present") or r.get("threatened"))
            for r in own_regions
        )
    )
    upkeep_pressure = (not in_active_conflict) and (total_army_upkeep > 0 or bool(own_armies)) and bool(
        own.get("losing_money")
        or (treasury <= 0)
        or (isinstance(net_inc, (int, float)) and not isinstance(net_inc, bool) and net_inc < 300)
    )
    if upkeep_pressure:
        our_entry["upkeep_pressure"] = True
    if own.get("has_food_shortage"):
        our_entry["has_food_shortage"] = True
    if own.get("imperium_level") is not None:
        our_entry["imperium_level"] = own.get("imperium_level")
    if own.get("tax_level") is not None:
        our_entry["tax_level"] = own.get("tax_level")
    for dip_key in (
        "at_war_with",
        "allied_with",
        "trading_with",
        "non_aggression_pacts_with",
        "defensive_allies_with",
        "military_allies_with",
        "military_access_with",
        "vassals",
        "vassal_of",
    ):
        dip_val = list(own.get(dip_key) or [])
        if dip_val:
            our_entry[dip_key] = dip_val
    if isinstance(force_management, dict):
        our_entry["force_management"] = force_management

    # Detect full-slot zero-recruit / surplus-gold deadlocks (e.g. settled faction sitting on >= 6,000 gold
    # with 0 recruit_options across armies, 0 empty/military build_options, and 0 working military buildings).
    total_mobile_units = sum(int(a.get("unit_count") or 0) for a in own_armies)
    if (
        not own.get("is_horde")
        and len(own_regions) >= 1
        and treasury >= 6000
        and not own.get("losing_money")
        and total_mobile_units < max(20, min(60, 14 * len(own_regions)))
        and not any(a.get("recruit_options") for a in own_armies)
    ):
        has_any_new_or_mil_opt = any(
            opt.get("kind") == "new_building"
            or classify_building_category(
                str(opt.get("building_key") or ""),
                str((db_buildings.get(str(opt.get("building_key") or "")) or {}).get("chain") or ""),
                slot_index=opt.get("slot_index") if isinstance(opt.get("slot_index"), int) else None,
            ) == "military"
            for r in own_regions
            for opt in (r.get("build_options") or [])
            if isinstance(opt, dict)
        )
        has_damaged_mil_opt = any(
            classify_building_category(
                str(ropt.get("building_key") or ""),
                str((db_buildings.get(str(ropt.get("building_key") or "")) or {}).get("chain") or ""),
                slot_index=ropt.get("slot_index") if isinstance(ropt.get("slot_index"), int) else None,
            ) == "military"
            for r in own_regions
            for ropt in (r.get("repair_options") or [])
            if isinstance(ropt, dict)
        )
        own_culture_prefixes: set[str] = set()
        _univ_prefs = ("att_bld_all_", "att_bld_religion_", "mk_bld_all_", "mk_bld_religion_", "rom_bld_all_")
        for r in own_regions:
            raw_r = region_by_key.get(r.get("key") or "") or {}
            raw_sl = raw_r.get("slots") or []
            if raw_sl and raw_sl[0].get("has_building"):
                pk = str((raw_sl[0].get("building") or {}).get("key") or "")
                pp = pk.split("_")
                if len(pp) >= 3:
                    cp = "_".join(pp[:3]) + "_"
                    if not cp.startswith(_univ_prefs):
                        own_culture_prefixes.add(cp)
        has_working_own_mil_bld = False
        empire_cat_counts: Counter[str] = Counter()
        slot_candidates: list[tuple[tuple[int, int, int, int, str, int], dict[str, Any]]] = []
        for r in own_regions:
            rk = str(r.get("key") or "")
            raw_r = region_by_key.get(rk) or {}
            raw_slots = raw_r.get("slots") or []
            reg_cat_counts: Counter[str] = Counter()
            parsed_sec: list[tuple[int, str, str, str, int, bool]] = []
            for s_idx, sl in enumerate(raw_slots):
                if not isinstance(sl, dict) or sl.get("type") != "secondary" or not sl.get("has_building") or s_idx < 1:
                    continue
                bld_obj = sl.get("building") or {}
                bk = str(bld_obj.get("key") or "")
                bch = str(bld_obj.get("chain") or (db_buildings.get(bk) or {}).get("chain") or "")
                if not bk:
                    continue
                cat = classify_building_category(bk, bch, slot_type="secondary", slot_index=s_idx)
                hp = float(sl.get("health_pct", 100))
                is_foreign = bool(
                    own_culture_prefixes
                    and not bk.startswith(_univ_prefs)
                    and not any(bk.startswith(cp) for cp in own_culture_prefixes)
                )
                if cat == "military" and hp >= 100.0 and not is_foreign:
                    has_working_own_mil_bld = True
                reg_cat_counts[cat] += 1
                empire_cat_counts[cat] += 1
                lvl = int((db_buildings.get(bk) or {}).get("level") or (int(bk.rsplit("_", 1)[1]) if len(bk.rsplit("_", 1)) == 2 and bk.rsplit("_", 1)[1].isdigit() else 1))
                parsed_sec.append((s_idx, bk, bch, cat, lvl, is_foreign))

            if r.get("under_siege") or r.get("rebel_army_present"):
                continue
            r_po = float(r.get("public_order") or 0) if isinstance(r.get("public_order"), (int, float)) else 0.0
            r_san = float(r.get("sanitation") or 0) if isinstance(r.get("sanitation"), (int, float)) else 0.0
            r_sq = float(r.get("squalor") or 0) if isinstance(r.get("squalor"), (int, float)) else 0.0
            for s_idx, bk, _bch, cat, lvl, is_foreign in parsed_sec:
                if busy_slots and f"{rk}:{s_idx}" in busy_slots:
                    continue
                if cat == "military" and not is_foreign:
                    continue
                if cat == "sanitation" and r_san <= r_sq + 2 and reg_cat_counts["sanitation"] <= 1:
                    continue
                if cat == "public_order" and r_po < 5.0 and reg_cat_counts["public_order"] <= 1 and not is_foreign:
                    continue
                if cat == "food" and own.get("has_food_shortage") and reg_cat_counts["food"] <= 1:
                    continue
                is_dup_in_reg = reg_cat_counts[cat] >= 2
                cat_pref = 0 if is_foreign else (1 if is_dup_in_reg else (2 if cat in ("other", "food", "economy") else 3))
                sort_key = (
                    0 if not r.get("threatened") else 1,
                    cat_pref,
                    lvl,
                    -reg_cat_counts[cat],
                    rk,
                    s_idx,
                )
                slot_candidates.append(
                    (
                        sort_key,
                        {
                            "reason": "all building slots are full with 0 military recruitment buildings available",
                            "region_key": rk,
                            "slot_index": s_idx,
                            "current_building_key": bk,
                            "action": f"dismantle_building on {rk} slot {s_idx} ({bk}) to free a secondary slot for a military barracks",
                        },
                    )
                )
        if not has_any_new_or_mil_opt and not has_damaged_mil_opt and not has_working_own_mil_bld and slot_candidates:
            slot_candidates.sort(key=lambda item: item[0])
            our_entry["redevelop_for_military_hint"] = slot_candidates[0][1]

    out_brief: dict[str, Any] = {
        "turn": state.get("turn"),
        "season": state.get("season"),
        "campaign_name": state.get("campaign_name"),
        "player_faction_key": player_key,
        "our_faction": our_entry,
        "notable_factions": other_factions,
        "incoming_offers": list(incoming_offers or []),
        "recent_events": recent_events,
    }
    diff_raw = state.get("difficulty_level")
    if isinstance(diff_raw, int) and not isinstance(diff_raw, bool):
        diff_labels = {1: "easy", 0: "normal", -1: "hard", -2: "very_hard", -3: "legendary"}
        out_brief["difficulty"] = diff_labels.get(diff_raw, f"level_{diff_raw}")
    winter_zone_active = is_winter and (
        any(
            _is_cold_winter_location(
                r.get("y"),
                climate_phase,
                campaign_name=campaign_name,
                threshold=cold_y_threshold,
            )
            for r in own_regions
        )
        or any(bool(a.get("winter_attrition_risk")) for a in own_armies)
        or (not own_regions and not own_armies)
    )
    if winter_zone_active:
        out_brief["is_winter"] = True
    if climate_phase > 0:
        out_brief["climate_phase_index"] = climate_phase
    needs_terrain_map = (
        bool(war_set)
        or any(
            not a.get("in_settlement") or a.get("is_at_sea") or a.get("is_besieging")
            for a in own_armies
        )
        or any(
            r.get("under_siege") or r.get("threatened") or r.get("rebel_army_present")
            for r in own_regions
        )
    )
    if include_map and terrain_map is not None and needs_terrain_map:
        ascii_map = render_briefing_maps(terrain_map, out_brief, faction_key)
        if ascii_map:
            out_brief["ascii_map"] = ascii_map
    return out_brief
