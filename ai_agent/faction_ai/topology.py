"""Compact topological theater & route graph for the periodic Grand Strategy Review."""

from __future__ import annotations

import math
from typing import Any

from . import config
from .terrain_map import TerrainMap, find_land_path, smooth_waypoints, snap_passable_tile

LAND_MARCH_TILES_PER_TURN: float = 28.0
SEA_SAIL_TILES_PER_TURN: float = 42.0
SEA_LINK_MAX_TILES: float = 75.0
MAX_DETAILED_FRONT_REGIONS: int = 14
MAX_ASTAR_CHECKS: int = 24


def _is_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _dist(x1: float, y1: float, x2: float, y2: float) -> float:
    return math.hypot(float(x1) - float(x2), float(y1) - float(y2))


def _compass(from_x: float, from_y: float, to_x: float, to_y: float) -> str:
    deg = math.degrees(math.atan2(float(to_y) - float(from_y), float(to_x) - float(from_x)))
    dirs = ("E", "NE", "N", "NW", "W", "SW", "S", "SE")
    return dirs[int((deg + 22.5) // 45) % 8]


def _slot_indicates_walls(bkey: str, chain: str = "") -> bool:
    bk = bkey.lower()
    ch = chain.lower()
    if not bk or bk.endswith("_ruins"):
        return False
    return (
        "_walled_" in bk
        or "_city_major_" in bk
        or "city_major" in ch
        or bk.startswith("rom_settlement_")
        or ch.startswith("rom_chain_settlement_")
        or bk.endswith(("_castle_2", "_castle_3", "_city_2", "_city_3", "_city_4"))
    )


def _detect_walled(reg: dict[str, Any]) -> bool | None:
    """Return True/False when fortification status is observable from `reg`, else None."""
    if isinstance(reg.get("is_walled"), bool):
        return reg["is_walled"]
    slots = reg.get("slots")
    if not isinstance(slots, list) or not slots:
        return None
    for slot in slots:
        if isinstance(slot, dict):
            bld = slot.get("building") if isinstance(slot.get("building"), dict) else {}
            bkey = str(slot.get("building_key") or bld.get("key") or "")
            chain = str(slot.get("chain") or bld.get("chain") or "")
            if _slot_indicates_walls(bkey, chain):
                return True
        elif isinstance(slot, str):
            parts = slot.split(":", 2)
            bkey = parts[2].split("@", 1)[0] if len(parts) == 3 else slot
            if _slot_indicates_walls(bkey):
                return True
    return False


def _detect_port(reg: dict[str, Any]) -> bool:
    if reg.get("has_port"):
        return True
    for slot in reg.get("slots") or []:
        if isinstance(slot, dict) and slot.get("type") == "port":
            return True
        if isinstance(slot, str) and ":port:" in slot:
            return True
    return False


def _has_water_crossing(tmap: TerrainMap, x1: float, y1: float, x2: float, y2: float) -> bool:
    dx = float(x2) - float(x1)
    dy = float(y2) - float(y1)
    dist = math.hypot(dx, dy)
    steps = max(4, int(round(dist)))
    water_hits = 0
    checked = 0
    for step in range(2, steps - 1):
        sx = int(round(float(x1) + (dx * step) / steps))
        sy = int(round(float(y1) + (dy * step) / steps))
        checked += 1
        if tmap.is_water(sx, sy):
            water_hits += 1
    if checked <= 0:
        return False
    return water_hits >= 2 and (water_hits / checked) >= 0.12


def _route_label(
    x1: Any,
    y1: Any,
    x2: Any,
    y2: Any,
    *,
    is_adjacent: bool,
    sea_hint: bool,
    tmap: TerrainMap | None,
    astar_budget: list[int],
    route_cache: dict[tuple[int, int, int, int, bool], str],
) -> str:
    """Compute a concise land/sea distance and turn-march label between two map points."""
    if not (_is_num(x1) and _is_num(y1) and _is_num(x2) and _is_num(y2)):
        return "sea" if sea_hint else "border"

    ix1, iy1 = int(round(float(x1))), int(round(float(y1)))
    ix2, iy2 = int(round(float(x2))), int(round(float(y2)))
    key_fwd = (ix1, iy1, ix2, iy2, sea_hint)
    if key_fwd in route_cache:
        return route_cache[key_fwd]

    euclid = _dist(float(x1), float(y1), float(x2), float(y2))
    rounded_e = max(1, int(round(euclid))) if euclid > 0.0 else 0

    label: str
    if (
        tmap is not None
        and tmap.width > 0
        and tmap.height > 0
        and not sea_hint
        and euclid <= 85.0
        and astar_budget[0] > 0
    ):
        astar_budget[0] -= 1
        s_pt = snap_passable_tile(tmap, (ix1, iy1), max_radius=6)
        g_pt = snap_passable_tile(tmap, (ix2, iy2), max_radius=6)
        path = find_land_path(tmap, s_pt, g_pt, margin=26, max_expansions=2800)
        if path is not None:
            wps = smooth_waypoints(tmap, path)
            pts = [s_pt, *wps] if wps else [s_pt, g_pt]
            plen = sum(_dist(a[0], a[1], b[0], b[1]) for a, b in zip(pts, pts[1:]))
            plen = max(plen, euclid * 0.92)
            p_tiles = max(1, int(round(plen))) if plen > 0.0 else 0
            turns = max(0.1, round(plen / LAND_MARCH_TILES_PER_TURN, 1))
            detour = ", detour" if (euclid >= 8.0 and plen >= euclid * 1.35) else ""
            label = f"land {p_tiles} tiles / ~{turns} turns{detour}"
        elif _has_water_crossing(tmap, float(x1), float(y1), float(x2), float(y2)):
            s_turns = max(0.2, round(euclid / SEA_SAIL_TILES_PER_TURN, 1))
            label = f"sea {rounded_e} tiles / ~{s_turns} turns"
        elif is_adjacent:
            est_detour = max(rounded_e + 12, int(round(euclid * 1.45)))
            d_turns = max(0.5, round(est_detour / LAND_MARCH_TILES_PER_TURN, 1))
            label = f"border detour (~{d_turns}+ turns, straight {rounded_e} tiles)"
        else:
            label = f"impassable/detour (straight {rounded_e} tiles)"
    elif sea_hint:
        s_turns = max(0.2, round(euclid / SEA_SAIL_TILES_PER_TURN, 1))
        sfx = "" if tmap is not None else " est"
        label = f"sea {rounded_e} tiles / ~{s_turns} turns{sfx}"
    else:
        turns = max(0.1, round(euclid / LAND_MARCH_TILES_PER_TURN, 1))
        prefix = "border" if is_adjacent else "dist"
        label = f"{prefix} {rounded_e} tiles / ~{turns} turns est"

    route_cache[key_fwd] = label
    route_cache[(ix2, iy2, ix1, iy1, sea_hint)] = label
    return label


def _format_army_short(arm: dict[str, Any]) -> str:
    name = str(arm.get("name") or f"army#{arm.get('cqi')}")
    cqi = arm.get("cqi")
    uc = arm.get("unit_count")
    parts = [f"cqi:{cqi}" if cqi is not None else "cqi:?"]
    if uc is not None:
        men = arm.get("men")
        parts.append(f"{uc}u/{men}m" if _is_num(men) else f"{uc}u")
    if _is_num(arm.get("army_value")) and int(arm["army_value"]) > 0:
        parts.append(f"val:{int(arm['army_value'])}")
    if _is_num(arm.get("upkeep")) and int(arm["upkeep"]) > 0:
        parts.append(f"upk:{int(arm['upkeep'])}")
    hp = arm.get("avg_strength_pct")
    if _is_num(hp) and float(hp) < 95.0:
        parts.append(f"{int(round(float(hp)))}%hp")
    if arm.get("needs_replenishment"):
        parts.append("LOW_HP")
    stance = str(arm.get("stance") or "")
    if stance.startswith("MILITARY_FORCE_ACTIVE_STANCE_TYPE_"):
        stance = stance[len("MILITARY_FORCE_ACTIVE_STANCE_TYPE_") :]
    if stance and stance != "DEFAULT":
        parts.append(stance)
    if arm.get("is_navy"):
        parts.append("navy")
    elif arm.get("is_at_sea"):
        parts.append("at_sea")
    if arm.get("in_port"):
        parts.append("in_port")
    if arm.get("is_blockading"):
        parts.append("blockading")
    if arm.get("is_besieging"):
        parts.append("besieging")
    if arm.get("winter_attrition_risk"):
        parts.append("winter_attrition")
    t1 = arm.get("enemy_1turn_threat")
    if isinstance(t1, dict) and t1.get("units"):
        parts.append(f"1t_threat:{t1['units']}u@{t1.get('nearest_dist')}t")
    return f"{name}({', '.join(parts)})"


def _compute_own_army_support(own_armies: list[dict[str, Any]]) -> dict[int, str]:
    """Classify each own land army as GROUPED (<=6 tiles), 1-turn support, ISOLATED, or SOLO."""
    land = [
        a
        for a in own_armies
        if not a.get("is_navy")
        and not a.get("is_at_sea")
        and isinstance(a.get("cqi"), int)
        and _is_num(a.get("x"))
        and _is_num(a.get("y"))
    ]
    out: dict[int, str] = {}
    for a in own_armies:
        if a.get("is_at_sea") and not a.get("is_navy") and isinstance(a.get("cqi"), int):
            out[int(a["cqi"])] = "[EMBARKED AT SEA]"
    if len(land) == 1:
        out[int(land[0]["cqi"])] = "[SOLO ARMY]"
        return out
    reinf_r = float(config.REINFORCEMENT_CANDIDATE_RADIUS)
    for arm in land:
        cqi = int(arm["cqi"])
        ax, ay = float(arm["x"]), float(arm["y"])
        grouped: list[dict[str, Any]] = []
        nearest: tuple[float, dict[str, Any], str] | None = None
        for other in land:
            ocqi = int(other["cqi"])
            if ocqi == cqi:
                continue
            ox, oy = float(other["x"]), float(other["y"])
            d = _dist(ax, ay, ox, oy)
            if d <= reinf_r:
                grouped.append(other)
            if nearest is None or d < nearest[0]:
                nearest = (d, other, _compass(ax, ay, ox, oy))
        if grouped:
            cluster_cqis = sorted([cqi, *(int(g["cqi"]) for g in grouped)])
            total_u = int(arm.get("unit_count") or 0) + sum(int(g.get("unit_count") or 0) for g in grouped)
            peers = "+".join(str(c) for c in cluster_cqis)
            out[cqi] = f"[GROUPED <=6 tiles (cqi:{peers}): {total_u}u combined]"
        elif nearest is not None:
            nd, narm, nbear = nearest
            ntiles = int(round(nd))
            if nd <= LAND_MARCH_TILES_PER_TURN:
                out[cqi] = f"[1-turn support: cqi:{narm['cqi']} at {ntiles} tiles {nbear}]"
            else:
                nturns = round(nd / LAND_MARCH_TILES_PER_TURN, 1)
                out[cqi] = f"[ISOLATED: nearest support cqi:{narm['cqi']} is {ntiles} tiles {nbear} (~{nturns} turns)]"
    return out


_RUIN_TAG = "RUIN (resettling halves the army)"


def _faction_tag(
    owner_key: str,
    *,
    own_key: str,
    war_set: set[str],
    our: dict[str, Any],
    fac_by_key: dict[str, dict[str, Any]],
) -> str:
    if not owner_key:
        return "UNOWNED"
    if owner_key == own_key:
        return "OWN"
    fac = fac_by_key.get(owner_key) or {}
    rel = str(fac.get("relation") or "")
    treaties = set(fac.get("treaties_with_us") or [])
    if owner_key in war_set or rel == "at_war" or "rebel" in owner_key.lower():
        return f"WAR:{owner_key}"
    if (
        "military_alliance" in treaties
        or "defensive_alliance" in treaties
        or "alliance" in treaties
        or owner_key in (our.get("allied_with") or [])
        or owner_key in (our.get("defensive_allies_with") or [])
        or owner_key in (our.get("military_allies_with") or [])
    ):
        return f"ALLY:{owner_key}"
    if "target_is_our_vassal" in treaties or owner_key in (our.get("vassals") or []):
        return f"VASSAL:{owner_key}"
    if "we_are_vassal_of" in treaties or owner_key in (our.get("vassal_of") or []):
        return f"OVERLORD:{owner_key}"

    has_nap = "non_aggression_pact" in treaties or owner_key in (our.get("non_aggression_pacts_with") or [])
    has_trade = "trade_agreement" in treaties or owner_key in (our.get("trading_with") or [])
    if has_nap and has_trade:
        base = f"NAP+TRADE:{owner_key}"
    elif has_nap:
        base = f"NAP:{owner_key}"
    elif has_trade:
        base = f"TRADE:{owner_key}"
    else:
        base = f"NEUTRAL:{owner_key}"

    extras: list[str] = []
    att = fac.get("attitude")
    if _is_num(att):
        aval = int(round(float(att)))
        sign = "+" if aval > 0 else ""
        tier = str(fac.get("attitude_tier") or "")
        extras.append(f"att={sign}{aval}({tier})" if tier else f"att={sign}{aval}")
    overlords = [str(v) for v in (fac.get("vassal_of") or []) if v and v != own_key]
    allies = [str(a) for a in (fac.get("allied_with") or []) if a and a != own_key]
    vassals = [str(v) for v in (fac.get("vassals") or []) if v and v != own_key]
    if overlords:
        extras.append(f"vassal_of:{','.join(overlords[:2])}")
    elif allies or vassals:
        cnt = len(set(allies) | set(vassals))
        extras.append(f"coalition:{cnt}")
    return f"{base} {' '.join(extras)}" if extras else base


def _format_odds_tag(target: dict[str, Any]) -> str:
    ao = target.get("assault_odds")
    if not isinstance(ao, dict) or ao.get("verdict") is None:
        return ""
    ratio = ao.get("grouped_ratio") if ao.get("grouped_ratio") is not None else ao.get("solo_ratio")
    parts = [f"{ratio}x" if ratio is not None else ""]
    if ao.get("rally_ratio") is not None:
        rcqis = ",".join(str(c) for c in (ao.get("rally_cqis") or []))
        parts.append(f"rally:{ao['rally_ratio']}x[{rcqis}]")
    parts.append(str(ao.get("verdict")))
    if ao.get("enemy_1turn_units"):
        parts.append(f"relief:{ao['enemy_1turn_units']}u hold:{ao['threat_1turn_ratio']}x")
    farther = ao.get("farther_relief_candidate")
    if farther:
        parts.append(f"farther:{farther['unit_count']}u@{farther['distance']}t")
    label = "odds_if_war:" if ao.get("if_war_declared") else "odds:"
    return label + " ".join(p for p in parts if p)


def build_campaign_topology(
    briefing: dict[str, Any],
    *,
    state: dict[str, Any] | None = None,
    terrain_map: TerrainMap | None = None,
) -> str:
    """Build a compact, Fog-of-War-safe topological theater graph for Grand Strategy Review."""
    if not isinstance(briefing, dict):
        return ""
    our = briefing.get("our_faction") or {}
    own_key = str(our.get("key") or "")
    own_regs = [r for r in (our.get("regions") or []) if isinstance(r, dict) and r.get("key")]
    own_armies = [a for a in (our.get("armies") or []) if isinstance(a, dict)]
    notable = [f for f in (briefing.get("notable_factions") or []) if isinstance(f, dict) and f.get("key")]

    if not own_regs and not own_armies and not notable:
        return ""

    war_set = {str(k) for k in (our.get("at_war_with") or []) if k}
    fac_by_key: dict[str, dict[str, Any]] = {}
    spotted_reg_by_key: dict[str, tuple[str, dict[str, Any]]] = {}
    spotted_armies_by_reg: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    spotted_all_armies: list[tuple[str, dict[str, Any]]] = []

    for fac in notable:
        fk = str(fac["key"])
        fac_by_key[fk] = fac
        if fac.get("relation") == "at_war" or fac.get("at_war"):
            war_set.add(fk)
        for nr in fac.get("nearby_regions") or []:
            if isinstance(nr, dict) and nr.get("key"):
                spotted_reg_by_key[str(nr["key"])] = (fk, nr)
        for na in fac.get("nearby_armies") or []:
            if isinstance(na, dict):
                spotted_all_armies.append((fk, na))
                rk = str(na.get("region_key") or "")
                if rk:
                    spotted_armies_by_reg.setdefault(rk, []).append((fk, na))

    own_reg_by_key = {str(r["key"]): r for r in own_regs}
    state_reg_by_key: dict[str, dict[str, Any]] = {}
    if isinstance(state, dict) and isinstance(state.get("regions"), list):
        for sr in state["regions"]:
            if isinstance(sr, dict) and sr.get("key"):
                state_reg_by_key[str(sr["key"])] = sr

    # Associate open-field spotted armies without a region_key to any settlement within 6 tiles.
    known_reg_coords: dict[str, tuple[float, float]] = {}
    for rk, r in own_reg_by_key.items():
        if _is_num(r.get("x")) and _is_num(r.get("y")):
            known_reg_coords[rk] = (float(r["x"]), float(r["y"]))
    for rk, (_, nr) in spotted_reg_by_key.items():
        if _is_num(nr.get("x")) and _is_num(nr.get("y")):
            known_reg_coords[rk] = (float(nr["x"]), float(nr["y"]))
    for fk, na in spotted_all_armies:
        if not na.get("region_key") and _is_num(na.get("x")) and _is_num(na.get("y")) and known_reg_coords:
            ax, ay = float(na["x"]), float(na["y"])
            best_rk, best_d = min(
                ((rk, _dist(ax, ay, rc[0], rc[1])) for rk, rc in known_reg_coords.items()),
                key=lambda item: item[1],
            )
            if best_d <= 6.0:
                spotted_armies_by_reg.setdefault(best_rk, []).append((fk, na))

    support_by_cqi = _compute_own_army_support(own_armies)
    own_armies_by_reg: dict[str, list[dict[str, Any]]] = {}
    for arm in own_armies:
        rk = str(arm.get("region_key") or "")
        if rk in own_reg_by_key and not arm.get("is_at_sea"):
            own_armies_by_reg.setdefault(rk, []).append(arm)

    astar_budget = [MAX_ASTAR_CHECKS]
    route_cache: dict[tuple[int, int, int, int, bool], str] = {}

    def _describe_target_region(rk: str, fallback_adj: dict[str, Any] | None = None) -> tuple[str, Any, Any, str]:
        """Return `(formatted_node, x, y, owner_key)` using strictly FoW-safe settlement info."""
        if rk in own_reg_by_key:
            oreg = own_reg_by_key[rk]
            rname = str(oreg.get("name") or rk)
            attrs = ["OWN"]
            if _detect_walled(oreg) is True:
                attrs.append("walled")
            if _detect_port(oreg):
                attrs.append("port")
            if oreg.get("garrison_unit_count") is not None:
                attrs.append(f"gar:{oreg['garrison_unit_count']}u")
            po = oreg.get("public_order")
            if _is_num(po):
                psign = "+" if int(round(float(po))) > 0 else ""
                attrs.append(f"PO:{psign}{int(round(float(po)))}")
            if oreg.get("under_siege"):
                attrs.append("UNDER_SIEGE!")
            elif oreg.get("threatened"):
                attrs.append("threatened")
            return f"{rname} ({rk}) [{' | '.join(attrs)}]", oreg.get("x"), oreg.get("y"), own_key

        if rk in spotted_reg_by_key:
            fk, nr = spotted_reg_by_key[rk]
            rname = str(nr.get("name") or (fallback_adj or {}).get("name") or rk)
            attrs = [
                _RUIN_TAG if nr.get("is_ruin")
                else _faction_tag(fk, own_key=own_key, war_set=war_set, our=our, fac_by_key=fac_by_key)
            ]
            w = _detect_walled(nr)
            if w is True:
                attrs.append("walled")
            elif w is False or "is_walled" not in nr:
                sraw = state_reg_by_key.get(rk)
                sw = _detect_walled(sraw) if sraw else None
                attrs.append("walled" if sw is True else "unwalled")
            if _detect_port(nr):
                attrs.append("port")
            if nr.get("under_siege"):
                attrs.append("UNDER_SIEGE")
            lg = nr.get("land_garrison") if isinstance(nr.get("land_garrison"), dict) else None
            if lg and lg.get("unit_count") is not None:
                uc = lg["unit_count"]
                men = lg.get("estimated_known_men")
                pct = lg.get("avg_strength_pct")
                g_txt = f"gar:{uc}u/{men}m" if _is_num(men) else f"gar:{uc}u"
                if _is_num(pct) and float(pct) < 95.0:
                    g_txt += f"@{int(round(float(pct)))}%"
                attrs.append(g_txt)
            elif nr.get("garrison_unit_count") is not None:
                attrs.append(f"gar:{nr['garrison_unit_count']}u")
            sp_here = spotted_armies_by_reg.get(rk) or []
            if sp_here:
                attrs.append("armies:" + "+".join(_format_army_short(a) for _, a in sp_here[:3]))
            odds_txt = _format_odds_tag(nr)
            if odds_txt:
                attrs.append(odds_txt)
            return f"{rname} ({rk}) [{' | '.join(attrs)}]", nr.get("x"), nr.get("y"), fk

        sraw = state_reg_by_key.get(rk)
        owner = str((fallback_adj or {}).get("owner") or (sraw or {}).get("owner") or "")
        rname = str((fallback_adj or {}).get("name") or (sraw or {}).get("name") or rk)
        attrs = [_faction_tag(owner, own_key=own_key, war_set=war_set, our=our, fac_by_key=fac_by_key)]
        if sraw:
            sw = _detect_walled(sraw)
            if sw is True:
                attrs.append("walled")
            elif sw is False:
                attrs.append("unwalled")
            if _detect_port(sraw):
                attrs.append("port")
        sp_here = spotted_armies_by_reg.get(rk) or []
        if sp_here:
            attrs.append("armies:" + "+".join(_format_army_short(a) for _, a in sp_here[:3]))
        return f"{rname} ({rk}) [{' | '.join(attrs)}]", (sraw or {}).get("x"), (sraw or {}).get("y"), owner

    lines: list[str] = [
        "Scale: <=6 tiles = same-battle reinforcement; ~28 tiles ≈ 1 land march turn; ~42 tiles ≈ 1 sea sail turn."
    ]

    # Classify & order owned regions: crisis -> war border -> foreign border -> active interior -> quiet interior.
    classified_own: list[tuple[int, str, dict[str, Any], list[dict[str, Any]]]] = []
    for oreg in own_regs:
        rk = str(oreg["key"])
        raw_adj = [a for a in (oreg.get("adjacent") or []) if isinstance(a, dict) and a.get("key")]
        if not raw_adj and rk in state_reg_by_key:
            for adj_k in state_reg_by_key[rk].get("adjacent") or []:
                ar = state_reg_by_key.get(str(adj_k))
                if ar:
                    raw_adj.append({"key": str(adj_k), "name": ar.get("name"), "owner": ar.get("owner")})
        adj_owners = {str(a.get("owner") or "") for a in raw_adj if a.get("owner") and a.get("owner") != own_key}
        po = oreg.get("public_order")
        san, sq = oreg.get("sanitation"), oreg.get("squalor")
        has_local_enemy = bool(spotted_armies_by_reg.get(rk))
        if oreg.get("under_siege"):
            prio, badge = 0, "UNDER SIEGE!"
        elif oreg.get("rebel_army_present") or oreg.get("rebellion_risk") or oreg.get("threatened") or has_local_enemy:
            prio, badge = 0, "CRISIS / THREATENED"
        elif adj_owners & war_set:
            prio, badge = 1, "FRONTIER:WAR"
        elif adj_owners:
            prio, badge = 2, "FRONTIER"
        elif (
            own_armies_by_reg.get(rk)
            or (_is_num(po) and float(po) <= -20)
            or (_is_num(san) and _is_num(sq) and float(san) < float(sq))
            or oreg.get("repair_options")
        ):
            prio, badge = 3, "INTERIOR"
        else:
            prio, badge = 4, "SAFE INTERIOR"
        classified_own.append((prio, badge, oreg, raw_adj))

    classified_own.sort(key=lambda it: (it[0], -int(it[2].get("wealth") or 0), str(it[2].get("key") or "")))

    if not classified_own:
        if our.get("homeless_survival_crisis"):
            home = f" (ancestral home_region: {our['home_region']})" if our.get("home_region") else ""
            lines.append(f"OUR REGIONS: NONE — HOMELESS SURVIVAL CRISIS{home} (capture a settlement immediately!).")
        elif our.get("is_horde"):
            lines.append("OUR REGIONS: HORDE MODE (mobile encampment forces).")

    detailed_own: list[tuple[int, str, dict[str, Any], list[dict[str, Any]]]] = []
    folded_own: list[dict[str, Any]] = []
    show_all_own = len(classified_own) <= 10
    for item in classified_own:
        prio, _badge, oreg, _adj = item
        rk = str(oreg["key"])
        if show_all_own or prio <= 1 or own_armies_by_reg.get(rk) or (prio <= 3 and len(detailed_own) < MAX_DETAILED_FRONT_REGIONS):
            detailed_own.append(item)
        else:
            folded_own.append(oreg)

    shown_own_army_cqis: set[int] = set()
    border_shown_foreign_keys: set[str] = set()

    if detailed_own or folded_own:
        lines.append("OUR REGIONS & CONNECTIONS:")
    for _prio, badge, oreg, raw_adj in detailed_own:
        rk = str(oreg["key"])
        rname = str(oreg.get("name") or rk)
        rx, ry = oreg.get("x"), oreg.get("y")
        tags: list[str] = [rk]
        w = _detect_walled(oreg)
        if w is True:
            tags.append("walled")
        elif w is False:
            tags.append("unwalled")
        if _detect_port(oreg):
            tags.append("port")
        if oreg.get("garrison_unit_count") is not None:
            g_str = f"gar:{oreg['garrison_unit_count']}u"
            if _is_num(oreg.get("garrison_avg_strength_pct")) and float(oreg["garrison_avg_strength_pct"]) < 95.0:
                g_str += f"@{int(round(float(oreg['garrison_avg_strength_pct'])))}%"
            tags.append(g_str)
        po = oreg.get("public_order")
        if _is_num(po):
            p_int = int(round(float(po)))
            tags.append(f"PO:{'+' if p_int > 0 else ''}{p_int}")
        san, sq = oreg.get("sanitation"), oreg.get("squalor")
        if _is_num(san) and _is_num(sq) and float(san) < float(sq):
            tags.append(f"squalor_deficit:{int(san)}<{int(sq)}")
        if oreg.get("rebellion_risk"):
            tags.append(f"rebel_risk:{oreg['rebellion_risk']}")
        if oreg.get("rebel_army_present"):
            tags.append("REBEL_ARMY_HERE")
        if oreg.get("repair_options"):
            tags.append(f"damaged:{len(oreg['repair_options'])}")

        armies_here = own_armies_by_reg.get(rk) or []
        arm_suffix = ""
        if armies_here:
            a_parts: list[str] = []
            seen_group_tag: str | None = None
            for a in armies_here:
                acqi = a.get("cqi")
                if isinstance(acqi, int):
                    shown_own_army_cqis.add(acqi)
                s_tag = support_by_cqi.get(acqi, "") if isinstance(acqi, int) else ""
                if s_tag.startswith("[GROUPED"):
                    seen_group_tag = s_tag
                    a_parts.append(_format_army_short(a))
                else:
                    a_parts.append(f"{_format_army_short(a)} {s_tag}".strip())
            arm_suffix = " — Our armies: " + " + ".join(a_parts)
            if seen_group_tag:
                arm_suffix += f" {seen_group_tag}"
        sp_intruders = spotted_armies_by_reg.get(rk) or []
        if sp_intruders:
            arm_suffix += " | Intruders here: " + "+".join(
                f"{fk}:{_format_army_short(na)}" for fk, na in sp_intruders[:3]
            )

        lines.append(f"- [{badge}] {rname} ({' | '.join(tags)}){arm_suffix}")

        # Collect foreign land/border branches + coastal sea-port links, and compact internal OWN links into one line.
        branch_items: list[tuple[int, float, str, str]] = []
        own_link_items: list[tuple[float, str]] = []
        adj_keys_seen: set[str] = set()
        for adj in raw_adj:
            ak = str(adj.get("key") or "")
            if not ak or ak in adj_keys_seen:
                continue
            adj_keys_seen.add(ak)
            desc, tx, ty, towner = _describe_target_region(ak, fallback_adj=adj)
            d_sort = _dist(float(rx), float(ry), float(tx), float(ty)) if (_is_num(rx) and _is_num(ry) and _is_num(tx) and _is_num(ty)) else 999.0
            if towner == own_key:
                use_own_tmap = terrain_map if len(own_regs) <= 6 else None
                own_lbl = _route_label(
                    rx,
                    ry,
                    tx,
                    ty,
                    is_adjacent=True,
                    sea_hint=False,
                    tmap=use_own_tmap,
                    astar_budget=astar_budget,
                    route_cache=route_cache,
                )
                short_own_lbl = (
                    own_lbl.replace("land ", "")
                    .replace("border ", "")
                    .replace(" turns est", "t")
                    .replace(" turns", "t")
                )
                oname = str((own_reg_by_key.get(ak) or adj).get("name") or ak)
                own_link_items.append((d_sort, f"{oname} ({ak}, {short_own_lbl})"))
                continue
            if towner:
                border_shown_foreign_keys.add(ak)
            r_lbl = _route_label(
                rx,
                ry,
                tx,
                ty,
                is_adjacent=True,
                sea_hint=False,
                tmap=terrain_map,
                astar_budget=astar_budget,
                route_cache=route_cache,
            )
            order_prio = 0 if towner in war_set else 1
            branch_items.append((order_prio, d_sort, r_lbl, desc))

        # Coastal port-to-port sea strike / reinforcement links not already in `adjacent`.
        if _detect_port(oreg) and _is_num(rx) and _is_num(ry):
            sea_candidates: list[tuple[int, float, str, Any, Any]] = []
            for sk, (sfk, snr) in spotted_reg_by_key.items():
                if sk in adj_keys_seen or not _detect_port(snr):
                    continue
                sx, sy = snr.get("x"), snr.get("y")
                if not (_is_num(sx) and _is_num(sy)):
                    continue
                sd = _dist(float(rx), float(ry), float(sx), float(sy))
                if sd > SEA_LINK_MAX_TILES:
                    continue
                if terrain_map is not None and not _has_water_crossing(terrain_map, float(rx), float(ry), float(sx), float(sy)):
                    continue
                sprio = 0 if sfk in war_set else 1
                sea_candidates.append((sprio, sd, sk, sx, sy))
            sea_candidates.sort(key=lambda it: (it[0], it[1], it[2]))
            for sprio, sd, sk, sx, sy in sea_candidates[:2]:
                desc, _, _, towner = _describe_target_region(sk)
                if towner and towner != own_key:
                    border_shown_foreign_keys.add(sk)
                r_lbl = _route_label(
                    rx,
                    ry,
                    sx,
                    sy,
                    is_adjacent=False,
                    sea_hint=True,
                    tmap=terrain_map,
                    astar_budget=astar_budget,
                    route_cache=route_cache,
                )
                branch_items.append((sprio, sd, r_lbl, desc))

        branch_items.sort(key=lambda it: (it[0], it[1], it[3]))
        own_link_items.sort(key=lambda it: (it[0], it[1]))
        has_own_line = bool(own_link_items)
        for idx, (_bp, _bd, r_lbl, desc) in enumerate(branch_items):
            is_last = (idx == len(branch_items) - 1) and not has_own_line
            connector = "└──" if is_last else "├──"
            lines.append(f"  {connector}({r_lbl})──> {desc}")
        if has_own_line:
            lines.append(f"  └── Own links: {', '.join(txt for _, txt in own_link_items)}")

    if folded_own:
        quiet_names = [
            f"{r.get('name') or r['key']}({r['key']}, {'port,' if _detect_port(r) else ''}PO:{r.get('public_order', '?')})"
            for r in folded_own[:12]
        ]
        more = f" +{len(folded_own) - 12} more" if len(folded_own) > 12 else ""
        lines.append(f"- [QUIET INTERIOR x{len(folded_own)}] {', '.join(quiet_names)}{more}")

    # Expeditionary, at-sea, besieging, or homeless/horde own armies not already shown at an owned settlement.
    field_armies = [
        a
        for a in own_armies
        if not (isinstance(a.get("cqi"), int) and int(a["cqi"]) in shown_own_army_cqis)
    ]
    if field_armies:
        lines.append("FIELD / EXPEDITIONARY OUR ARMIES:")
        for arm in field_armies:
            acqi = arm.get("cqi")
            s_tag = support_by_cqi.get(acqi, "") if isinstance(acqi, int) else ""
            default_loc = "open sea" if (arm.get("is_at_sea") or arm.get("is_navy")) else "open field"
            rname_a = str(arm.get("region_name") or "").strip()
            rkey_a = str(arm.get("region_key") or "").strip()
            if rname_a and rkey_a and rname_a != rkey_a:
                loc = f"{rname_a} ({rkey_a})"
            else:
                loc = rname_a or rkey_a or default_loc
            extra: list[str] = [f"in/near {loc}"]
            if arm.get("is_besieging"):
                b_key = arm.get("besieging_region_key") or arm.get("region_key") or "?"
                s_info = arm.get("siege") if isinstance(arm.get("siege"), dict) else {}
                ca_flag = s_info.get("can_assault")
                tb = s_info.get("turns_besieged")
                extra.append(f"BESIEGING {b_key} (can_assault={ca_flag}, turns={tb})")
            t1 = arm.get("enemy_1turn_threat")
            if isinstance(t1, dict) and t1.get("units"):
                extra.append(f"1t_enemy_threat:{t1['units']}u@{t1.get('nearest_dist')} tiles")
            if arm.get("needs_replenishment"):
                extra.append("LOW_HP_REPLENISH")
            lines.append(f"- {_format_army_short(arm)} [{' | '.join(extra)}] {s_tag}".rstrip())

    # Active war theaters: deeper settlements, non-border war fronts, and open-field spotted enemy stacks.
    own_anchor_pts: list[tuple[float, float, str]] = [
        (float(r["x"]), float(r["y"]), str(r.get("name") or r["key"]))
        for r in own_regs
        if _is_num(r.get("x")) and _is_num(r.get("y"))
    ] or [
        (float(a["x"]), float(a["y"]), str(a.get("name") or f"cqi:{a.get('cqi')}"))
        for a in own_armies
        if _is_num(a.get("x")) and _is_num(a.get("y"))
    ]

    def _nearest_own_anchor(tx: Any, ty: Any) -> tuple[float, str] | None:
        if not (_is_num(tx) and _is_num(ty)) or not own_anchor_pts:
            return None
        fx, fy = float(tx), float(ty)
        ax, ay, aname = min(own_anchor_pts, key=lambda ref: _dist(fx, fy, ref[0], ref[1]))
        d = _dist(fx, fy, ax, ay)
        if d < 1.0:
            return d, f"at {aname}"
        return d, f"{int(round(d))} tiles {_compass(ax, ay, fx, fy)} of {aname}"

    war_lines: list[str] = []
    for wfk in sorted(war_set):
        wfac = fac_by_key.get(wfk) or {}
        wname = str(wfac.get("name") or wfk)
        tot_r = wfac.get("total_regions")
        rk_rank = wfac.get("power_rank")
        hdr_bits = [wfk]
        if tot_r is not None:
            hdr_bits.append(f"{tot_r} regions")
        if rk_rank is not None:
            hdr_bits.append(f"power_rank #{rk_rank}")

        # Gather spotted nearby_regions + (if state provided) static war-enemy regions for theater depth.
        enemy_reg_keys: list[str] = [
            str(nr["key"])
            for nr in (wfac.get("nearby_regions") or [])
            if isinstance(nr, dict) and nr.get("key")
        ]
        seen_ek = set(enemy_reg_keys)
        if state_reg_by_key:
            for srk, sreg in state_reg_by_key.items():
                if sreg.get("owner") == wfk and srk not in seen_ek:
                    enemy_reg_keys.append(srk)
                    seen_ek.add(srk)

        scored_eregs: list[tuple[float, str]] = []
        for erk in enemy_reg_keys:
            _, ex, ey, _ = _describe_target_region(erk)
            anc = _nearest_own_anchor(ex, ey)
            scored_eregs.append((anc[0] if anc else 999.0, erk))
        scored_eregs.sort(key=lambda it: (it[0], it[1]))

        reg_items: list[str] = []
        for _ed, erk in scored_eregs[:6]:
            desc, ex, ey, _ = _describe_target_region(erk)
            anc = _nearest_own_anchor(ex, ey)
            deeper_links: list[str] = []
            sreg = state_reg_by_key.get(erk)
            if sreg:
                for dak in (sreg.get("adjacent") or [])[:5]:
                    dak_s = str(dak)
                    if dak_s in own_reg_by_key:
                        continue
                    dar = state_reg_by_key.get(dak_s)
                    if dar and dar.get("owner") == wfk:
                        deeper_links.append(str(dar.get("name") or dak_s))
            loc_note = f" ({anc[1]})" if (anc and erk not in border_shown_foreign_keys) else ""
            deep_note = f" -> deeper:{','.join(deeper_links[:3])}" if deeper_links else ""
            reg_items.append(f"  * {desc}{loc_note}{deep_note}")

        field_enemy_stacks = [
            na
            for na in (wfac.get("nearby_armies") or [])
            if isinstance(na, dict) and str(na.get("region_key") or "") not in seen_ek
        ]
        stack_items: list[str] = []
        for na in field_enemy_stacks[:4]:
            anc = _nearest_own_anchor(na.get("x"), na.get("y"))
            loc_s = f" @ {anc[1]}" if anc else ""
            stack_items.append(f"  * Spotted field army: {_format_army_short(na)}{loc_s}")

        if reg_items or stack_items:
            more_r = f" (+{len(scored_eregs) - 6} deeper regions)" if len(scored_eregs) > 6 else ""
            war_lines.append(f"- Enemy {wname} ({' | '.join(hdr_bits)}){more_r}:")
            war_lines.extend(reg_items)
            war_lines.extend(stack_items)

    if war_lines:
        lines.append("ACTIVE WAR THEATERS & ENEMY DEPTH (Fog-of-War respected):")
        lines.extend(war_lines)

    # Peacetime & flank expansion assessment: rank reachable non-war, non-allied neighbors by vulnerability,
    # active foreign wars (distraction), treaty locks, coalition protection, and soft/unguarded borders.
    state_fac_by_key: dict[str, dict[str, Any]] = {}
    if isinstance(state, dict) and isinstance(state.get("factions"), list):
        for sf in state["factions"]:
            if isinstance(sf, dict) and sf.get("key"):
                state_fac_by_key[str(sf["key"])] = sf

    non_rebel_wars = {w for w in war_set if "rebel" not in w.lower()}
    max_expansion_candidates = 5 if not non_rebel_wars else 3
    expansion_candidates: list[tuple[tuple[int, float, float, str], list[str]]] = []

    for nfac in notable:
        nfk = str(nfac.get("key") or "")
        if not nfk or nfk == own_key or nfk in war_set or "rebel" in nfk.lower():
            continue
        ftag = _faction_tag(nfk, own_key=own_key, war_set=war_set, our=our, fac_by_key=fac_by_key)
        if ftag.startswith(("ALLY:", "VASSAL:", "OVERLORD:")):
            continue

        n_regs = [
            nr
            for nr in (nfac.get("nearby_regions") or [])
            if isinstance(nr, dict)
            and nr.get("key")
            and (
                nr.get("is_adjacent_to_us")
                or (nr.get("distance_to_us") is not None and _is_num(nr.get("distance_to_us")) and float(nr["distance_to_us"]) <= SEA_LINK_MAX_TILES)
                or str(nr["key"]) in border_shown_foreign_keys
            )
        ]
        if not n_regs:
            continue

        s_fac = state_fac_by_key.get(nfk) or {}
        treaties = set(nfac.get("treaties_with_us") or [])
        has_nap_or_access = bool(
            {"non_aggression_pact", "military_access"} & treaties
            or nfk in (our.get("non_aggression_pacts_with") or [])
            or nfk in (our.get("military_access_with") or [])
        )
        has_trade = "trade_agreement" in treaties or nfk in (our.get("trading_with") or [])

        raw_wars = list(nfac.get("at_war_with") or s_fac.get("at_war_with") or [])
        other_wars = [str(w) for w in raw_wars if w and str(w) != own_key and "rebel" not in str(w).lower()]
        overlords = [
            str(v)
            for v in (nfac.get("vassal_of") or s_fac.get("vassal_of") or [])
            if v and str(v) != own_key
        ]
        allies = [
            str(a)
            for a in (nfac.get("allied_with") or s_fac.get("allied_with") or [])
            if a and str(a) != own_key
        ]
        vassals = [
            str(v)
            for v in (nfac.get("vassals") or s_fac.get("vassals") or [])
            if v and str(v) != own_key
        ]
        coalition_peers = sorted(set(overlords) | set(allies) | set(vassals))

        sp_stacks = [na for na in (nfac.get("nearby_armies") or []) if isinstance(na, dict)]
        sp_total_u = sum(int(na.get("unit_count") or 0) for na in sp_stacks)
        tot_r = int(nfac.get("total_regions") if _is_num(nfac.get("total_regions")) else len(s_fac.get("regions") or n_regs))
        att_val = float(nfac["attitude"]) if _is_num(nfac.get("attitude")) else 0.0
        is_soft_border = (sp_total_u <= 8) and any(
            int(nr.get("garrison_unit_count") or 0) <= 12
            or (
                (_detect_walled(nr) is False or (not nr.get("is_walled") and _detect_walled(state_reg_by_key.get(str(nr["key"])) or {}) is False))
                and int(nr.get("garrison_unit_count") or 0) <= 16
            )
            for nr in n_regs
        )

        if has_nap_or_access:
            posture_prio, posture_badge = 4, "TREATY-BOUND (break_treaty needed first)"
        elif overlords or len(coalition_peers) >= 2:
            posture_prio, posture_badge = 3, "COALITION RISK"
        elif att_val >= 15.0 and has_trade:
            posture_prio, posture_badge = 2, "FRIENDLY PARTNER"
        elif not coalition_peers and att_val < 15.0 and ((bool(other_wars) and sp_total_u <= 12) or is_soft_border):
            posture_prio, posture_badge = 0, "VULNERABLE OPENING"
        else:
            posture_prio, posture_badge = 1, "BORDER CANDIDATE"
        min_d = min(
            (float(nr["distance_to_us"]) for nr in n_regs if _is_num(nr.get("distance_to_us"))),
            default=(float(nfac["distance"]) if _is_num(nfac.get("distance")) else 99.0),
        )

        nname = str(nfac.get("name") or nfk)
        rel_label = "NAP+TRADE" if (has_nap_or_access and has_trade) else ("NAP" if has_nap_or_access else ("TRADE" if has_trade else "NEUTRAL"))
        meta_bits: list[str] = [nfk, rel_label]
        if _is_num(nfac.get("attitude")):
            aval = int(round(att_val))
            sign = "+" if aval > 0 else ""
            tier = str(nfac.get("attitude_tier") or "")
            meta_bits.append(f"att={sign}{aval}({tier})" if tier else f"att={sign}{aval}")
        meta_bits.append(f"{tot_r} regions")
        if nfac.get("power_rank") is not None:
            meta_bits.append(f"rank #{nfac['power_rank']}")
        if nfac.get("can_trade") and not has_trade:
            meta_bits.append("can_trade")
        if overlords:
            meta_bits.append(f"vassal_of:{','.join(overlords[:2])}")
        elif coalition_peers:
            meta_bits.append(f"coalition({len(coalition_peers)}):{','.join(coalition_peers[:3])}")
        else:
            meta_bits.append("NO ALLIES/OVERLORD")
        if other_wars:
            meta_bits.append(f"distracted in {len(other_wars)} war(s):{','.join(other_wars[:3])}")
        else:
            meta_bits.append("at peace")

        if sp_stacks:
            st_desc = f"{len(sp_stacks)} stack(s), {sp_total_u}u ({'+'.join(_format_army_short(a) for a in sp_stacks[:2])})"
        else:
            st_desc = "NONE spotted on border"

        n_regs_sorted = sorted(
            n_regs,
            key=lambda r: (0 if r.get("is_adjacent_to_us") else 1, float(r.get("distance_to_us") or 99.0), str(r.get("key") or "")),
        )
        b_targets: list[str] = []
        for nr in n_regs_sorted[:3]:
            nrk = str(nr["key"])
            nr_name = str(nr.get("name") or nrk)
            t_bits: list[str] = [_RUIN_TAG] if nr.get("is_ruin") else []
            w_nr = _detect_walled(nr)
            if w_nr is True:
                t_bits.append("walled")
            else:
                sraw = state_reg_by_key.get(nrk)
                t_bits.append("walled" if (sraw and _detect_walled(sraw) is True) else "unwalled")
            if _detect_port(nr):
                t_bits.append("port")
            if nr.get("garrison_unit_count") is not None:
                t_bits.append(f"gar:{nr['garrison_unit_count']}u")
            odds_txt = _format_odds_tag(nr)
            if odds_txt:
                t_bits.append(odds_txt)
            deeper_n: list[str] = []
            sreg_n = state_reg_by_key.get(nrk)
            if sreg_n:
                for dak in (sreg_n.get("adjacent") or [])[:5]:
                    dak_s = str(dak)
                    if dak_s in own_reg_by_key:
                        continue
                    dar = state_reg_by_key.get(dak_s)
                    if dar and dar.get("owner") == nfk:
                        deeper_n.append(str(dar.get("name") or dak_s))
            deep_sfx = f" -> deeper:{','.join(deeper_n[:2])}" if deeper_n else ""
            b_targets.append(f"{nr_name} ({nrk}) [{' | '.join(t_bits)}]{deep_sfx}")

        cand_lines = [
            f"- [{posture_badge}] {nname} ({' | '.join(meta_bits)})",
            f"  * Border/coastal targets: {'; '.join(b_targets)} | Spotted border armies: {st_desc}",
        ]
        expansion_candidates.append(((posture_prio, att_val, min_d, nfk), cand_lines))

    if expansion_candidates:
        expansion_candidates.sort(key=lambda it: it[0])
        lines.append("EXPANSION & NEIGHBOR VULNERABILITY (Fog-of-War respected):")
        for _score, cand_lines in expansion_candidates[:max_expansion_candidates]:
            lines.extend(cand_lines)

    return "\n".join(lines)
