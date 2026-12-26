"""Mega-empire scaling modes: Hybrid (native interior + crisis LLM) and Council (parallel Governors + Emperor)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import math
import time
from typing import Any

from . import config
from .briefing import classify_building_category, rank_and_diversify_build_options
from .memory import memory_for_prompt
from .planner import (
    DIRECTED_MOVEMENT_RULES,
    EARLY_DIPLOMACY_RULES,
    _COMPACT_JSON,
    _compact_notable_factions_for_prompt,
    _compact_our_faction_for_prompt,
    _invoke_agent_text,
    _order_schema_text,
    _memory_json,
    _shorten,
    _strip_json_fences,
    format_leader_profile_block,
    has_attrition_or_replenish_cues,
    has_damaged_buildings,
    has_homeless_survival_crisis,
    has_instant_levies,
    has_large_treasury_warning,
    has_redevelop_military_hint,
    has_unstable_or_threatened_regions,
    has_upkeep_pressure,
    has_war_initiative_cues,
)
from .terrain_map import TerrainMap, render_briefing_maps


def resolve_imperial_mode(
    faction_key: str,
    briefing: dict[str, Any],
    *,
    override_mode: str | None = None,
) -> str:
    """Return 'full', 'hybrid', or 'council' based on config toggles, thresholds, and overrides."""
    explicit = str(override_mode).strip().lower() if override_mode else ""
    if explicit in ("full", "hybrid", "council"):
        return explicit

    if not bool(getattr(config, "IMPERIAL_SCALING_ENABLED", True)):
        return "full"

    hybrid_on = bool(getattr(config, "IMPERIAL_HYBRID_ENABLED", True))
    council_on = bool(getattr(config, "IMPERIAL_COUNCIL_ENABLED", True))
    regions = (briefing.get("our_faction") or {}).get("regions") or []
    n_regions = len(regions)
    min_threshold = int(getattr(config, "IMPERIAL_REGION_THRESHOLD", 12))

    if n_regions < min_threshold and explicit != "auto":
        return "full"

    raw_mode = (
        explicit
        or str(config.IMPERIAL_MODE_BY_FACTION.get(faction_key, config.IMPERIAL_MODE) or "auto").strip().lower()
    )
    if raw_mode == "auto":
        # Auto never escalates to council (Emperor + parallel governors burn many tokens per turn);
        # council only runs when picked explicitly.
        if n_regions >= min_threshold and hybrid_on:
            return "hybrid"
        return "full"

    if raw_mode == "council":
        if council_on:
            return "council"
        return "hybrid" if hybrid_on else "full"
    if raw_mode == "hybrid":
        return "hybrid" if hybrid_on else "full"
    return "full"


def resolve_emperor_ai(faction_key: str, default_ai: config.AISettings) -> config.AISettings:
    """Resolve optional Emperor AI override from config (exact faction key or '*' wildcard)."""
    overrides = getattr(config, "IMPERIAL_COUNCIL_EMPEROR_AI", None) or {}
    return overrides.get(faction_key) or overrides.get("*") or default_ai


def _is_critical_or_border_region(reg: dict[str, Any], own_key: str) -> bool:
    if any(reg.get(flag) for flag in ("under_siege", "threatened", "rebel_army_present", "rebellion_risk", "repair_options")):
        return True
    po = reg.get("public_order")
    if isinstance(po, (int, float)) and not isinstance(po, bool) and po <= -20:
        return True
    san = reg.get("sanitation")
    sq = reg.get("squalor")
    if isinstance(san, (int, float)) and isinstance(sq, (int, float)) and san < sq:
        return True
    for adj in reg.get("adjacent") or []:
        if isinstance(adj, dict) and adj.get("owner") and adj.get("owner") != own_key:
            return True
    return False


_UNFRIENDLY_TIERS = {"unfriendly", "hostile", "bitter_enemy"}


def _is_quiet_region(
    reg: dict[str, Any], own_key: str, war_factions: set[str], neighbour_tiers: dict[str, str | None],
) -> bool:
    """True when nothing in or around the city needs attention this turn.

    A border with a friendly or neutral faction is quiet. A neighbour whose attitude is unknown is not.
    """
    if reg.get("exposure_1t") or reg.get("neutral_threat_1t"):
        return False
    if _hybrid_region_priority(reg, own_key, war_factions)[0] <= 1:
        return False
    for adj in reg.get("adjacent") or []:
        owner = str(adj.get("owner") or "") if isinstance(adj, dict) else ""
        if not owner or owner == own_key:
            continue
        tier = neighbour_tiers.get(owner)
        if tier is None or tier in _UNFRIENDLY_TIERS or "rebel" in owner:
            return False
    return True


def _hybrid_region_priority(reg: dict[str, Any], own_key: str, war_factions: set[str]) -> tuple[int, int]:
    """Classify kept-region urgency: 0=acute crisis, 1=war border, 2=calm neutral border, 3=calm interior."""
    po = reg.get("public_order")
    san = reg.get("sanitation")
    sq = reg.get("squalor")
    is_crisis = (
        any(reg.get(flag) for flag in ("under_siege", "threatened", "rebel_army_present", "rebellion_risk", "repair_options"))
        or (isinstance(po, (int, float)) and not isinstance(po, bool) and po <= -20)
        or (isinstance(san, (int, float)) and isinstance(sq, (int, float)) and san < sq)
    )
    if is_crisis:
        return (0, -int(reg.get("wealth") or 0))
    adj_owners = {
        str(adj.get("owner"))
        for adj in (reg.get("adjacent") or [])
        if isinstance(adj, dict) and adj.get("owner") and adj.get("owner") != own_key
    }
    if adj_owners & war_factions:
        return (1, -int(reg.get("wealth") or 0))
    if adj_owners:
        return (2, -int(reg.get("wealth") or 0))
    return (3, -int(reg.get("wealth") or 0))


def _prioritize_build_options(
    reg: dict[str, Any],
    options: list[dict[str, Any]],
    limit: int = 4,
    *,
    has_food_shortage: bool = False,
    losing_money: bool = False,
) -> list[dict[str, Any]]:
    """Trim region build_options using the shared need-aware & chain-diverse ranker (no cheap-filler bias)."""
    recommended = [
        option for option in options if isinstance(option, dict) and "recommended_reason" in option
    ][:limit]
    ranked = rank_and_diversify_build_options(
        reg,
        [option for option in options if option not in recommended],
        max_options=limit - len(recommended),
        has_food_shortage=has_food_shortage,
        losing_money=losing_money,
    )
    return recommended + ranked


def _hybrid_budget_for_size(region_count: int) -> tuple[int, int, int, int]:
    """Scale (build_limit, top_upgrades_limit, map_patches, max_detailed_regions) by empire size."""
    max_det = max(8, int(getattr(config, "IMPERIAL_HYBRID_MAX_DETAILED_REGIONS", 26)))
    if region_count <= 20:
        return (5, 5, 2, max_det)
    if region_count <= 38:
        return (4, 7, 3, max_det)
    return (3, 9, 4, max_det)


def build_hybrid_briefing(
    briefing: dict[str, Any],
    *,
    terrain_map: TerrainMap | None = None,
) -> dict[str, Any]:
    """Return a trimmed briefing for Imperial Hybrid mode: full detail only for cities that are not quiet.

    Quiet cities keep their key, name and coordinates, and compete for the few upgrades that are listed.
    """
    out = dict(briefing)
    our = dict(briefing.get("our_faction") or {})
    own_key = str(our.get("key") or "")
    raw_regions = [r for r in (our.get("regions") or []) if isinstance(r, dict)]
    war_factions = {str(k) for k in (our.get("at_war_with") or []) if k}
    build_limit, top_upgrades_limit, map_patches, max_detailed_regions = _hybrid_budget_for_size(len(raw_regions))

    neighbour_tiers = {
        str(fac.get("key")): fac.get("attitude_tier")
        for fac in (briefing.get("notable_factions") or []) if isinstance(fac, dict)
    }

    urgent_kept: list[dict[str, Any]] = []
    neutral_border_candidates: list[tuple[int, dict[str, Any]]] = []
    calm_regions: list[dict[str, Any]] = []

    for reg in raw_regions:
        if _is_quiet_region(reg, own_key, war_factions, neighbour_tiers):
            calm_regions.append(reg)
            continue
        prio, neg_wealth = _hybrid_region_priority(reg, own_key, war_factions)
        if prio <= 1 or reg.get("exposure_1t") or reg.get("neutral_threat_1t"):
            urgent_kept.append(reg)
        else:
            neutral_border_candidates.append((neg_wealth, reg))

    neutral_border_candidates.sort(key=lambda item: (item[0], str(item[1].get("key") or "")))
    neutral_budget = max(0, max_detailed_regions - len(urgent_kept))
    kept_raw = list(urgent_kept) + [reg for _, reg in neutral_border_candidates[:neutral_budget]]
    folded_regions = calm_regions + [reg for _, reg in neutral_border_candidates[neutral_budget:]]

    kept_regions: list[dict[str, Any]] = []
    for reg in kept_raw:
        creg = dict(reg)
        if isinstance(creg.get("adjacent"), list):
            ext_adj = [a for a in creg["adjacent"] if isinstance(a, dict) and a.get("owner") != own_key]
            if ext_adj:
                creg["adjacent"] = ext_adj
            else:
                creg.pop("adjacent", None)
        if isinstance(creg.get("build_options"), list) and creg["build_options"]:
            creg["build_options"] = _prioritize_build_options(
                creg,
                creg["build_options"],
                limit=build_limit,
                has_food_shortage=bool(our.get("has_food_shortage")),
                losing_money=bool(our.get("losing_money")),
            )
        kept_regions.append(creg)

    calm_count = len(folded_regions)
    calm_upg_cat_order = {
        "primary": 0,
        "resource_port": 1,
        "economy": 2,
        "civic_po_econ": 2,
        "food": 3,
        "sanitation": 4,
        "public_order": 4,
        "military": 5,
        "other": 6,
    }
    top_calm_upgrades: list[tuple[int, int, int, int, int, dict[str, Any]]] = []
    for reg in folded_regions:
        wealth = int(reg.get("wealth") or 0)
        ranked_calm = _prioritize_build_options(
            reg,
            list(reg.get("build_options") or []),
            limit=2,
            has_food_shortage=bool(our.get("has_food_shortage")),
            losing_money=bool(our.get("losing_money")),
        )
        for reg_rank_idx, opt in enumerate(ranked_calm):
            if not isinstance(opt, dict):
                continue
            is_upg = 1 if opt.get("kind") == "upgrade" else 0
            cat = classify_building_category(
                str(opt.get("building_key") or ""),
                slot_index=opt.get("slot_index") if isinstance(opt.get("slot_index"), int) else None,
            )
            cat_ord = calm_upg_cat_order.get(cat, 6)
            cost = int(opt.get("cost") or 0)
            top_calm_upgrades.append((
                0 if "recommended_reason" in opt else 1,
                reg_rank_idx,  # 1 best option per calm province before taking a 2nd from the same province
                -is_upg,
                cat_ord,
                -max(wealth, cost),
                {
                    "region_key": reg.get("key"),
                    "region_name": reg.get("name"),
                    "slot_index": opt.get("slot_index"),
                    "building_key": opt.get("building_key"),
                    "cost": opt.get("cost"),
                    "kind": opt.get("kind"),
                    **({"recommended_reason": opt["recommended_reason"]} if "recommended_reason" in opt else {}),
                },
            ))

    top_calm_upgrades.sort(key=lambda it: (*it[:5], str(it[5].get("region_key"))))
    our["regions"] = kept_regions
    our["imperial_mode"] = "hybrid"
    if calm_count > 0:
        our["interior_summary"] = {
            "calm_interior_regions": calm_count,
            "detailed_regions_shown": len(kept_regions),
            **{
                label: [{k: reg[k] for k in ("key", "name", "x", "y") if reg.get(k) is not None} for reg in regions]
                for label, regions in (
                    ("quiet_cities", calm_regions),
                    ("other_border_cities", folded_regions[len(calm_regions):]),  # over the detail cap
                )
                if regions
            },
            "native_ai_handles_routine_builds": True,
            "top_interior_upgrades": [row[-1] for row in top_calm_upgrades[:top_upgrades_limit]],
        }
    out["our_faction"] = our

    needs_map = (
        bool(out.get("ascii_map"))
        or bool(our.get("at_war_with"))
        or any(
            not a.get("in_settlement") or a.get("is_at_sea") or a.get("is_besieging")
            for a in (our.get("armies") or [])
            if isinstance(a, dict)
        )
        or any(
            r.get("under_siege") or r.get("threatened") or r.get("rebel_army_present")
            for r in kept_regions
        )
    )
    if terrain_map is not None and needs_map:
        # Render focused frontline tactical patches while omitting calm interior markers.
        new_map = render_briefing_maps(terrain_map, out, own_key, max_patches=map_patches)
        if new_map:
            out["ascii_map"] = new_map
    return out


def _dist2(ax: float, ay: float, bx: float, by: float) -> float:
    return (ax - bx) ** 2 + (ay - by) ** 2


def compute_theater_count(
    briefing: dict[str, Any],
    *,
    max_theaters: int | None = None,
) -> int:
    """Dynamically choose Governor count from region count, active wars, and field armies."""
    our = briefing.get("our_faction") or {}
    regions = [r for r in (our.get("regions") or []) if isinstance(r, dict)]
    armies = [a for a in (our.get("armies") or []) if isinstance(a, dict)]
    n_regions = len(regions)
    if n_regions <= 0:
        return 0
    per_gov = max(4, int(getattr(config, "IMPERIAL_REGIONS_PER_GOVERNOR", 14)))
    min_t = max(1, int(getattr(config, "IMPERIAL_MIN_THEATERS", 2)))
    cap = max(min_t, int(max_theaters or getattr(config, "IMPERIAL_MAX_THEATERS", 6)))

    k = math.ceil(n_regions / per_gov)
    n_wars = len([w for w in (our.get("at_war_with") or []) if w])
    if n_regions >= 24 and (n_wars >= 4 or len(armies) >= 10):
        k += 1
    k = max(min_t, min(cap, k))
    return min(n_regions, k)


def cluster_empire_theaters(
    briefing: dict[str, Any],
    *,
    max_theaters: int | None = None,
) -> list[dict[str, Any]]:
    """Deterministically cluster owned regions, armies, and local threats into K geographic theaters."""
    our = briefing.get("our_faction") or {}
    own_key = str(our.get("key") or "")
    regions = [r for r in (our.get("regions") or []) if isinstance(r, dict)]
    armies = [a for a in (our.get("armies") or []) if isinstance(a, dict)]
    if not regions:
        return []

    k = compute_theater_count(briefing, max_theaters=max_theaters)

    pts = [
        (float(r.get("x") or 0.0), float(r.get("y") or 0.0), r)
        for r in regions
    ]
    # Deterministic farthest-point initialization starting from north-westernmost region.
    pts_sorted = sorted(pts, key=lambda p: (p[0], -p[1], str(p[2].get("key") or "")))
    centroids: list[tuple[float, float]] = [(pts_sorted[0][0], pts_sorted[0][1])]
    while len(centroids) < k:
        farthest = max(
            pts_sorted,
            key=lambda p: min(_dist2(p[0], p[1], cx, cy) for cx, cy in centroids),
        )
        centroids.append((farthest[0], farthest[1]))

    assign: list[int] = [0] * len(pts)
    for _ in range(8):
        changed = False
        for i, (rx, ry, _) in enumerate(pts):
            best = min(range(len(centroids)), key=lambda c: _dist2(rx, ry, centroids[c][0], centroids[c][1]))
            if assign[i] != best:
                assign[i] = best
                changed = True
        for c in range(len(centroids)):
            members = [pts[i] for i in range(len(pts)) if assign[i] == c]
            if members:
                centroids[c] = (
                    sum(m[0] for m in members) / len(members),
                    sum(m[1] for m in members) / len(members),
                )
        if not changed:
            break

    buckets: list[list[dict[str, Any]]] = [[] for _ in range(len(centroids))]
    reg_to_theater: dict[str, int] = {}
    for i, (_, _, reg) in enumerate(pts):
        tid = assign[i]
        buckets[tid].append(reg)
        if reg.get("key"):
            reg_to_theater[str(reg["key"])] = tid

    non_empty = [idx for idx, b in enumerate(buckets) if b]
    theaters: list[dict[str, Any]] = []
    old_to_new: dict[int, int] = {}
    for new_idx, old_idx in enumerate(non_empty):
        old_to_new[old_idx] = new_idx
        t_regs = buckets[old_idx]
        cx = sum(float(r.get("x") or 0.0) for r in t_regs) / len(t_regs)
        cy = sum(float(r.get("y") or 0.0) for r in t_regs) / len(t_regs)
        hub = max(
            t_regs,
            key=lambda r: (int(r.get("wealth") or 0), int(r.get("garrison_unit_count") or 0), str(r.get("name") or "")),
        )
        hub_name = str(hub.get("name") or hub.get("key") or f"T{new_idx + 1}")
        theaters.append({
            "id": new_idx + 1,
            "name": f"Theater_{hub_name}",
            "centroid": (round(cx, 1), round(cy, 1)),
            "regions": t_regs,
            "region_keys": {str(r.get("key")) for r in t_regs if r.get("key")},
            "armies": [],
            "army_cqis": set(),
            "notable_factions": [],
        })

    for rk, old_idx in list(reg_to_theater.items()):
        reg_to_theater[rk] = old_to_new[old_idx]

    for arm in armies:
        rk = str(arm.get("region_key") or "")
        if rk in reg_to_theater:
            tid = reg_to_theater[rk]
        else:
            ax = float(arm.get("x") or 0.0)
            ay = float(arm.get("y") or 0.0)
            tid = min(
                range(len(theaters)),
                key=lambda i: _dist2(ax, ay, theaters[i]["centroid"][0], theaters[i]["centroid"][1]),
            )
        theaters[tid]["armies"].append(arm)
        if arm.get("cqi") is not None:
            theaters[tid]["army_cqis"].add(arm["cqi"])

    def _scope_entity_odds(entity: dict[str, Any], allowed_cqis: set[Any]) -> dict[str, Any]:
        naval_odds = entity.get("naval_assault_odds")
        if isinstance(naval_odds, dict) and naval_odds.get("best_cqi") not in allowed_cqis:
            entity = dict(entity)
            entity.pop("naval_assault_odds", None)
        odds = entity.get("assault_odds")
        if not isinstance(odds, dict):
            return entity
        best_cqi = odds.get("best_cqi")
        if best_cqi is not None and best_cqi not in allowed_cqis:
            out = dict(entity)
            out.pop("assault_odds", None)
            return out
        if isinstance(odds.get("rally_cqis"), list):
            local_rally = [c for c in odds["rally_cqis"] if c in allowed_cqis]
            if len(local_rally) != len(odds["rally_cqis"]):
                out = dict(entity)
                new_odds = dict(odds)
                if len(local_rally) >= 2:
                    new_odds["rally_cqis"] = local_rally
                else:
                    new_odds.pop("rally_cqis", None)
                    new_odds.pop("rally_ratio", None)
                out["assault_odds"] = new_odds
                return out
        return entity

    # Assign each nearby region/army entity individually to theaters within 75 tiles so distant hubs stay lean.
    for nf in briefing.get("notable_factions") or []:
        if not isinstance(nf, dict):
            continue
        nf_regs = [
            nr for nr in (nf.get("nearby_regions") or [])
            if isinstance(nr, dict) and nr.get("x") is not None and nr.get("y") is not None
        ]
        nf_arms = [
            na for na in (nf.get("nearby_armies") or [])
            if isinstance(na, dict) and na.get("x") is not None and na.get("y") is not None
        ]
        if not nf_regs and not nf_arms:
            continue
        matched = False
        for th in theaters:
            t_pts = [
                (float(r.get("x") or 0.0), float(r.get("y") or 0.0))
                for r in th["regions"]
                if r.get("x") is not None and r.get("y") is not None
            ] + [
                (float(a.get("x") or 0.0), float(a.get("y") or 0.0))
                for a in th["armies"]
                if a.get("x") is not None and a.get("y") is not None
            ]
            allowed_cqis = th["army_cqis"]
            local_regs = [
                _scope_entity_odds(nr, allowed_cqis) for nr in nf_regs
                if any(_dist2(float(nr["x"]), float(nr["y"]), tx, ty) <= 75.0 * 75.0 for tx, ty in t_pts)
            ]
            local_arms = [
                _scope_entity_odds(na, allowed_cqis) for na in nf_arms
                if any(_dist2(float(na["x"]), float(na["y"]), tx, ty) <= 75.0 * 75.0 for tx, ty in t_pts)
            ]
            if local_regs or local_arms:
                nf_copy = dict(nf)
                if nf.get("nearby_regions") is not None:
                    nf_copy["nearby_regions"] = local_regs
                if nf.get("nearby_armies") is not None:
                    nf_copy["nearby_armies"] = local_arms
                th["notable_factions"].append(nf_copy)
                matched = True
        if not matched:
            first_pt = nf_regs[0] if nf_regs else nf_arms[0]
            nx, ny = float(first_pt["x"]), float(first_pt["y"])
            best_t = min(
                theaters,
                key=lambda th: _dist2(nx, ny, th["centroid"][0], th["centroid"][1]),
            )
            nf_copy = dict(nf)
            if nf.get("nearby_regions") is not None:
                nf_copy["nearby_regions"] = [_scope_entity_odds(nr, best_t["army_cqis"]) for nr in nf_regs]
            if nf.get("nearby_armies") is not None:
                nf_copy["nearby_armies"] = [_scope_entity_odds(na, best_t["army_cqis"]) for na in nf_arms]
            best_t["notable_factions"].append(nf_copy)

    # Split treasury cleanly across Governors (75% operational, 25% Emperor reserve).
    treasury = max(0, int(our.get("treasury") or 0))
    gov_pool = int(treasury * 0.75) if treasury >= 2000 else treasury
    weights = [
        max(1, len(th["regions"]) + 2 * sum(1 for r in th["regions"] if _is_critical_or_border_region(r, own_key)) + 2 * len(th["armies"]))
        for th in theaters
    ]
    total_w = max(1, sum(weights))
    allocated = 0
    for idx, th in enumerate(theaters):
        if idx == len(theaters) - 1:
            th["budget"] = max(0, gov_pool - allocated)
        else:
            b = int(gov_pool * weights[idx] / total_w)
            th["budget"] = b
            allocated += b

    return theaters


def build_governor_briefing(
    briefing: dict[str, Any],
    theater: dict[str, Any],
    *,
    terrain_map: TerrainMap | None = None,
) -> dict[str, Any]:
    """Build a self-contained local briefing for one Theater Governor."""
    our = briefing.get("our_faction") or {}
    own_key = str(our.get("key") or "")
    n_t_regs = len(theater["regions"])
    build_limit = 5 if n_t_regs <= 10 else (4 if n_t_regs <= 18 else 3)
    map_patches = 3 if (n_t_regs >= 19 and len(theater["armies"]) >= 2) else 2
    t_regs = []
    for reg in theater["regions"]:
        creg = dict(reg)
        if isinstance(creg.get("adjacent"), list):
            ext = [a for a in creg["adjacent"] if isinstance(a, dict) and a.get("owner") != own_key]
            if ext:
                creg["adjacent"] = ext
            else:
                creg.pop("adjacent", None)
        if isinstance(creg.get("build_options"), list) and creg["build_options"]:
            creg["build_options"] = _prioritize_build_options(
                creg,
                creg["build_options"],
                limit=build_limit,
                has_food_shortage=bool(our.get("has_food_shortage")),
                losing_money=bool(our.get("losing_money")),
            )
        if isinstance(creg.get("repair_options"), list) and creg["repair_options"]:
            gov_budget = int(theater.get("budget") or 0)
            aff_rep = [
                opt for opt in creg["repair_options"]
                if not isinstance(opt, dict) or int(opt.get("estimated_cost") or 0) <= gov_budget
            ]
            if aff_rep:
                creg["repair_options"] = aff_rep
            else:
                creg.pop("repair_options", None)
        t_regs.append(creg)

    theater_cqis = set(theater.get("army_cqis") or ())
    if not theater_cqis:
        theater_cqis = {a.get("cqi") for a in (theater.get("armies") or []) if isinstance(a, dict) and a.get("cqi") is not None}
    gov_our: dict[str, Any] = {
        "key": own_key,
        "name": our.get("name"),
        "theater": theater["name"],
        "treasury": int(theater.get("budget") or 0),
        "total_empire_treasury": int(our.get("treasury") or 0),
        "regions": t_regs,
        "armies": theater["armies"],
        "at_war_with": list(our.get("at_war_with") or []),
    }
    for dip_k in ("allied_with", "defensive_allies_with", "military_allies_with", "vassals", "vassal_of"):
        if our.get(dip_k):
            gov_our[dip_k] = list(our[dip_k])
    for fin_k in ("income", "expenses", "net_income", "losing_money", "upkeep_pressure", "force_management", "leader"):
        if our.get(fin_k) is not None and our.get(fin_k) is not False:
            gov_our[fin_k] = our[fin_k]
    if isinstance(our.get("rally_opportunities"), list):
        local_rally = []
        for op in our["rally_opportunities"]:
            if not isinstance(op, dict):
                continue
            if op.get("cqi_a") is not None and op.get("cqi_b") is not None:
                op_cqis = [op["cqi_a"], op["cqi_b"]]
            elif isinstance(op.get("cqis"), list) and len(op["cqis"]) >= 2:
                op_cqis = op["cqis"]
            else:
                continue
            if all(c in theater_cqis for c in op_cqis):
                local_rally.append(op)
        if local_rally:
            gov_our["rally_opportunities"] = local_rally
    if our.get("has_food_shortage"):
        gov_our["has_food_shortage"] = True
    redev_hint = our.get("redevelop_for_military_hint")
    if isinstance(redev_hint, dict) and redev_hint.get("region_key") in theater["region_keys"]:
        gov_our["redevelop_for_military_hint"] = redev_hint

    gov_brief: dict[str, Any] = {
        "turn": briefing.get("turn"),
        "season": briefing.get("season"),
        "campaign_name": briefing.get("campaign_name"),
        "our_faction": gov_our,
        "notable_factions": theater["notable_factions"],
        "recent_events": [
            e for e in (briefing.get("recent_events") or [])
            if not isinstance(e, dict) or not e.get("region") or e.get("region") in theater["region_keys"]
        ][-5:],
    }
    if briefing.get("is_winter"):
        gov_brief["is_winter"] = True
    if briefing.get("climate_phase_index") is not None:
        gov_brief["climate_phase_index"] = briefing.get("climate_phase_index")
    if briefing.get("native_construction"):
        gov_brief["native_construction"] = True
    if briefing.get("directed_movement"):
        gov_brief["directed_movement"] = True
        gov_brief["ongoing_marches"] = [
            goal for goal in briefing.get("ongoing_marches") or [] if goal.get("cqi") in theater_cqis
        ]
    needs_map = (
        bool(gov_our.get("at_war_with"))
        or any(
            isinstance(f, dict) and (f.get("relation") == "at_war" or bool(f.get("at_war")) or "rebel" in str(f.get("key") or "").lower())
            for f in (theater.get("notable_factions") or [])
        )
        or any(
            not a.get("in_settlement") or a.get("is_at_sea") or a.get("is_besieging")
            for a in (gov_our.get("armies") or [])
            if isinstance(a, dict)
        )
        or any(
            r.get("under_siege") or r.get("threatened") or r.get("rebel_army_present")
            for r in (gov_our.get("regions") or [])
            if isinstance(r, dict)
        )
    )
    if terrain_map is not None and needs_map:
        ascii_map = render_briefing_maps(terrain_map, gov_brief, own_key, max_patches=map_patches)
        if ascii_map:
            gov_brief["ascii_map"] = ascii_map
    return gov_brief


def _scope_strategic_plan_for_governor(
    strategic_plan: Any,
    gov_briefing: dict[str, Any],
) -> Any:
    """Scope `army_directives` & `region_focus` to a Regional Governor's local CQIs and regions."""
    if not isinstance(strategic_plan, dict):
        return strategic_plan
    gov_our = gov_briefing.get("our_faction") or {}
    local_cqis = {a.get("cqi") for a in (gov_our.get("armies") or []) if isinstance(a, dict) and isinstance(a.get("cqi"), int)}
    local_regs = {str(r.get("key")) for r in (gov_our.get("regions") or []) if isinstance(r, dict) and r.get("key")}
    for nf in gov_briefing.get("notable_factions") or []:
        if isinstance(nf, dict):
            for nr in nf.get("nearby_regions") or []:
                if isinstance(nr, dict) and nr.get("key"):
                    local_regs.add(str(nr["key"]))
    scoped = {k: v for k, v in strategic_plan.items() if k != "diplomacy_moves"}
    if isinstance(scoped.get("army_directives"), list):
        kept_a: list[dict[str, Any]] = []
        for d in scoped["army_directives"]:
            if not isinstance(d, dict) or d.get("cqi") not in local_cqis:
                continue
            cleaned_d = dict(d)
            if isinstance(cleaned_d.get("link_with_cqis"), list):
                links = [c for c in cleaned_d["link_with_cqis"] if isinstance(c, int) and c in local_cqis and c != d.get("cqi")]
                if links:
                    cleaned_d["link_with_cqis"] = links
                else:
                    cleaned_d.pop("link_with_cqis", None)
            kept_a.append(cleaned_d)
        if kept_a:
            scoped["army_directives"] = kept_a
        else:
            scoped.pop("army_directives", None)
    if isinstance(scoped.get("region_focus"), list):
        kept_r = [
            r for r in scoped["region_focus"]
            if isinstance(r, dict) and str(r.get("region_key") or "") in local_regs
        ]
        if kept_r:
            scoped["region_focus"] = kept_r
        else:
            scoped.pop("region_focus", None)
    return scoped


def build_governor_prompt(
    personality_prompt: str,
    memory: dict[str, Any],
    gov_briefing: dict[str, Any],
    *,
    debug_reasons: bool = False,
) -> str:
    """Build a focused prompt for one parallel Regional Governor."""
    gov_our = gov_briefing.get("our_faction") or {}
    theater_name = gov_our.get("theater") or "Theater"
    budget = gov_our.get("treasury", 0)
    include_repair = has_damaged_buildings(gov_briefing)
    native_construction = bool(gov_briefing.get("native_construction"))
    spend_on = (
        "stabilize public order by garrisoning, consolidate/recruit armies to `16–20` units; Attila's own AI builds and repairs here"
        if native_construction
        else "stabilize public order/sanitation, build economy/military upgrades, repair damaged structures, "
        "consolidate/recruit armies to `16–20` units"
    )
    include_terrain = bool(str(gov_briefing.get("ascii_map") or "").strip())
    include_winter_map = include_terrain and ("!=attrition land" in str(gov_briefing.get("ascii_map") or ""))
    include_rebellion = has_unstable_or_threatened_regions(gov_briefing)
    include_attrition = has_attrition_or_replenish_cues(gov_briefing)
    include_instant_levy = has_instant_levies(gov_briefing)
    include_upkeep_pressure = has_upkeep_pressure(gov_briefing)
    include_war_initiative = has_war_initiative_cues(gov_briefing)
    include_large_treasury = has_large_treasury_warning(gov_briefing)
    include_homeless_crisis = has_homeless_survival_crisis(gov_briefing)
    include_redevelop_military = has_redevelop_military_hint(gov_briefing)

    rules = _order_schema_text(
        debug_reasons=debug_reasons,
        include_repair=include_repair,
        include_terrain=include_terrain,
        include_winter_map=include_winter_map,
        include_rebellion=include_rebellion,
        include_attrition=include_attrition,
        include_instant_levy=include_instant_levy,
        include_upkeep_pressure=include_upkeep_pressure,
        include_war_initiative=include_war_initiative,
        include_large_treasury=include_large_treasury,
        include_homeless_crisis=include_homeless_crisis,
        include_redevelop_military=include_redevelop_military,
        native_construction=native_construction,
    )
    if gov_briefing.get("directed_movement"):
        rules += "\n" + DIRECTED_MOVEMENT_RULES
    ascii_map = str(gov_briefing.get("ascii_map") or "").strip()
    b_json = {k: v for k, v in gov_briefing.items() if k not in ("ascii_map", "player_faction_key")}
    if config.COMPACT_NOTABLE_FACTIONS and isinstance(b_json.get("notable_factions"), list):
        b_json["notable_factions"] = _compact_notable_factions_for_prompt(b_json["notable_factions"])
    elif isinstance(b_json.get("notable_factions"), list):
        b_json["notable_factions"] = [
            ({k: v for k, v in fac.items() if k != "is_human_player"} if isinstance(fac, dict) else fac)
            for fac in b_json["notable_factions"]
        ]
    if config.COMPACT_OUR_FACTION and isinstance(b_json.get("our_faction"), dict):
        b_json["our_faction"] = _compact_our_faction_for_prompt(b_json["our_faction"])

    b_json, ascii_map = _shorten(b_json, ascii_map)

    ruler_block = format_leader_profile_block(gov_briefing)
    intruder_clause = "assess `home_raid` intruders inside your provinces, " if include_war_initiative else ""
    sections = [
        personality_prompt.strip(),
        *(["", ruler_block] if ruler_block else []),
        "",
        f"ROLE: You are the Regional Governor of **{theater_name}** (budget: {budget} gold). "
        f"Manage ONLY the regions and armies in your theater: spend budget purposefully ({spend_on}), "
        f"{intruder_clause}and coordinate nearby stacks within `<= 5–6` tiles before attacking stronger foes. "
        "Do NOT issue diplomacy orders (`declare_war`/`offer_peace`/`propose_deal`/`break_treaty`) — the Emperor handles diplomacy.",
        'Add `"theater_report": "1-2 short sentences on local threats, public order, and whether reinforcements/peace are needed"` to your JSON output.',
        "",
        "=== OUTPUT FORMAT & ENGINE RULES ===",
        rules,
        "",
        "=== IMPERIAL CONTEXT ===",
        json.dumps(
            {
                "current_goal": memory.get("current_goal"),
                "strategic_plan": _scope_strategic_plan_for_governor(memory.get("strategic_plan"), gov_briefing),
            },
            **_COMPACT_JSON,
        ),
        "",
        f"=== TURN {gov_briefing.get('turn')} THEATER BRIEFING ({theater_name}) ===",
        json.dumps(b_json, **_COMPACT_JSON),
    ]
    if ascii_map:
        sections.extend(["", "=== LOCAL THEATER MAP ===", ascii_map])
    return "\n".join(sections)


def build_emperor_prompt(
    personality_prompt: str,
    memory: dict[str, Any],
    briefing: dict[str, Any],
    governor_summaries: list[dict[str, Any]],
    *,
    chat_recipients: set[str] | None = None,
    emperor_budget: int | None = None,
) -> str:
    """Build the high-command Emperor prompt overseeing diplomacy, grand strategy, and cross-theater overrides."""
    our = briefing.get("our_faction") or {}
    total_treasury = int(our.get("treasury") or 0)
    if emperor_budget is None:
        gov_allocated = sum(int(g.get("budget") or 0) for g in governor_summaries if isinstance(g, dict))
        emperor_budget = max(0, total_treasury - gov_allocated) if gov_allocated > 0 else max(0, total_treasury)
    compact_regions = [
        {
            k: r.get(k)
            for k in (
                "key",
                "name",
                "x",
                "y",
                "public_order",
                "under_siege",
                "siege_attrition_risk",
                "garrison_avg_strength_pct",
                "garrison_men",
                "siege",
                "sally_odds",
                "rebel_army_present",
                "rebellion_risk",
                "threatened",
                "has_port",
            )
            if r.get(k) is not None and r.get(k) is not False
        }
        for r in (our.get("regions") or [])
        if isinstance(r, dict) and r.get("key")
    ]
    compact_armies = [
        {
            "cqi": a.get("cqi"),
            "name": a.get("name"),
            "region": a.get("region_name") or a.get("region_key"),
            "x": a.get("x"),
            "y": a.get("y"),
            "units": a.get("unit_count"),
            "hp": a.get("avg_strength_pct"),
            "stance": a.get("stance"),
            "can_move": a.get("can_move"),
            **({"is_navy": True} if a.get("is_navy") else {}),
            **({"in_settlement": True} if a.get("in_settlement") else {}),
        }
        for a in (our.get("armies") or [])
        if isinstance(a, dict)
    ]
    emperor_our = {
        k: v
        for k, v in our.items()
        if k not in ("regions", "armies")
    }
    emperor_our["treasury"] = emperor_budget
    emperor_our["total_empire_treasury"] = total_treasury
    emperor_our["total_regions"] = len(our.get("regions") or [])
    emperor_our["regions"] = compact_regions
    emperor_our["armies"] = compact_armies

    nfs = briefing.get("notable_factions") or []
    if config.COMPACT_NOTABLE_FACTIONS and isinstance(nfs, list):
        nfs = _compact_notable_factions_for_prompt(nfs)
    elif isinstance(nfs, list):
        nfs = [
            ({k: v for k, v in fac.items() if k != "is_human_player"} if isinstance(fac, dict) else fac)
            for fac in nfs
        ]

    payload: dict[str, Any] = {
        "turn": briefing.get("turn"),
        "season": briefing.get("season"),
        "is_winter": bool(briefing.get("is_winter")),
        "our_faction": emperor_our,
        "governor_reports": governor_summaries,
        "notable_factions": nfs,
        "incoming_offers": briefing.get("incoming_offers") or [],
        "recent_events": briefing.get("recent_events") or [],
    }
    if briefing.get("diplomatic_inbox"):
        payload["diplomatic_inbox"] = briefing["diplomatic_inbox"]
    merged_chat: list[Any] = []
    if isinstance(briefing.get("diplomatic_court_chat"), list):
        merged_chat.extend(briefing["diplomatic_court_chat"])
    if isinstance(briefing.get("diplomatic_player_chat"), list):
        merged_chat.extend(briefing["diplomatic_player_chat"])
    if merged_chat:
        payload["diplomatic_court_chat"] = merged_chat

    emp_war_init = has_war_initiative_cues(briefing)
    emp_rules = _order_schema_text(
        debug_reasons=False,
        include_rebellion=has_unstable_or_threatened_regions(briefing),
        include_attrition=has_attrition_or_replenish_cues(briefing),
        include_instant_levy=has_instant_levies(briefing),
        include_upkeep_pressure=has_upkeep_pressure(briefing),
        include_war_initiative=emp_war_init,
        include_large_treasury=has_large_treasury_warning(briefing),
        include_homeless_crisis=has_homeless_survival_crisis(briefing),
        include_redevelop_military=has_redevelop_military_hint(briefing),
        native_construction=bool(briefing.get("native_construction")),
    )
    if briefing.get("directed_movement"):
        emp_rules += "\n" + DIRECTED_MOVEMENT_RULES
        payload["ongoing_marches"] = briefing.get("ongoing_marches") or []
    if briefing.get("early_diplomacy"):
        emp_rules += "\n" + EARLY_DIPLOMACY_RULES
        payload["early_diplomacy"] = briefing["early_diplomacy"]
    ruler_block = format_leader_profile_block(briefing)
    emp_intruder_clause = "address `home_raid` intruders if dangerous, " if emp_war_init else ""
    sections = [
        personality_prompt.strip(),
        *(["", ruler_block] if ruler_block else []),
        "",
        f"ROLE: You are the **EMPEROR / HIGH COMMAND** (imperial reserve budget: {emperor_budget} gold; total empire treasury: {total_treasury} gold). Your Regional Governors have already planned " + ("local recruitment and battles; Attila's own AI handles construction" if briefing.get("native_construction") else "local builds, repairs, and local battles") + " (shown in `governor_reports`).",
        "Your job:",
        "1. Handle ALL grand **diplomacy** (`propose_deal`, `offer_peace`, `declare_war`, `break_treaty`) — secure trade agreements, buy peace on collapsing fronts, avoid multi-front suicide.",
        f"2. Issue **strategic military overrides** when a quiet theater army needs to march (`move_army`/`MARCH` along `dir` compass bearings) to reinforce a collapsing front, {emp_intruder_clause}coordinate stacks within `<= 5–6` tiles before attacking, or `raise_army` when treasury & net_income allow & `army_count < army_cap`. Any `cqi` you command replaces the Governor's order for that army. Do NOT duplicate orders Governors already placed.",
        "3. Update imperial `memory_update` (`current_goal`, `plan_notes`, `turn_note`, `lessons`).",
        "",
        "=== OUTPUT FORMAT ===",
        emp_rules,
        "",
        "=== YOUR MEMORY FROM PREVIOUS TURNS ===",
        _memory_json(memory, briefing),
        "",
        f"=== TURN {briefing.get('turn')} IMPERIAL COUNCIL BRIEFING ===",
        json.dumps(_shorten(payload, "")[0], **_COMPACT_JSON),
    ]
    if chat_recipients:
        recipients = ", ".join(sorted(chat_recipients))
        sections.extend([
            "",
            f"Optional JSON field diplomatic_messages: objects with recipient (one of: {recipients}) and text.",
        ])
    return "\n".join(sections)


def _is_hashable_scalar(value: Any) -> bool:
    return isinstance(value, (int, str, float, bool)) or value is None


def _safe_finite_gold(raw: Any) -> int:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(float(raw)):
        return max(0, int(raw))
    return 0


def _estimate_council_order_cost(order: dict[str, Any], briefing: dict[str, Any] | None) -> int:
    """Best-effort gold cost estimate for council budget enforcement."""
    otype = order.get("type")
    if otype == "propose_deal":
        return _safe_finite_gold(order.get("offer_gold"))
    if not isinstance(briefing, dict):
        return 0
    our = briefing.get("our_faction") or {}
    if otype in ("construct_building", "upgrade_building"):
        rk = order.get("region_key")
        bk = order.get("building_key")
        si = order.get("slot_index")
        for reg in our.get("regions") or []:
            if isinstance(reg, dict) and reg.get("key") == rk:
                for opt in reg.get("build_options") or []:
                    if isinstance(opt, dict) and opt.get("building_key") == bk and (si is None or opt.get("slot_index") == si):
                        c = opt.get("cost")
                        if isinstance(c, (int, float)) and not isinstance(c, bool):
                            return max(0, int(c))
        return 0
    if otype == "repair_building":
        rk = order.get("region_key")
        si = order.get("slot_index")
        for reg in our.get("regions") or []:
            if isinstance(reg, dict) and reg.get("key") == rk:
                for opt in reg.get("repair_options") or []:
                    if isinstance(opt, dict) and opt.get("slot_index") == si:
                        c = opt.get("estimated_cost")
                        if isinstance(c, (int, float)) and not isinstance(c, bool):
                            return max(0, int(c))
        return 0
    if otype == "recruit_unit":
        cqi = order.get("cqi")
        uk = order.get("unit_key")
        for arm in our.get("armies") or []:
            if isinstance(arm, dict) and arm.get("cqi") == cqi:
                for opt in arm.get("recruit_options") or []:
                    if isinstance(opt, dict) and opt.get("unit_key") == uk:
                        c = opt.get("cost")
                        if isinstance(c, (int, float)) and not isinstance(c, bool):
                            return max(0, int(c))
        return 0
    if otype == "raise_army":
        fm = our.get("force_management") or {}
        cands = fm.get("candidates") if isinstance(fm, dict) else None
        if isinstance(cands, list) and cands:
            c0 = cands[0].get("cost") if isinstance(cands[0], dict) else None
            if isinstance(c0, (int, float)) and not isinstance(c0, bool):
                return max(0, int(c0))
        return 0
    return 0


def _merge_council_orders(
    governor_results: list[dict[str, Any]],
    emperor_plan: dict[str, Any],
    *,
    treasury: int,
    briefing: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Combine Emperor diplomacy/overrides with non-conflicting Governor orders within empire treasury."""
    raw_emp_orders = emperor_plan.get("orders") if isinstance(emperor_plan, dict) else None
    emp_orders = [
        o for o in (raw_emp_orders if isinstance(raw_emp_orders, list) else [])
        if isinstance(o, dict) and o.get("type") != "memory_update"
    ]
    emp_cqis: set[Any] = set()
    for o in emp_orders:
        oc = o.get("cqi")
        if oc is not None and _is_hashable_scalar(oc):
            emp_cqis.add(oc)
        tc = o.get("target_cqi")
        if o.get("type") == "transfer_units" and tc is not None and _is_hashable_scalar(tc):
            emp_cqis.add(tc)
    diplomacy_types = {"declare_war", "offer_peace", "propose_deal", "break_treaty"}
    remaining_treasury = max(0, int(treasury))
    merged: list[dict[str, Any]] = []
    for o in emp_orders:
        cost = _estimate_council_order_cost(o, briefing)
        if cost > 0 and cost > remaining_treasury:
            continue
        remaining_treasury -= cost
        merged.append(o)

    seen_city_slots: set[tuple[Any, Any]] = {
        (o.get("region_key"), o.get("slot_index"))
        for o in merged
        if isinstance(o.get("type"), str)
        and o.get("type") in ("construct_building", "upgrade_building", "repair_building", "dismantle_building")
        and _is_hashable_scalar(o.get("region_key"))
        and _is_hashable_scalar(o.get("slot_index"))
    }
    for gr in governor_results:
        allowed_regs = gr.get("region_keys")
        allowed_cqis = gr.get("army_cqis")
        raw_gov_orders = gr.get("orders")
        for o in (raw_gov_orders if isinstance(raw_gov_orders, list) else []):
            if not isinstance(o, dict):
                continue
            otype = o.get("type")
            if not isinstance(otype, str) or otype in diplomacy_types or otype == "memory_update":
                continue
            ocqi = o.get("cqi")
            if ocqi is not None:
                if not _is_hashable_scalar(ocqi):
                    continue
                if ocqi in emp_cqis:
                    continue
                if isinstance(allowed_cqis, set) and ocqi not in allowed_cqis:
                    continue
            tcqi = o.get("target_cqi")
            if otype == "transfer_units" and _is_hashable_scalar(tcqi) and tcqi in emp_cqis:
                continue
            if otype in ("construct_building", "upgrade_building", "repair_building", "dismantle_building", "raise_army"):
                rk = o.get("region_key")
                if not _is_hashable_scalar(rk):
                    continue
                if isinstance(allowed_regs, set) and rk not in allowed_regs:
                    continue
            if otype in ("construct_building", "upgrade_building", "repair_building", "dismantle_building"):
                rk, si = o.get("region_key"), o.get("slot_index")
                if not (_is_hashable_scalar(rk) and _is_hashable_scalar(si)):
                    continue
                slot_k = (rk, si)
                if slot_k in seen_city_slots:
                    continue
            cost = _estimate_council_order_cost(o, briefing)
            if cost > 0 and cost > remaining_treasury:
                continue
            if otype in ("construct_building", "upgrade_building", "repair_building", "dismantle_building"):
                seen_city_slots.add((o.get("region_key"), o.get("slot_index")))
            remaining_treasury -= cost
            merged.append(o)
    return merged


def run_council_step(
    *,
    faction_key: str,
    personality_prompt: str,
    memory: dict[str, Any],
    briefing: dict[str, Any],
    gov_ai: config.AISettings,
    emperor_ai: config.AISettings,
    terrain_map: TerrainMap | None = None,
    timeout: float = 120.0,
    debug_reasons: bool = False,
    chat_recipients: set[str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, str]]:
    """Run Parallel Theater Governors + 1 Emperor coordinator and merge orders."""
    theaters = cluster_empire_theaters(briefing)
    dumped_prompts: dict[str, str] = {}
    planning_entries: list[dict[str, Any]] = []

    def _run_gov(th: dict[str, Any]) -> dict[str, Any]:
        gb = build_governor_briefing(briefing, th, terrain_map=terrain_map)
        gprompt = build_governor_prompt(personality_prompt, memory, gb, debug_reasons=debug_reasons)
        tname = th["name"]
        t0 = time.monotonic()
        try:
            raw = _invoke_agent_text(
                agent=gov_ai.agent,
                prompt=gprompt,
                model=gov_ai.model,
                thinking=gov_ai.thinking,
                timeout=timeout,
            )
            parsed = _strip_json_fences(raw)
            return {
                "theater": tname,
                "prompt_text": gprompt,
                "budget": th["budget"],
                "regions": len(th["regions"]),
                "armies": len(th["armies"]),
                "region_keys": set(th.get("region_keys") or ()),
                "army_cqis": {a.get("cqi") for a in (th.get("armies") or []) if isinstance(a, dict) and a.get("cqi") is not None},
                "orders": parsed.get("orders") if isinstance(parsed.get("orders"), list) else [],
                "theater_report": str(parsed.get("theater_report") or parsed.get("thought_summary") or ""),
                "prompt_bytes": len(gprompt.encode("utf-8")),
                "seconds": round(time.monotonic() - t0, 2),
                "model": gov_ai.model,
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "theater": tname,
                "prompt_text": gprompt,
                "budget": th["budget"],
                "regions": len(th["regions"]),
                "armies": len(th["armies"]),
                "orders": [],
                "theater_report": f"Governor call failed ({exc}); Emperor handles if urgent.",
                "prompt_bytes": len(gprompt.encode("utf-8")),
                "seconds": round(time.monotonic() - t0, 2),
                "model": gov_ai.model,
                "error": str(exc),
            }

    gov_results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max(1, len(theaters))) as pool:
        futures = [pool.submit(_run_gov, th) for th in theaters]
        for fut in futures:
            gov_results.append(fut.result())

    for gr in gov_results:
        dumped_prompts[f"gov_{gr['theater']}"] = gr["prompt_text"]
        planning_entries.append({
            "role": gr["theater"],
            "model": gr["model"],
            "seconds": gr["seconds"],
            "prompt_bytes": gr["prompt_bytes"],
            **({"error": gr["error"]} if gr.get("error") else {}),
        })

    gov_summaries = [
        {
            "theater": gr["theater"],
            "budget": gr["budget"],
            "regions": gr["regions"],
            "armies": gr["armies"],
            "report": gr["theater_report"],
            "planned_orders": [
                {k: o[k] for k in ("type", "cqi", "region_key", "target_region_key", "target_cqi", "building_key", "unit_key") if k in o}
                for o in gr["orders"][:12]
                if isinstance(o, dict)
            ],
        }
        for gr in gov_results
    ]
    emp_prompt = build_emperor_prompt(
        personality_prompt,
        memory,
        briefing,
        gov_summaries,
        chat_recipients=chat_recipients,
    )
    dumped_prompts["emperor"] = emp_prompt
    t_emp = time.monotonic()
    emp_error: str | None = None
    try:
        emp_raw = _invoke_agent_text(
            agent=emperor_ai.agent,
            prompt=emp_prompt,
            model=emperor_ai.model,
            thinking=emperor_ai.thinking,
            timeout=timeout,
        )
        emp_plan = _strip_json_fences(emp_raw)
    except Exception as exc:  # noqa: BLE001
        emp_error = str(exc)
        emp_plan = {
            "thought_summary": f"Emperor coordinator failed ({exc}); executing Regional Governor plans.",
            "orders": [],
            "memory_update": {},
        }
    planning_entries.append({
        "role": "emperor",
        "model": emperor_ai.model,
        "seconds": round(time.monotonic() - t_emp, 2),
        "prompt_bytes": len(emp_prompt.encode("utf-8")),
        **({"error": emp_error} if emp_error else {}),
    })

    if emp_error is not None and (not gov_results or all(gr.get("error") for gr in gov_results)):
        raise RuntimeError(f"Imperial Council failed (all model calls failed; emperor: {emp_error})")

    # Lift any misplaced {"type": "memory_update", ...} entries out of Emperor orders into top-level memory_update.
    emp_mem = dict(emp_plan.get("memory_update")) if isinstance(emp_plan.get("memory_update"), dict) else {}
    raw_emp_orders_top = emp_plan.get("orders")
    for o in (raw_emp_orders_top if isinstance(raw_emp_orders_top, list) else []):
        if isinstance(o, dict) and o.get("type") == "memory_update":
            for mk, mv in o.items():
                if mk != "type" and mk not in emp_mem:
                    emp_mem[mk] = mv

    merged_orders = _merge_council_orders(
        gov_results,
        emp_plan,
        treasury=int((briefing.get("our_faction") or {}).get("treasury") or 0),
        briefing=briefing,
    )
    combined_plan: dict[str, Any] = {
        "thought_summary": str(emp_plan.get("thought_summary") or "Imperial Council turn coordinated."),
        "orders": merged_orders,
        "memory_update": emp_mem,
    }
    if isinstance(emp_plan.get("diplomatic_messages"), list):
        combined_plan["diplomatic_messages"] = emp_plan["diplomatic_messages"]
    return combined_plan, planning_entries, dumped_prompts
