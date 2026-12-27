"""Draft a faction's turn early, then let the same model session review it when the turn really starts.

The draft is written while other factions still move. At the faction's own hold, Python lists everything
that differs between the prompt the draft was written from and the prompt it would get now. The model either
keeps the draft or returns only what it wants to change. Nothing reaches the game before that review.

Pure functions: no game, disk or model access.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from . import config, prompt_format

_COMPACT_JSON: dict[str, Any] = {"ensure_ascii": True, "separators": (",", ":")}
_ID_FIELDS = ("cqi", "key")
# Stances the engine ends at the faction's next turn start (movement is refilled as well).
_ENDS_AT_TURN_START = ("DEFAULT", "MUSTER")
_MARCHES = frozenset({"move_army", "enter_settlement", "attack_settlement", "attack_army", "rally_with", "stage_near_settlement"})


def project_turn_start(briefing: dict[str, Any], *, native_spend_share: float = 0.0) -> None:
    """Adjust an early briefing to the state the faction will find on its turn (movement, MUSTER, treasury)."""
    own = briefing.get("our_faction")
    if not isinstance(own, dict):
        return
    besieged = {r.get("key") for r in own.get("regions") or [] if isinstance(r, dict) and r.get("under_siege")}
    for army in own.get("armies") or []:
        if not isinstance(army, dict) or army.get("stance") not in _ENDS_AT_TURN_START or army.get("is_besieging"):
            continue
        if army.get("in_settlement") and (army.get("region_key") or army.get("region")) in besieged:
            continue
        army["stance"] = "DEFAULT"
        army["movement_remaining_pct"] = 100
        army["can_move"] = True
        army.pop("can_restore_move_via_default", None)
    treasury = own.get("treasury")
    if isinstance(treasury, (int, float)) and treasury > 0 and 0.0 < native_spend_share < 1.0:
        own["treasury"] = int(treasury * (1.0 - native_spend_share))
        if isinstance(own.get("force_management"), dict) and "treasury" in own["force_management"]:
            own["force_management"] = {**own["force_management"], "treasury": own["treasury"]}


def leave_muster_first(orders: list[dict[str, Any]], briefing: dict[str, Any]) -> list[dict[str, Any]]:
    """Add `set_stance` DEFAULT before drafted marches of armies that start the turn in MUSTER after all.

    The draft was told that MUSTER is over by then (`project_turn_start`), but Attila's own AI can muster the army again.
    """
    mustering = {
        a.get("cqi") for a in (briefing.get("our_faction") or {}).get("armies") or []
        if isinstance(a, dict) and a.get("stance") == "MUSTER" and a.get("can_restore_move_via_default")
    }
    marching = {o.get("cqi") for o in orders if o.get("type") in _MARCHES}
    has_stance = {o.get("cqi") for o in orders if o.get("type") == "set_stance"}
    todo = (mustering & marching) - has_stance
    out: list[dict[str, Any]] = []
    for order in orders:
        if order.get("cqi") in todo:
            todo.discard(order["cqi"])
            out.append({"type": "set_stance", "cqi": order["cqi"], "stance": "DEFAULT"})
        out.append(order)
    return out


# Left out of a review: derived from other fields, or never a reason to change a drafted order.
_DRIFT_FIELDS = frozenset({
    "rank", "dist", "dir", "reinf", "distant", "milestones", "recent_events", "top_interior_upgrades",
    "recruit_options", "build_options", "upkeep", "army_value", "avg_unit_cost", "role_summary", "role", "tiers",
    "potential_reinforcements", "treasury_change_last_turn", "wealth", "power_rank", "total_army_upkeep", "trade_value",
    "tax_level", "gravitas", "force_management", "rally_opportunities", "squalor", "slots",
})
_SIZE_FIELDS = frozenset({
    "men", "val", "hp", "avg_strength_pct", "treasury", "income", "expenses", "net_income", "upkeep_cost",
})


def _unit_counts(units: list[Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for unit in units:
        if isinstance(unit, dict):
            counts[str(unit.get("key"))] = counts.get(str(unit.get("key")), 0) + int(unit.get("count") or 1)
    return counts


def _close(a: float, b: float, share: float = 0.1) -> bool:
    return abs(a - b) <= share * max(abs(a), abs(b))


def is_drift(field: str, old: Any, new: Any) -> bool:
    """True for a change too small, or too far from any order, to be worth the model's time."""
    if field in _DRIFT_FIELDS:
        return True
    if field in _SIZE_FIELDS and all(isinstance(v, (int, float)) for v in (old, new)):
        return _close(old, new)
    if field == "units" and isinstance(old, list) and isinstance(new, list):
        return _unit_counts(old) == _unit_counts(new)
    if isinstance(old, str) and isinstance(new, str):
        if field == "att":  # "-131(bitter_enemy)": the tier counts
            return old.partition("(")[2] == new.partition("(")[2]
        if field == "gar":  # "7u/443m@92.3%"
            a, b = ([float(n) for n in re.findall(r"[\d.]+", v)[:2]] for v in (old, new))
            return a[:1] == b[:1] and len(a) == len(b) and all(_close(x, y) for x, y in zip(a, b))
        if field == "odds":  # "cqi38:1.57x(FAVORABLE)|1t_relief=9u@27.3t(hold=0.81x)|...": verdict, own ratio, hold ratio
            if re.findall(r"\([A-Z_]+\)", old) != re.findall(r"\([A-Z_]+\)", new):
                return False
            a, b = ([float(n) for n in re.findall(r"(?:^|\|)(?:cqi\d+:|1t_relief=.*?hold=)([\d.]+)x", v)] for v in (old, new))
            return len(a) == len(b) and all(_close(x, y, 0.2) for x, y in zip(a, b))
    return False


def _identity(items: list[Any]) -> str | None:
    """Field that names every entry of a list of records, or None when the list has no such field."""
    for field in _ID_FIELDS:
        ids = [item.get(field) if isinstance(item, dict) else None for item in items]
        if None not in ids and len(set(map(str, ids))) == len(ids):
            return field
    return None


def _diff_records(old: list[Any], new: list[Any], field: str, ignore: Callable[[str, Any, Any], bool] | None) -> dict[str, Any]:
    before, after = {i[field]: i for i in old}, {i[field]: i for i in new}
    changed = []
    for key, item in after.items():
        if key in before and (delta := diff_view(before[key], item, ignore)):
            changed.append({field: key, **({"name": item["name"]} if item.get("name") else {}), **delta})
    out = {
        "new": [item for key, item in after.items() if key not in before],
        "gone": [key for key in before if key not in after],
        "changed": changed,
    }
    return {k: v for k, v in out.items() if v}


def diff_view(
    old: dict[str, Any], new: dict[str, Any], ignore: Callable[[str, Any, Any], bool] | None = None,
) -> dict[str, Any]:
    """Fields of `new` that differ from `old`; a field that disappeared is null. `ignore` skips unimportant changes."""
    out: dict[str, Any] = {}
    for key in [*new, *(k for k in old if k not in new)]:
        a, b = old.get(key), new.get(key)
        if a == b or (ignore is not None and ignore(key, a, b)):
            continue
        if isinstance(a, dict) and isinstance(b, dict):
            nested: Any = diff_view(a, b, ignore)
        elif isinstance(a, list) and isinstance(b, list) and a and b and (field := _identity(a)) and _identity(b) == field:
            nested = _diff_records(a, b, field, ignore)
        elif isinstance(a, list) and isinstance(b, list) and all(isinstance(i, str) for i in a + b) \
                and len(set(a)) == len(a) and len(set(b)) == len(b):
            nested = {k: v for k, v in (("new", [i for i in b if i not in a]), ("gone", [i for i in a if i not in b])) if v}
        else:
            nested = b
        if nested != {}:
            out[key] = nested
    return out


def changed_holdings(draft_briefing: dict[str, Any], live_briefing: dict[str, Any]) -> dict[str, list[Any]]:
    """Own cities and armies really lost or gained (a view can also stop listing a quiet city)."""
    def ids(briefing: dict[str, Any], kind: str, field: str) -> set[Any]:
        rows = (briefing.get("our_faction") or {}).get(kind) or []
        return {r[field] for r in rows if isinstance(r, dict) and r.get(field) is not None}

    out: dict[str, list[Any]] = {}
    for kind, field, label in (("regions", "key", "cities"), ("armies", "cqi", "armies")):
        before, after = ids(draft_briefing, kind, field), ids(live_briefing, kind, field)
        for name, values in ((f"{label}_lost", before - after), (f"{label}_gained", after - before)):
            if values:
                out[name] = sorted(values)
    return out


def idle_armies(orders: list[dict[str, Any]], briefing: dict[str, Any]) -> list[dict[str, Any]]:
    """Own armies that could move but that no order mentions."""
    ordered = [o.get("cqi") for o in orders]
    for order in orders:  # model output: `support_cqis` can be anything
        ordered += order["support_cqis"] if isinstance(order.get("support_cqis"), list) else []
    return [
        {"cqi": a.get("cqi"), "name": a.get("name")} for a in (briefing.get("our_faction") or {}).get("armies") or []
        if isinstance(a, dict) and a.get("can_move") is True and a.get("cqi") not in ordered
    ]


def build_review_prompt(
    changes: dict[str, Any], invalid_orders: list[dict[str, Any]], idle: list[dict[str, Any]] | None = None,
) -> str:
    """Prompt for the session that wrote the draft: what changed, and how to keep or change the draft."""
    lines = [
        "=== YOUR TURN HAS STARTED: REVIEW YOUR DRAFT ===",
        "You planned this turn a little early, while other factions were still moving. None of your orders has been "
        "sent yet. What differs from the briefing you last saw is below, with the same field names. "
        "In lists, `new` entries are newly listed, `gone` are no longer listed, `changed` shows only the fields with a "
        "new value (null = no longer set). Anything not shown is as it was, apart from small drift (attitude within its "
        "tier, a few men, slightly different odds). The map was not redrawn: use coordinates. Only the changes need "
        "thought: check which of them affect a drafted order or call for a new one, and leave the rest of the draft alone.",
        "If the draft still fits, return {\"keep_draft\":true}. Otherwise return only your changes in the usual JSON shape:",
        "- `orders`: new or replacement orders. A new order for an army replaces its draft orders; its drafted "
        "recruits stay unless you order other recruits for it or cancel the army. For a building slot and for diplomacy "
        "with one faction a new order replaces everything.",
        "- `cancel`: army cqis, region keys (building and raise_army orders there) or faction keys (diplomacy) whose "
        "draft orders should not be sent.",
        "- Draft orders you do not mention are sent as they are. Add \"new_plan\":true if `orders` replaces the whole draft.",
        "Include `thought_summary`, `memory_update` or `diplomatic_messages` only if they change.",
    ]
    if invalid_orders:
        lines += ["", "=== DRAFT ORDERS THAT ARE NOT POSSIBLE NOW (dropped unless you replace them) ===",
                  json.dumps(invalid_orders, **_COMPACT_JSON)]
    if idle:
        lines += ["", "=== ARMIES THAT CAN MOVE BUT HAVE NO DRAFT ORDER ===", json.dumps(idle, **_COMPACT_JSON)]
    if config.COMPACT_PROMPT_TEXT and changes:
        lines.append(prompt_format.CHANGES_NOTE)
    lines += ["", "=== CHANGES SINCE YOUR DRAFT ===", json.dumps(changes, **_COMPACT_JSON)]
    return "\n".join(lines)


def _subject(order: dict[str, Any]) -> tuple[Any, ...] | None:
    """What an order is about: one army, one building slot, one recruitment city or one foreign faction."""
    if order.get("cqi") is not None:
        return ("army", str(order["cqi"]))
    if order.get("slot_index") is not None:
        return ("slot", str(order.get("region_key")), str(order["slot_index"]))
    if order.get("type") == "raise_army":
        return ("raise", str(order.get("region_key")))
    if order.get("target_faction_key"):
        return ("faction", str(order["target_faction_key"]))
    return None


def apply_review(draft: dict[str, Any], review: dict[str, Any]) -> dict[str, Any]:
    """Combine a draft plan with the model's review of it.

    Drafted recruits survive a new move, attack or stance of their army: models change the march and expect to keep them.
    """
    changes = [o for o in review.get("orders") or [] if isinstance(o, dict)]
    drafted = [o for o in draft.get("orders") or [] if isinstance(o, dict)]
    recruits: list[dict[str, Any]] = []
    if review.get("new_plan") is True and changes:
        kept: list[dict[str, Any]] = []
    else:
        cancel = {str(c) for c in review.get("cancel") or [] if isinstance(c, (int, str))} \
            if isinstance(review.get("cancel"), list) else set()
        replaced = {_subject(o) for o in changes} - {None}
        kept = [
            o for o in drafted
            if (subject := _subject(o)) not in replaced and not (subject and str(subject[1]) in cancel)
        ]
        recruiting = {_subject(o) for o in changes if o.get("type") == "recruit_unit"}
        recruits = [
            o for o in drafted
            if o.get("type") == "recruit_unit" and (subject := _subject(o)) in replaced
            and subject not in recruiting and str(subject[1]) not in cancel
        ]
    memory = {**(draft.get("memory_update") or {}), **(review.get("memory_update") or {})}
    out = {
        **draft,
        "orders": kept + changes + recruits,  # recruits last: they run after the new march or attack
        "thought_summary": review.get("thought_summary") or draft.get("thought_summary"),
        "diplomacy_policy": review.get("diplomacy_policy") or draft.get("diplomacy_policy"),
        "diplomatic_messages": review["diplomatic_messages"] if isinstance(review.get("diplomatic_messages"), list)
        else draft.get("diplomatic_messages") or [],
        "draft_review": {"drafted": len(drafted), "kept": len(kept) + len(recruits), "changed": len(changes)},
    }
    if memory:
        out["memory_update"] = memory
    return out
