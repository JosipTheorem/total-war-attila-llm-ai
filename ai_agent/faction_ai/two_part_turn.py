"""Play one turn in two parts with one model session.

Part 1 (economy and diplomacy) is planned while other factions still move, because those decisions rarely go out of
date. Its orders are sent when the faction's turn starts; the ones that are impossible by then are skipped.
Part 2 (armies) is planned at the faction's own turn from a fresh military report.

Each part has its own prompt with only the rules, order types and facts it needs. Pure functions: no game, disk or
model access.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from . import config, planner, prompt_format
from .plan_ahead import diff_view

_COMPACT_JSON: dict[str, Any] = {"ensure_ascii": True, "separators": (",", ":")}

ECONOMY_ORDERS = ("construct_building", "repair_building", "dismantle_building", "propose_deal", "offer_peace")
# Follow-ups that only concern part 1. Their results are remembered and used in the next turn's part 1.
ECONOMY_TRIGGERS = frozenset({"build_or_repair_retry", "deal_followup"})

# Rules of planner._order_schema_text, by the words they start with.
_SHARED_RULES = ("- Copy `cqi`", "- Compact fields", "- Memory & strategy", "- Ruler & faction identity")
_ECONOMY_RULES = ("- Economy & spending", "- Diplomacy & attitude")
# Everything else is about armies.

# Rules that depend on the campaign state (planner._situational_turn_rules).
_ECONOMY_SITUATIONS = (
    "- Damaged buildings", "- Homeless survival", "- Unstable / threatened", "- Large treasury", "- Full-slot military",
    "IMPERIAL HYBRID MODE",
)
_NOT_ARMY_SITUATIONS = ("- Damaged buildings", "- Full-slot military")

_ARMY_DETAILS = ("units", "recruit_options", "role_summary", "avg_unit_cost", "army_value")
_CITY_ECONOMY = (
    "build_options", "repair_options", "slots", "sanitation", "squalor", "wealth", "town_wealth_growth",
)
_FACTION_ECONOMY = (
    "verified_trade_partners", "trade_eligibility_status", "trade_value", "tax_level", "treasury_change_last_turn",
    "trading_with", "redevelop_for_military_hint",
)


@dataclass(frozen=True)
class TurnFacts:
    """What the normal turn prompt tells the model, as separate pieces."""

    turn: Any
    briefing: dict[str, Any]
    memory: dict[str, Any]
    ruler: str = ""
    rules: list[str] = field(default_factory=list)
    ascii_map: str = ""
    recipients: list[str] = field(default_factory=list)


def turn_facts(memory: dict[str, Any], briefing: dict[str, Any], chat_recipients: set[str] | None) -> TurnFacts:
    facts, ascii_map = planner._prepare_briefing_for_prompt(briefing)
    hybrid = (facts.get("our_faction") or {}).get("imperial_mode") == "hybrid"
    return TurnFacts(
        turn=briefing.get("turn"),
        briefing=json.loads(json.dumps(facts, default=str)),
        memory=json.loads(json.dumps(planner._prepare_memory_for_turn_prompt(memory, briefing), default=str)),
        ruler=planner.format_leader_profile_block(briefing),
        rules=planner._situational_turn_rules(briefing, is_hybrid=hybrid),
        ascii_map=ascii_map,
        recipients=sorted(chat_recipients or ()),
    )


def _rule_lines() -> list[str]:
    text = planner.RESPONSE_FORMAT_INSTRUCTIONS
    return [line for line in text[text.index("\nRules:"):].splitlines() if line.startswith("- ")]


def _army_order_examples() -> list[str]:
    text = planner.RESPONSE_FORMAT_INSTRUCTIONS
    rows = [line.strip().rstrip(",") for line in text.splitlines() if line.strip().startswith('{"type":')]
    return [row for row in rows if json.loads(row)["type"] not in ECONOMY_ORDERS]


def build_system_prompt(personality: str, *, max_steps: int) -> str:
    """Role, personality and how the two parts work. The same for every turn."""
    follow_ups = max(0, max_steps - 1)
    return "\n".join([
        planner.BASE_SYSTEM_ROLE, "", (personality or "").strip(), "",
        "=== HOW YOUR TURN WORKS ===",
        "You play every turn in two parts, in this same conversation. Each message says which part it is, which orders "
        "it takes and how they are written.",
        "- Part 1, economy and diplomacy: comes while other factions are still moving. It takes buildings, repairs, "
        "demolition, treaties, peace offers and letters. The orders are sent when your turn starts. An order that has "
        "become impossible by then is skipped, and you can decide it again next turn.",
        "- Part 2, armies: comes when your turn starts, with a fresh military report. It takes everything about armies: "
        "movement, battles, sieges, stances, recruitment, new armies and declarations of war"
        + (f". Up to {follow_ups} short follow-ups can come after battles or failed orders." if follow_ups else "."),
        "", "Rules for both parts:",
        *[line for line in _rule_lines() if line.startswith(_SHARED_RULES)],
    ])


def _economy_rules() -> list[str]:
    rules = [line for line in _rule_lines() if line.startswith(_ECONOMY_RULES)]
    swaps = (
        ("each turn on buildings and armies instead of", "each turn on buildings instead of"),
        (", and always check a target's `allies`, `vassals` (puppet states), and `overlord` before `declare_war` so you "
         "do not blunder into an unwinnable multi-faction coalition!", "."),
        ("`offer_peace` only on `at_war_with`; `declare_war` only outside `at_war_with`.", "`offer_peace` only on `at_war_with`."),
        (" `break_treaty` cancels `non_aggression_pact`/`defensive_alliance`/`military_alliance`/`alliance` "
         "(`trade_agreement`/`military_access` auto-break on `declare_war`).", ""),
    )
    return [_swap(line, swaps) for line in rules]


def _swap(text: str, swaps: tuple[tuple[str, str], ...]) -> str:
    for old, new in swaps:
        text = text.replace(old, new)
    return text


def _economy_view(briefing: dict[str, Any], gold: int) -> dict[str, Any]:
    """The whole briefing with armies in short form: where they are and how strong, not each unit."""
    own = briefing.get("our_faction") or {}
    armies = [{k: v for k, v in a.items() if k not in _ARMY_DETAILS} for a in own.get("armies") or []]
    our = {k: v for k, v in own.items() if k not in ("force_management", "rally_opportunities")}
    our.update(treasury=gold, armies=armies)
    return {
        **{k: v for k, v in briefing.items() if k not in ("directed_movement", "ongoing_marches", "split_tactical_mode")},
        "our_faction": our,
    }


def build_economy_prompt(facts: TurnFacts, *, gold: int, gold_share: float) -> str:
    """Part 1. `gold` is what this part may spend; the rest of the treasury stays for armies."""
    situations = [
        _swap(line, (
            (" on `build_options`, recruitment, or armies rather", " on `build_options` rather"),
            ("via public-order builds/repairs or garrisoning, defeat `rebel_army_present`, and weigh `threatened` border "
             "cities (enemy force nearby) when positioning armies or `raise_army`.",
             "via public-order builds/repairs. Armies are handled in part 2."),
            ("Focus YOUR orders on crisis/border cities shown below, consolidating small scattered stacks into 16–20 unit "
             "field armies, active wars, and diplomacy.",
             "Focus on the cities shown below and on diplomacy."),
        ))
        for line in facts.rules
        if line.startswith(_ECONOMY_SITUATIONS) and not (line.startswith("- Large treasury") and gold < 15000)
    ]
    letters = (
        f"- `diplomatic_messages` (optional): letters to {', '.join(facts.recipients)}. Speak in character. Write only when "
        "you propose something new, coordinate or bluff about war, make demands or react to a real change. Rulers can "
        "answer before part 2, so this is also the moment to ask an ally for military help. Only game orders or accepted "
        "Attila offers change treaties or gold (Attila diplomacy cannot transfer settlements)."
    )
    return "\n".join([
        *([facts.ruler, ""] if facts.ruler else []),
        f"=== TURN {facts.turn}, PART 1 OF 2: ECONOMY AND DIPLOMACY ===",
        "Other factions are still moving. Decide your buildings, repairs, demolition, treaties, peace offers and letters now. "
        "Armies and wars are shown as background: they tell you which cities to strengthen and whom you need as a friend. "
        "Do not plan army orders yet; positions will be reported again in part 2.",
        "", "Return ONLY one valid JSON object matching this shape:",
        "{",
        '  "thought_summary": "1-2 short sentences on the economy and diplomacy of this turn.",',
        '  "orders": [',
        '    {"type":"construct_building","region_key":"r","slot_index":2,"building_key":"b"},',
        '    {"type":"repair_building","region_key":"r","slot_index":2},',
        '    {"type":"dismantle_building","region_key":"r","slot_index":2},',
        '    {"type":"offer_peace","target_faction_key":"f"},',
        '    {"type":"propose_deal","target_faction_key":"f","actions":["non_aggression_pact","trade_agreement"]'
        + ("}" if config.COMPACT_PROMPT_TEXT else ',"offer_gold":0,"demand_gold":0}'),
        "  ],",
        '  "diplomacy_policy": {"auto_accept": ["trade_agreement"], "auto_reject": ["military_access"]},',
        '  "memory_update": {"diplomatic_note": "Optional: a new understanding or promise worth remembering"}'
        + (',\n  "diplomatic_messages": [{"recipient":"f","text":"..."}]' if facts.recipients else ""),
        "}",
        "", "Rules for this part:",
        f"- Gold: `treasury` is what you can spend in this part, {round(gold_share * 100)}% of what you have. The rest is kept "
        "for armies in part 2. Orders are paid in the order you list them until this gold runs out, so put the most "
        "important first. Buildings listed after that point are built only if your armies leave gold unspent.",
        *_economy_rules(),
        "- Trade is checked again when your turn starts. While `trade_eligibility_status` is missing you can still propose a "
        "`trade_agreement`; it is sent only if the game allows it then.",
        *([letters] if facts.recipients else []),
        *(["", "=== SITUATION RULES THIS TURN ===", *situations] if situations else []),
        "", "=== YOUR MEMORY FROM PREVIOUS TURNS ===", json.dumps(facts.memory, **_COMPACT_JSON),
        "", f"=== TURN {facts.turn} BRIEFING ===", json.dumps(planner._shorten(_economy_view(facts.briefing, gold), "")[0], **_COMPACT_JSON),
    ])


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
           if k not in ("split_tactical_mode", "incoming_offers", "diplomatic_court_chat", "diplomatic_inbox")},
        "our_faction": our,
    }


def new_letters(before: dict[str, Any], now: dict[str, Any]) -> list[dict[str, Any]]:
    """Letters in the briefing of part 2 that the briefing of part 1 did not have."""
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


def build_military_prompt(
    facts: TurnFacts, *, gold: int, sent: list[dict[str, Any]], skipped: list[dict[str, Any]],
    part_one: TurnFacts | None, waiting: list[dict[str, Any]] | None = None,
) -> str:
    """Part 2. Without `part_one` (a new session that never saw part 1) the whole memory is included."""
    situations = [
        _swap(line, (
            ("on `build_options`, recruitment, or armies rather", "on recruitment or armies rather"),
            ("via public-order builds/repairs or garrisoning", "via garrisoning"),
            (", active wars, and diplomacy.", " and active wars."),
        ))
        for line in facts.rules
        if not line.startswith(_NOT_ARMY_SITUATIONS) and not (line.startswith("- Large treasury") and gold < 15000)
    ]
    rules = [line for line in _rule_lines() if not line.startswith(_SHARED_RULES + _ECONOMY_RULES)]
    letters = new_letters(part_one.briefing if part_one else {}, facts.briefing)
    done = {"sent": sent, "built_if_gold_is_left": waiting or [], "skipped": skipped}
    report, ascii_map = planner._shorten(_military_view(facts.briefing, gold), facts.ascii_map)
    memory_changes = diff_view(part_one.memory, facts.memory) if part_one else facts.memory
    return "\n".join([
        f"=== TURN {facts.turn}, PART 2 OF 2: ARMIES ===",
        "Your turn has started. The military report below is current and replaces what part 1 showed about armies, enemies "
        "and threatened cities. Buildings and diplomacy are settled for this turn; this part takes army orders and "
        "declarations of war only.",
        "", "Return ONLY one valid JSON object matching this shape:",
        "{",
        '  "thought_summary": "1-2 short sentences on this turn\'s plan.",',
        '  "orders": [',
        ",\n".join(f"    {row}" for row in _army_order_examples()),
        "  ],",
        '  "memory_update": {',
        '    "current_goal": "Short multi-turn goal",',
        '    "plan_notes": "Key reminders for next turn, for armies as well as economy and diplomacy",',
        '    "turn_note": "1-line summary of this turn, both parts",',
        '    "lessons": ["Optional max 8 short rules after major battles/repeated failures; omit if unchanged"]',
        "  }",
        "}",
        "", "Rules for this part:",
        "- Gold: `treasury` is what is left for recruitment and new armies after part 1. Keep an eye on `net_income` "
        "(`income` - `expenses`). Omitted booleans mean false.",
        *rules,
        "- War: `declare_war` only outside `at_war_with`. Check the target's `allies`, `vassals` and `overlord` first, so that "
        "you do not end up against a coalition you cannot beat. `break_treaty` cancels `non_aggression_pact`/"
        "`defensive_alliance`/`military_alliance`/`alliance`; `trade_agreement` and `military_access` end by themselves "
        "on `declare_war`.",
        *planner.DIRECTED_MOVEMENT_RULES.splitlines(),
        *([
            f"- `diplomatic_messages` (optional): letters to {', '.join(facts.recipients)} as [{{\"recipient\":\"f\",\"text\":\"...\"}}]. "
            "The game waits for the answer, so write one here only when an army order depends on it."
        ] if facts.recipients else []),
        *(["", "=== SITUATION RULES THIS TURN ===", *situations] if situations else []),
        "", "=== DONE IN PART 1 ===", json.dumps({k: v for k, v in done.items() if v or k == "sent"}, **_COMPACT_JSON),
        *(["", "=== NEW LETTERS ===", json.dumps(letters, **_COMPACT_JSON)] if letters else []),
        *(["", "=== CHANGES IN YOUR MEMORY SINCE PART 1 ===" if part_one else "=== YOUR MEMORY FROM PREVIOUS TURNS ===",
           json.dumps(memory_changes, **_COMPACT_JSON)] if memory_changes else []),
        "", f"=== TURN {facts.turn} MILITARY REPORT ===", json.dumps(report, **_COMPACT_JSON),
        *(["", "=== CAMPAIGN TERRAIN & TACTICAL MAP ===", ascii_map] if ascii_map else []),
    ])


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
    skipped: list[dict[str, Any]], letters: list[dict[str, Any]], left_out: list[str] | None = None,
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
        *(["", "Minor or far-away changes are left out for: " + ", ".join(left_out)] if left_out else []),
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
    """Only the orders that belong to one part."""
    return [o for o in orders or [] if isinstance(o, dict) and (o.get("type") in ECONOMY_ORDERS) is economy]


def spent_gold(orders: list[dict[str, Any]], briefing: dict[str, Any]) -> int:
    """Gold that these part 1 orders use, from the prices in the briefing."""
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
    """One plan for the normal order pipeline: part 1 first, so that armies only use the gold it left."""
    memory = {**(economy.get("memory_update") or {}), **(military.get("memory_update") or {})}
    return {
        **military,
        **({"memory_update": memory} if memory else {}),
        "orders": economy_orders + part_orders(military.get("orders"), economy=False),
        **({"diplomacy_policy": economy["diplomacy_policy"]} if isinstance(economy.get("diplomacy_policy"), dict) else {}),
    }
