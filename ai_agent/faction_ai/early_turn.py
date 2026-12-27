"""Prompts of an early drafted turn (plan_ahead "early") and the split of its orders into economy and armies.

Buildings and diplomacy are sent as drafted. Army orders are checked again at the faction's own turn, with the military part
of the briefing. Pure functions: no game, disk or model access.
"""

from __future__ import annotations

import json
from typing import Any

from . import config, planner, prompt_format

_COMPACT_JSON: dict[str, Any] = {"ensure_ascii": True, "separators": (",", ":")}

ECONOMY_ORDERS = ("construct_building", "repair_building", "dismantle_building", "propose_deal", "offer_peace")
# Follow-ups that only concern the economy. Their results are remembered for the next draft.
ECONOMY_TRIGGERS = frozenset({"build_or_repair_retry", "deal_followup"})


# Rules that depend on the campaign state (planner._situational_turn_rules).
_ECONOMY_SITUATIONS = (
    "- Damaged buildings", "- Homeless survival", "- Unstable / threatened", "- Large treasury", "- Full-slot military",
    "IMPERIAL HYBRID MODE",
)

_CITY_ECONOMY = (
    "build_options", "repair_options", "slots", "sanitation", "squalor", "wealth", "town_wealth_growth",
)
_FACTION_ECONOMY = (
    "verified_trade_partners", "trade_eligibility_status", "trade_value", "tax_level", "treasury_change_last_turn",
    "trading_with", "redevelop_for_military_hint",
)


def _rule_lines() -> list[str]:
    text = planner.RESPONSE_FORMAT_INSTRUCTIONS
    return [line for line in text[text.index("\nRules:"):].splitlines() if line.startswith("- ")]


def _army_order_examples() -> list[str]:
    text = planner.RESPONSE_FORMAT_INSTRUCTIONS
    rows = [line.strip().rstrip(",") for line in text.splitlines() if line.strip().startswith('{"type":')]
    return [row for row in rows if json.loads(row)["type"] not in ECONOMY_ORDERS]


def _military_view(briefing: dict[str, Any], gold: int) -> dict[str, Any]:
    own = briefing.get("our_faction") or {}
    our = {k: v for k, v in own.items() if k not in _FACTION_ECONOMY}
    our["treasury"] = gold
    our["regions"] = [{k: v for k, v in r.items() if k not in _CITY_ECONOMY} for r in own.get("regions") or []]
    if isinstance(our.get("force_management"), dict):
        our["force_management"] = {**our["force_management"], "treasury": gold}
    if isinstance(our.get("interior_summary"), dict):
        our["interior_summary"] = {
            k: v for k, v in our["interior_summary"].items()
            if k not in ("top_interior_upgrades", "native_ai_handles_routine_builds")
        }
    # New letters have their own section. Offers are answered in the next turn's diplomacy.
    return {
        **{k: v for k, v in briefing.items()
           if k not in ("incoming_offers", "diplomatic_court_chat", "diplomatic_inbox")},
        "our_faction": our,
    }


def new_letters(before: dict[str, Any], now: dict[str, Any]) -> list[dict[str, Any]]:
    """Letters in the briefing `now` that the briefing `before` did not have."""
    known = {
        (m.get("sender"), m.get("text")) for key in ("diplomatic_court_chat", "diplomatic_inbox") for m in before.get(key) or []
    }
    found = []
    for key in ("diplomatic_court_chat", "diplomatic_inbox"):
        for letter in now.get(key) or []:
            mark = (letter.get("sender"), letter.get("text"))
            if mark not in known:
                known.add(mark)
                found.append({k: letter[k] for k in ("sender", "recipient", "text") if letter.get(k)})
    return found


EARLY_DRAFT_NOTE = """=== THIS IS AN EARLY DRAFT ===
Other factions act before your turn starts, so plan your whole turn now from what you see. Nothing is sent to the game yet.
- Buildings, repairs, diplomacy and letters are final: they are sent when your turn starts, and any that are impossible by then are skipped.
- Army orders (including recruitment, new armies and declarations of war) can still be changed: when your turn starts you see what changed."""


def build_answers_prompt(answers: list[dict[str, Any]]) -> str:
    """Other courts answered the letters of an early draft: the drafting session reads them before its turn starts."""
    return "\n".join([
        "=== ANSWERS TO THE LETTERS OF YOUR DRAFT ===",
        "Your turn has not started and nothing of your draft has been sent to the game. The map is still the one you planned on; "
        "you will see what changed when your turn starts. Check only whether these answers call for a change.",
        'If your draft still fits, return {"keep_draft":true}. Otherwise return only your changes in the usual JSON shape:',
        "- `orders`: new or replacement orders of any kind. A new order for an army replaces its drafted orders; its drafted "
        "recruits stay unless you order other recruits for it or cancel the army. For a building slot and for diplomacy with one "
        "faction a new order replaces everything.",
        "- `cancel`: army cqis, region keys (building and raise_army orders there) or faction keys (diplomacy) whose drafted "
        "orders should not be sent.",
        "- Drafted orders you do not mention stay as they are.",
        "Include `thought_summary` or `memory_update` only if they change. Write another letter only if an order depends on the answer.",
        "", json.dumps([{k: a[k] for k in ("sender", "text") if a.get(k)} for a in answers], **_COMPACT_JSON),
    ])


def build_army_review_prompt(
    changes: dict[str, Any], *, invalid: list[dict[str, Any]], idle: list[dict[str, Any]], gold: int,
    skipped: list[dict[str, Any]], letters: list[dict[str, Any]],
    gold_is_estimate: bool = False,
) -> str:
    """The faction's turn has started: show the drafting session what changed and let it correct its army orders."""
    def section(title: str, value: Any) -> list[str]:
        return ["", f"=== {title} ===", json.dumps(value, **_COMPACT_JSON)] if value else []

    return "\n".join([
        "=== YOUR TURN HAS STARTED: CHECK YOUR ARMY ORDERS ===",
        "Your drafted buildings and diplomacy are settled for this turn. Your drafted army orders have not been sent yet, and "
        "you can still change them. The changes below use the field names of the briefing. In lists, `new` entries are newly "
        "listed, `gone` are no longer listed, and `changed` shows only fields with a new value (null = no longer set). "
        "Anything not shown is as it was, apart from small drift. The map was not redrawn: use coordinates.",
        "This step takes army orders only: movement, attacks, sieges, stances, recruitment, new or disbanded armies, "
        "`declare_war` and `break_treaty`.",
        'If the drafted army orders still fit, return {"keep_draft":true}. Otherwise return only your changes in the usual JSON shape:',
        "- `orders`: new or replacement army orders. A new order for an army replaces its drafted orders; its drafted recruits "
        "stay unless you order other recruits for it or cancel the army.",
        "- `cancel`: army cqis, region keys (`raise_army` there) or faction keys (war declarations) whose drafted orders should not be sent.",
        "- Drafted army orders you do not mention are sent as they are.",
        "Include `thought_summary` or `memory_update` only if they change. Write a letter only if an army order depends on the answer.",
        f"Gold left for recruitment and new armies after the drafted buildings and deals: {gold}."
        + (" The treasury is not final yet and can still move by several thousand either way; orders that turn out too "
           "expensive are skipped." if gold_is_estimate else ""),
        *section("DRAFTED ARMY ORDERS THAT ARE NOT POSSIBLE NOW (dropped unless you replace them)", invalid),
        *section("ARMIES THAT CAN MOVE BUT HAVE NO DRAFTED ORDER", idle),
        *section("SKIPPED FROM YOUR DRAFT, NOT POSSIBLE NOW (you can decide these again next turn)", skipped),
        *section("NEW LETTERS", letters),
        *([prompt_format.CHANGES_NOTE] if config.COMPACT_PROMPT_TEXT and changes else []),
        *section("CHANGES SINCE YOUR DRAFT", changes),
    ])


def build_late_changes_prompt(
    changes: dict[str, Any], *, invalid: list[dict[str, Any]], gold: int, letters: list[dict[str, Any]],
) -> str:
    """Something changed in the few seconds while the model checked its army orders."""
    def section(title: str, value: Any) -> list[str]:
        return ["", f"=== {title} ===", json.dumps(value, **_COMPACT_JSON)] if value else []

    return "\n".join([
        "=== CHANGED WHILE YOU CHECKED YOUR ARMY ORDERS ===",
        "Your corrected army orders have not been sent yet. Only the facts below are new since your check; the field names and "
        "the answer format are the same.",
        'If your army orders still fit, return {"keep_draft":true}. Otherwise return only the army orders that change (`orders`, `cancel`).',
        f"Gold left for recruitment and new armies: {gold}.",
        *section("ARMY ORDERS THAT ARE NOT POSSIBLE NOW (dropped unless you replace them)", invalid),
        *section("NEW LETTERS", letters),
        *([prompt_format.CHANGES_NOTE] if config.COMPACT_PROMPT_TEXT and changes else []),
        *section("NEW CHANGES", changes),
    ])


def part_orders(orders: Any, *, economy: bool) -> list[dict[str, Any]]:
    """Only the economy orders or only the army orders."""
    return [o for o in orders or [] if isinstance(o, dict) and (o.get("type") in ECONOMY_ORDERS) is economy]


def spent_gold(orders: list[dict[str, Any]], briefing: dict[str, Any]) -> int:
    """Gold that these economy orders use, from the prices in the briefing."""
    own = briefing.get("our_faction") or {}
    prices: dict[tuple[Any, ...], int] = {}
    for region in own.get("regions") or []:
        for option in region.get("build_options") or []:
            prices["build", region.get("key"), option.get("slot_index"), option.get("building_key")] = int(option.get("cost") or 0)
        for option in region.get("repair_options") or []:
            prices["repair", region.get("key"), option.get("slot_index"), None] = int(option.get("estimated_cost") or 0)
    for option in (own.get("interior_summary") or {}).get("top_interior_upgrades") or []:
        prices.setdefault(("build", option.get("region_key"), option.get("slot_index"), option.get("building_key")),
                          int(option.get("cost") or 0))
    total = 0
    for order in orders:
        kind = order.get("type")
        if kind == "construct_building":
            total += prices.get(("build", order.get("region_key"), order.get("slot_index"), order.get("building_key")), 0)
        elif kind == "repair_building":
            total += prices.get(("repair", order.get("region_key"), order.get("slot_index"), None), 0)
        elif kind == "propose_deal" and isinstance(order.get("offer_gold"), int):
            total += order["offer_gold"]
    return total


def join_parts(economy: dict[str, Any], economy_orders: list[dict[str, Any]], military: dict[str, Any]) -> dict[str, Any]:
    """One plan for the normal order pipeline: economy first, so that armies only use the gold it left."""
    memory = {**(economy.get("memory_update") or {}), **(military.get("memory_update") or {})}
    return {
        **military,
        **({"memory_update": memory} if memory else {}),
        "orders": economy_orders + part_orders(military.get("orders"), economy=False),
        **({"diplomacy_policy": economy["diplomacy_policy"]} if isinstance(economy.get("diplomacy_policy"), dict) else {}),
    }
