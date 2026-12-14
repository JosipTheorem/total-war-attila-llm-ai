"""Prepare routine diplomacy and building advice before the next faction is held."""

from __future__ import annotations

import json

from .briefing import rank_and_diversify_build_options


ROUTINE_DEALS = frozenset({"trade_agreement", "non_aggression_pact", "military_access"})
MAX_EARLY_DEALS = 2


def matches_held_turn(snapshot: dict, faction_key: str, turn: int) -> bool:
    return (
        snapshot.get("active_faction") == faction_key
        and snapshot.get("turn_number") == turn
        and snapshot.get("active_phase") == "FactionAboutToEndTurn"
        and snapshot.get("is_player_turn") is False
        and (snapshot.get("pending_battle") or {}).get("is_active") is not True
    )


def build_preparation_prompt(personality: str, memory: dict, briefing: dict, *, native_construction: bool = False) -> str:
    own = briefing["our_faction"]
    strategy = memory.get("strategic_plan") or {}
    context = {
        "turn": briefing["turn"], "faction": own["key"], "treasury": own.get("treasury"),
        "net_income": own.get("net_income"), "at_war_with": own.get("at_war_with", []),
        "current_goal": memory.get("current_goal"), "strategy": strategy.get("focus"),
        "recent_refusals": memory.get("declined_deals", {}),
        "neighbors": [
            {k: f[k] for k in ("key", "relation", "attitude", "attitude_tier", "distance", "treaties_with_us", "can_trade") if k in f}
            for f in briefing.get("notable_factions", [])
        ],
    }
    if not native_construction:
        context["regions"] = [
            {k: r[k] for k in ("key", "name", "threatened", "under_siege", "public_order", "sanitation",
                              "repair_options", "build_options") if k in r}
            for r in shortlist_buildings(briefing)["our_faction"]["regions"]
        ]
    common = (
        "Prefer a few useful offers and leave upcoming war targets alone. "
        "Propose trade_agreement only for neighbors marked can_trade: true; otherwise focus on non_aggression_pact or mutual military_access. "
        "Military access is mutual; offer it only where both sides crossing borders is useful. "
        "Free single-term trade, non-aggression and mutual access offers are sent automatically at turn start after live checks. "
    )
    if native_construction:
        return (
            f"{personality}\n\nPrepare routine diplomacy for the next held faction turn. "
            "Use only the supplied keys. The live commander handles war, peace, recruitment and army orders; "
            "Attila's own AI handles construction. "
            + common
            + 'Return only JSON: {"orders":[{"type":"propose_deal","target_faction_key":"...","actions":["non_aggression_pact"],"offer_gold":0,"demand_gold":0}]}.\n'
            + json.dumps(context, ensure_ascii=False, separators=(",", ":"))
        )
    return (
        f"{personality}\n\nPrepare routine diplomacy and building recommendations for the next held faction turn. "
        "Use only the supplied keys. The live commander handles war, peace, recruitment, repairs, demolition, and army orders, "
        "and will only see the building options you recommend here. "
        + common
        + "Recommend up to five concrete building options across regions and leave final spending to the live commander. "
        'Return only JSON: {"orders":[{"type":"propose_deal","target_faction_key":"...","actions":["non_aggression_pact"],"offer_gold":0,"demand_gold":0}],'
        '"building_recommendations":[{"region_key":"...","slot_index":0,"building_key":"...","reason":"..."}]}.\n'
        + json.dumps(context, ensure_ascii=False, separators=(",", ":"))
    )


def build_tactical_split_briefing(briefing: dict, recommendations: list | None = None) -> dict:
    """Build a lean tactical prompt view after split preparation: only recommended builds and war/peace diplomacy."""
    own = briefing.get("our_faction") or {}
    suggested = {
        (r["region_key"], r["slot_index"], r["building_key"]): str(r.get("reason", ""))[:180]
        for r in recommendations or [] if isinstance(r, dict) and isinstance(r.get("region_key"), str)
        and type(r.get("slot_index")) is int and isinstance(r.get("building_key"), str)
    }
    regions = []
    for region in own.get("regions") or []:
        options = region.get("build_options") or []
        matched = []
        seen_slots = set()
        for option in options:
            slot = option.get("slot_index")
            key = (region.get("key"), slot, option.get("building_key"))
            if key in suggested and slot not in seen_slots:
                matched.append({**option, "recommended_reason": suggested[key]})
                seen_slots.add(slot)
        regions.append({**region, "build_options": matched})

    war_set = set(own.get("at_war_with") or [])
    ally_set = set(own.get("allied_with") or []) | set(own.get("vassals") or [])
    vassal_of = own.get("vassal_of")
    if isinstance(vassal_of, str) and vassal_of:
        ally_set.add(vassal_of)
    elif isinstance(vassal_of, list):
        for ov in vassal_of:
            if isinstance(ov, str) and ov:
                ally_set.add(ov)
    keep_keys = set(war_set) | ally_set
    for offer in briefing.get("incoming_offers") or []:
        if isinstance(offer, dict) and isinstance(offer.get("proposer"), str):
            keep_keys.add(offer["proposer"])
    for msg in briefing.get("diplomatic_court_chat") or []:
        if isinstance(msg, dict):
            for field in ("sender", "recipient"):
                if isinstance(msg.get(field), str):
                    keep_keys.add(msg[field])
    early = briefing.get("early_diplomacy") or {}
    if isinstance(early, dict):
        for item in early.get("attempted") or []:
            if isinstance(item, dict) and isinstance(item.get("target"), str):
                keep_keys.add(item["target"])
        for item in early.get("suggestions") or []:
            if isinstance(item, dict) and isinstance(item.get("target_faction_key"), str):
                keep_keys.add(item["target_faction_key"])

    tactical_factions = []
    for fac in briefing.get("notable_factions") or []:
        if not isinstance(fac, dict):
            continue
        fkey = fac.get("key")
        is_tactical = (
            fac.get("relation") == "at_war"
            or fkey in keep_keys
            or bool(fac.get("nearby_armies"))
            or bool(fac.get("nearby_regions"))
        )
        if not is_tactical:
            continue
        tactical_factions.append({k: v for k, v in fac.items() if k not in ("can_trade", "trade_value")})

    lean_own = {k: v for k, v in own.items() if k not in ("trade_route_limit_reached",)}
    lean_own["regions"] = regions
    out = {
        k: v for k, v in briefing.items()
        if k not in ("verified_trade_partners", "trade_eligibility_status")
    }
    out["our_faction"] = lean_own
    out["notable_factions"] = tactical_factions
    out["split_tactical_mode"] = True
    return out


def shortlist_buildings(briefing: dict, recommendations: list | None = None) -> dict:
    """Trim routine live choices on a copy, keeping urgent detail and the complete validator input."""
    own = briefing.get("our_faction") or {}
    suggested = {
        (r["region_key"], r["slot_index"], r["building_key"]): str(r.get("reason", ""))[:180]
        for r in recommendations or [] if isinstance(r, dict) and isinstance(r.get("region_key"), str)
        and type(r.get("slot_index")) is int and isinstance(r.get("building_key"), str)
    }
    regions = []
    for region in own.get("regions") or []:
        options = region.get("build_options") or []
        if not options:
            regions.append(region)
            continue
        urgent = any(region.get(key) for key in (
            "under_siege", "threatened", "repair_options", "siege_attrition_risk", "rebellion_risk", "rebel_army_present",
        )) or bool(own.get("redevelop_for_military_hint"))
        ranked = options if urgent else rank_and_diversify_build_options(
            region, options, max_options=3,
            has_food_shortage=bool(own.get("has_food_shortage")), losing_money=bool(own.get("losing_money")),
        )
        preferred = []
        suggested_slots = set()
        for option in options:
            slot = option.get("slot_index")
            key = (region.get("key"), slot, option.get("building_key"))
            if key in suggested and (urgent or slot not in suggested_slots):
                preferred.append({**option, "recommended_reason": suggested[key]})
                suggested_slots.add(slot)
        chosen = preferred + [o for o in ranked if not any(
            o.get("slot_index") == p.get("slot_index") and o.get("building_key") == p.get("building_key")
            for p in preferred
        )]
        regions.append({**region, "build_options": chosen if urgent else chosen[:3]})
    return {**briefing, "our_faction": {**own, "regions": regions}}


def choose_early_deals(
    orders: list, briefing: dict, memory: dict, *, deferred_targets: set[str], turn: int,
) -> tuple[list[dict], list[dict]]:
    """Reserve automatic dispatch for routine offers with low strategic commitment."""
    own = briefing.get("our_faction") or {}
    factions = {f["key"]: f for f in briefing.get("notable_factions") or []}
    strategy = memory.get("strategic_plan") or {}
    planned_wars = {
        move["target_faction_key"] for move in strategy.get("diplomacy_moves") or []
        if isinstance(move, dict) and move.get("intent") == "declare_war"
        and isinstance(move.get("target_faction_key"), str)
    }
    objective = strategy.get("objective") or {}
    if isinstance(objective, dict) and isinstance(objective.get("requires_war_with"), str):
        planned_wars.add(objective["requires_war_with"])
    attack_regions = {
        move["target_region_key"] for move in strategy.get("army_directives") or []
        if isinstance(move, dict) and move.get("role") == "attack" and isinstance(move.get("target_region_key"), str)
    }
    planned_wars.update(key for key, faction in factions.items()
                        if any(r.get("key") in attack_regions for r in faction.get("nearby_regions") or []))
    pending_targets = deferred_targets | {
        offer["proposer"] for offer in briefing.get("incoming_offers") or []
        if isinstance(offer, dict) and isinstance(offer.get("proposer"), str)
    }
    selected, deferred = [], []
    targeted = set()
    for order in orders[:12]:
        if not isinstance(order, dict) or order.get("type") not in (None, "propose_deal"):
            continue
        target, actions = order.get("target_faction_key"), order.get("actions")
        if not isinstance(target, str) or not isinstance(actions, list) or not actions or not all(
            isinstance(term, str) for term in actions
        ):
            continue
        candidate = {"type": "propose_deal", "target_faction_key": target, "actions": actions,
                     "offer_gold": order.get("offer_gold", 0), "demand_gold": order.get("demand_gold", 0)}
        if any(type(candidate[key]) is not int or candidate[key] < 0 for key in ("offer_gold", "demand_gold")):
            continue
        faction = factions.get(target) or {}
        term = actions[0]
        if term == "trade_agreement" and faction.get("can_trade") is False:
            continue
        refused = (memory.get("declined_deals") or {}).get(f"{target}:{term}") or {}
        recently_refused = isinstance(refused, dict) and type(refused.get("last_turn")) is int and turn - refused["last_turn"] < 3
        attitude = faction.get("attitude_tier")
        friendly = attitude in ("friendly", "trusted_ally") or (
            attitude not in ("unfriendly", "hostile", "bitter_enemy")
            and bool({"non_aggression_pact", "defensive_alliance", "military_alliance"} & set(faction.get("treaties_with_us") or []))
        )
        if (len(actions) != 1 or term not in ROUTINE_DEALS or candidate["offer_gold"] or candidate["demand_gold"]
                or target in pending_targets or target in targeted or target in planned_wars
                or target in (own.get("at_war_with") or []) or faction.get("relation") == "at_war"
                or not faction or recently_refused or (term == "military_access" and not friendly)
                or len(selected) >= MAX_EARLY_DEALS):
            deferred.append(candidate)
            continue
        selected.append(candidate)
        targeted.add(target)
    return selected, deferred
