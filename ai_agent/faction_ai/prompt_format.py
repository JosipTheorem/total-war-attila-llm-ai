"""Write the briefing for the model in fewer characters, without leaving out a fact.

This is the last step before a prompt is sent (config.COMPACT_PROMPT_TEXT). Everything else in the program, such as
order validation and the comparison of two briefings, keeps using the normal structured data.

Keys and numbers the model copies into orders stay as they are. A field this module does not know is kept: as it is in
JSON records, as `name=value` in text records. `campaign_data/live_test/read_compact_prompt.py` turns the text back
into the structured form.

Pure functions: no game, disk or model access. The input is never changed.
"""

from __future__ import annotations

import json
import re
from itertools import groupby
from typing import Any

DEFAULT_MAX_UNITS = 20
_ROLE_SHORT = {
    "cavalry": "cav", "inf_melee": "inf", "inf_ranged": "rng", "artillery": "art", "siege": "sge", "other": "oth",
}

# One line: early_turn.py and front_checks.py pick rules by line.
_BUILD_LEGEND = (
    '`build_options` "slot_index:u|s|n:building_key:cost g/turns t[/upk upkeep_cost]", u = upgrade of the building now in '
    "that slot, s = swaps it for another building of the same or lower level, n = new building in an empty slot. "
    '`repair_options` "slot_index:building_key@health%:cost g". '
    "`interior_summary.top_interior_upgrades` = more upgrades you can order, in quiet cities. "
)
LEGEND = (
    "- Compact fields (all values are exact; in orders use only the key, index or number): "
    '`slots` "slot_index:type:building_key[@health%]". '
    + _BUILD_LEGEND +
    '`units` "unit_indices:unit_key[@strength%]", `*` = commander (`cmd: true`). '
    '`recruit_options` "unit_key:cost g/turns t[/upk upkeep_cost][|muster][|instant]". '
    '`adjacent` "region_key" = yours, "region_key(name):owner" = foreign. '
    '`candidates` "candidate_index:cost g[:cqi]". '
    "`notable_factions`: `distant` and `f` = \"faction_key|relation|regions r|d=distance|dir|rk=power rank|att|trade "
    "(`can_trade`)|rel=religion|treaties|war=at war with (you are left out when the relation is at_war)|allies|vassals|overlord\"; "
    '`regs` = "region_key(name)@x,y|d=distance|adj = borders you|walled|port|gar=garrison units u/men m|besieged(fields of `siege`)"; '
    '`armies` = "cqi(name)@x,y|d=distance|in=region_key|units u/men m/val army value[@strength%]|stance|roles|flags"; '
    "`reinf` = who can reinforce it: army cqi or garrison `gar`, with (units@distance t). "
    "Not listed means: strength 100%, `max_units` 20, `town_wealth_growth` 0, stance `DEFAULT`."
)
# Attila's own AI builds: the briefing has no build or repair options.
LEGEND_NATIVE_CONSTRUCTION = LEGEND.replace(_BUILD_LEGEND, "")


def _num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _json(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _extras(row: dict[str, Any], known: tuple[str, ...]) -> list[str]:
    return [f"{k}={_json(v)}" for k, v in row.items() if k not in known]


# ---------- own cities and armies ----------

def _slot_buildings(slots: Any) -> dict[str, str]:
    """slot_index -> building key, from the "0:primary:key[@hp%]" texts."""
    found = {}
    for slot in slots if isinstance(slots, list) else []:
        parts = slot.split(":", 2) if isinstance(slot, str) else []
        if len(parts) == 3:
            found[parts[0]] = parts[2].split("@")[0]
    return found


_BUILD_KINDS = {"upgrade": "u", "swap": "s", "new_building": "n"}


def build_option(option: Any, buildings: dict[str, str] | None = None) -> Any:
    """`buildings` are the ones the model sees in `slots`; an upgrade of another building names it."""
    if not isinstance(option, dict) or option.get("kind") not in _BUILD_KINDS or not _num(option.get("cost")):
        return option
    slot, old = option.get("slot_index"), option.get("from_building")
    text = f"{slot}:{_BUILD_KINDS[option['kind']]}:{option.get('building_key')}:{option['cost']}g"
    if option.get("create_time") is not None:
        text += f"/{option['create_time']}t"
    if option.get("upkeep_cost"):
        text += f"/upk{option['upkeep_cost']}"
    if old and (buildings or {}).get(str(slot)) != old:
        text += f"|from={old}"
    known = ("kind", "slot_index", "building_key", "cost", "create_time", "upkeep_cost", "from_building")
    return "|".join([text, *_extras(option, known)])


def repair_option(option: Any) -> Any:
    if not isinstance(option, dict) or set(option) != {"slot_index", "building_key", "health_pct", "estimated_cost"}:
        return option
    return f"{option['slot_index']}:{option['building_key']}@{option['health_pct']}%:{option['estimated_cost']}g"


def recruit_option(option: Any) -> Any:
    if not isinstance(option, dict) or not option.get("unit_key") or not _num(option.get("cost")):
        return option
    text = f"{option['unit_key']}:{option['cost']}g"
    if option.get("create_time") is not None:
        text += f"/{option['create_time']}t"
    if option.get("upkeep_cost"):
        text += f"/upk{option['upkeep_cost']}"
    flags = [name for field, name in (("needs_muster", "muster"), ("instant", "instant")) if option.get(field)]
    known = ("unit_key", "cost", "create_time", "upkeep_cost", "needs_muster", "instant")
    return "|".join([text, *flags, *_extras(option, known)])


def unit_card(unit: Any) -> Any:
    if not isinstance(unit, dict) or not unit.get("key"):
        return unit
    indices = unit["indices"] if isinstance(unit.get("indices"), list) else [unit.get("idx")]
    if None in indices or unit.get("count", len(indices)) != len(indices):
        return unit
    text = ",".join(map(str, indices)) + ("*" if unit.get("cmd") else "") + f":{unit['key']}"
    if "pct" in unit and unit["pct"] != 100:
        text += f"@{'?' if unit['pct'] is None else unit['pct']}%"
    return "|".join([text, *_extras(unit, ("key", "indices", "idx", "count", "cmd", "pct"))])


def _role_text(roles: dict[str, Any]) -> str:
    return "/".join(f"{n}{_ROLE_SHORT.get(k, k)}" for k, n in roles.items() if n)


def own_army(army: Any, names: dict[str, str] | None = None) -> Any:
    if not isinstance(army, dict):
        return army
    out: dict[str, Any] = {}
    for key, value in army.items():
        if key == "force_cqi":  # no order takes it; it was only ever confused with `cqi`
            continue
        if (key == "max_units" and value == DEFAULT_MAX_UNITS) or (key == "avg_strength_pct" and value == 100):
            continue
        if key == "region_name" and value and (names or {}).get(str(army.get("region_key"))) == value:
            continue
        if key == "role_summary" and isinstance(value, dict):
            out["role"] = _role_text(value)
        elif key == "tier_summary" and isinstance(value, dict):
            out["tiers"] = "/".join(f"{n}{tier}" for tier, n in value.items() if n)
        elif key == "units" and isinstance(value, list):
            out[key] = [unit_card(u) for u in value]
        elif key == "recruit_options" and isinstance(value, list):
            out[key] = [recruit_option(o) for o in value]
        else:
            out[key] = value
    return out


def _neighbour(row: Any, own_key: Any, names: dict[str, str]) -> Any:
    if not isinstance(row, dict) or not row.get("key") or set(row) - {"key", "name", "owner"}:
        return row
    text = str(row["key"])
    if row.get("name") and row["name"] != row["key"] and names.get(text) != row["name"]:
        text += f"({row['name']})"
    return text if own_key and row.get("owner") == own_key else f"{text}:{row.get('owner') or '?'}"


def own_region(region: Any, own_key: Any = None, names: dict[str, str] | None = None) -> Any:
    if not isinstance(region, dict):
        return region
    out = {k: v for k, v in region.items() if not (k == "town_wealth_growth" and v == 0)}
    buildings = _slot_buildings(region.get("slots"))
    for field, write in (
        ("build_options", lambda o: build_option(o, buildings)), ("repair_options", repair_option),
        ("adjacent", lambda n: _neighbour(n, own_key, names or {})),
    ):
        if isinstance(out.get(field), list):
            out[field] = [write(row) for row in out[field]]
    return out


def _candidates(rows: list[Any]) -> list[Any]:
    """General candidates; free nameless ones share one entry."""
    grouped: dict[str, list[str]] = {}
    out: list[Any] = []
    for row in rows:
        if not isinstance(row, dict) or row.get("index") is None or not _num(row.get("cost")):
            out.append(row)
            continue
        text = f"{row['cost']}g" + (f":cqi{row['character_cqi']}" if row.get("character_cqi") else "")
        text = "|".join([text, *([f"flags={row['flags']}"] if row.get("flags") else []),
                         *(["not affordable"] if row.get("affordable") is False else []),
                         *_extras(row, ("index", "cost", "character_cqi", "flags", "affordable"))])
        if text not in grouped:
            out.append(text)
        grouped.setdefault(text, []).append(str(row["index"]))
    return [f"{','.join(grouped[item])}:{item}" if isinstance(item, str) else item for item in out]


def _levy(key: str, row: Any) -> Any:
    if not isinstance(row, dict):
        return row
    out = {k: (round(v, 4) if isinstance(v, float) else v) for k, v in row.items() if k != "group" or v != key}
    return "|".join(f"{k}={_json(v)}" for k, v in out.items() if k != "unit" or v != key)


def _place(row: Any) -> Any:
    if not isinstance(row, dict) or set(row) - {"key", "name", "x", "y"} or not row.get("key"):
        return row
    return _head(str(row["key"]), row)


def our_faction(own: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    out = dict(own)
    if isinstance(out.get("regions"), list):
        out["regions"] = [own_region(r, own.get("key"), names) for r in out["regions"]]
    if isinstance(out.get("armies"), list):
        out["armies"] = [own_army(a, names) for a in out["armies"]]
    if isinstance(out.get("force_management"), dict):
        force = dict(out["force_management"])
        if "treasury" in own and force.get("treasury") == own["treasury"]:
            force.pop("treasury")
        if isinstance(force.get("candidates"), list):
            force["candidates"] = _candidates(force["candidates"])
        out["force_management"] = force
    if isinstance(out.get("levy_pool"), dict):
        out["levy_pool"] = {k: _levy(k, v) for k, v in out["levy_pool"].items()}
    if isinstance(out.get("interior_summary"), dict):
        inner = dict(out["interior_summary"])
        # `top_interior_upgrades` stays as it is: as short text, a model once built one city's upgrade in another city.
        # It no longer looks like `build_options`, so the legend names it; without that line models hardly used it.
        for field, write in (("quiet_cities", _place), ("other_border_cities", _place)):
            if isinstance(inner.get(field), list):
                inner[field] = [write(row) for row in inner[field]]
        out["interior_summary"] = inner
    return out


# ---------- other factions (records of planner._compact_notable_factions_for_prompt) ----------

def _head(label: str, row: dict[str, Any]) -> str:
    text = label + (f"({row['name']})" if row.get("name") and row["name"] != label else "")
    return text + (f"@{row['x']},{row['y']}" if row.get("x") is not None and row.get("y") is not None else "")


def _reinforcements(reinf: Any, region_key: Any) -> str:
    """Armies and garrisons that can join the defence. An unusual record is written as JSON."""
    if not isinstance(reinf, dict) or set(reinf) - {"defending_armies", "defending_garrisons"}:
        return _json(reinf)
    out = []
    for row in reinf.get("defending_armies") or []:
        if set(row) - {"cqi", "unit_count", "distance", "faction"}:
            return _json(reinf)
        out.append(f"cqi{row.get('cqi')}({row.get('unit_count')}u@{row.get('distance')}t" + (f",{row['faction']})" if row.get("faction") else ")"))
    for row in reinf.get("defending_garrisons") or []:
        if set(row) - {"region_key", "unit_count", "distance", "avg_strength_pct", "estimated_known_men", "estimated_value", "units_with_roster_data"}:
            return _json(reinf)
        text = f"{row.get('unit_count')}u"
        if row.get("estimated_known_men") is not None:
            text += f"/{row['estimated_known_men']}m"
        if row.get("estimated_value") is not None:
            text += f"/val{row['estimated_value']}"
        text += f"@{row.get('distance')}t"
        if row.get("avg_strength_pct") != 100:
            text += f",{'?' if row.get('avg_strength_pct') is None else row['avg_strength_pct']}%"
        if row.get("units_with_roster_data") is not None:
            text += f",{row['units_with_roster_data']}u known"
        out.append(("gar" if row.get("region_key") == region_key else f"gar:{row.get('region_key')}") + f"({text})")
    return ",".join(out)


_CITY_FLAGS = ("adj", "walled", "port", "is_ruin")
_ARMY_FLAGS = ("besieging", "in_port", "navy", "at_sea", "blockading", "home_raid")


def foreign_city(row: Any) -> Any:
    if not isinstance(row, dict) or not row.get("key"):
        return row
    parts = [_head(str(row["key"]), row)]
    if row.get("dist") is not None:
        parts.append(f"d={row['dist']}")
    parts += [flag for flag in _CITY_FLAGS if row.get(flag)]
    if row.get("besieged"):
        siege = row.get("siege") or {}
        parts.append("besieged" + (f"({','.join(f'{k}={_json(v)}' for k, v in siege.items())})" if siege else ""))
    if row.get("gar") is not None:
        parts.append(f"gar={row['gar']}")
    if row.get("reinf"):
        parts.append(f"reinf={_reinforcements(row['reinf'], row['key'])}")
    parts += _extras(row, ("key", "name", "x", "y", "dist", *_CITY_FLAGS, "besieged", "siege", "gar", "reinf", "odds", "naval_odds"))
    parts += [f"{k}={row[k]}" for k in ("naval_odds", "odds") if row.get(k)]
    return "|".join(parts)


def foreign_army(row: Any) -> Any:
    if not isinstance(row, dict) or row.get("cqi") is None:
        return row
    parts = [_head(f"cqi{row['cqi']}", row)]
    if row.get("dist") is not None:
        parts.append(f"d={row['dist']}")
    if row.get("reg"):
        parts.append(f"in={row['reg']}")
    size = "/".join(text for key, text in (("u", f"{row.get('u')}u"), ("men", f"{row.get('men')}m"), ("val", f"val{row.get('val')}"))
                    if row.get(key) is not None)
    if row.get("hp") is not None:
        size += f"@{row['hp']}%"
    parts += [size] if size else []
    parts += [str(row[k]) for k in ("stance", "role") if row.get(k)]
    if row.get("tiers"):
        parts.append("tiers=" + "/".join(f"{n}{tier}" for tier, n in row["tiers"].items() if n))
    parts += [flag for flag in _ARMY_FLAGS if row.get(flag)]
    if row.get("reinf"):
        parts.append(f"reinf={_reinforcements(row['reinf'], row.get('reg'))}")
    parts += _extras(row, ("cqi", "name", "x", "y", "dist", "reg", "u", "men", "val", "hp", "stance", "role", "tiers",
                           *_ARMY_FLAGS, "reinf", "odds"))
    if row.get("odds"):
        parts.append(f"odds={row['odds']}")
    return "|".join(parts)


def foreign_faction(fac: Any, own_key: Any = None) -> Any:
    """The faction itself in the format of the `distant` list, plus its cities and armies near us."""
    if not isinstance(fac, dict) or not fac.get("key"):
        return fac
    parts = [str(fac["key"])]
    if fac.get("rel") is not None:
        parts.append(str(fac["rel"]))
    if fac.get("reg") is not None:
        parts.append(f"{fac['reg']}r")
    for key, label in (("dist", "d"), ("dir", "dir"), ("rank", "rk"), ("att", "att")):
        if fac.get(key) is not None:
            parts.append(f"{label}={fac[key]}")
    if fac.get("trade"):
        parts.append("trade")
    if fac.get("religion"):
        parts.append(f"rel={fac['religion']}")
    if fac.get("rel") == "at_war" and own_key in (fac.get("wars") or []):  # the relation already says so
        fac = {**fac, "wars": [k for k in fac["wars"] if k != own_key]}
    for key, label in (("treaties", "treaties"), ("wars", "war"), ("allies", "allies"), ("vassals", "vassals"), ("overlord", "overlord")):
        if fac.get(key):
            parts.append(f"{label}={','.join(map(str, fac[key]))}")
    parts += _extras(fac, ("key", "rel", "reg", "dist", "dir", "rank", "att", "trade", "religion", "treaties", "wars",
                           "allies", "vassals", "overlord", "regs", "armies"))
    out: dict[str, Any] = {"f": "|".join(parts)}
    if fac.get("regs"):
        out["regs"] = [foreign_city(r) for r in fac["regs"]]
    if fac.get("armies"):
        out["armies"] = [foreign_army(a) for a in fac["armies"]]
    return out


# ---------- whole prompt parts ----------

def city_names(facts: dict[str, Any]) -> dict[str, str]:
    """region key -> name, for every city that this briefing lists with both."""
    own = facts.get("our_faction") or {}
    inner = own.get("interior_summary") if isinstance(own.get("interior_summary"), dict) else {}
    rows = [*(own.get("regions") or []), *(inner.get("quiet_cities") or []), *(inner.get("other_border_cities") or [])]
    others = facts.get("notable_factions")
    if isinstance(others, dict):
        rows += [r for f in others.get("tactical") or [] if isinstance(f, dict) for r in f.get("regs") or []]
    return {str(r["key"]): str(r["name"]) for r in rows if isinstance(r, dict) and r.get("key") and r.get("name")}


def compact_facts(facts: dict[str, Any]) -> dict[str, Any]:
    """The briefing of a turn prompt (planner._prepare_briefing_for_prompt or a part of it) in short form."""
    out, names = dict(facts), city_names(facts)
    if isinstance(out.get("our_faction"), dict):
        out["our_faction"] = our_faction(out["our_faction"], names)
    others = out.get("notable_factions")
    own_key = (facts.get("our_faction") or {}).get("key")
    if isinstance(others, dict) and isinstance(others.get("tactical"), list):
        out["notable_factions"] = {**others, "tactical": [foreign_faction(f, own_key) for f in others["tactical"]]}
    return out


def compact_map(ascii_map: str, facts: dict[str, Any]) -> str:
    """Name cities below the map without their key when the briefing above gives the key of that name."""
    names = city_names(facts)
    for key, name in names.items():
        if name != key and list(names.values()).count(name) == 1:
            ascii_map = ascii_map.replace(f"={name}({key})@(", f"={name}@(")
    return ascii_map


# What only the program that talks to the game needs: call flags, return values and memory addresses.
_ENGINE_NOISE = re.compile(r" \((?:project|item)=0x[0-9A-Fa-f]+\)|(?:^| )(?:queued=(?:true|false)|ret=nil|mode=settled_land|(?:project|item)=0x[0-9A-Fa-f]+)(?= |$)")


def _receipt(text: Any) -> Any:
    """A message from the game about one order, without technical details."""
    if not isinstance(text, str):
        return text
    return _ENGINE_NOISE.sub("", text).replace("MILITARY_FORCE_ACTIVE_STANCE_TYPE_", "").strip().removesuffix(":")


def _counted(rows: list[Any]) -> list[Any]:
    """Equal texts in a row become one: "3x text"."""
    out: list[Any] = []
    for row, same in groupby(rows):
        same = list(same)
        out += [f"{len(same)}x {row}"] if isinstance(row, str) and len(same) > 1 else same
    return out


def step_result(row: Any) -> Any:
    """ "ok type region:slot: message" or "FAILED ..."."""
    if not isinstance(row, dict) or not row.get("type") or row.get("ok") not in (True, False):
        return row
    head = f"{'ok' if row['ok'] else 'FAILED'} {row['type']}" + (f" {row['slot_name']}" if row.get("slot_name") else "")
    message = _receipt(_json(row["message"])) if row.get("message") else ""
    return "|".join([f"{head}: {message}" if message else head, *_extras(row, ("type", "ok", "message", "slot_name"))])


def _fields(row: Any) -> Any:
    """name=value|name=value, for flat records whose field names the rules mention."""
    if not isinstance(row, dict) or not row or any("|" in _json(v) for v in row.values()):
        return row
    return "|".join(_extras(row, ()))


def _order_batch(batch: Any) -> Any:
    if not isinstance(batch, dict):
        return batch
    return {k: _counted([_receipt(t) for t in v]) if k in ("succeeded", "dispatched") and isinstance(v, list) else v
            for k, v in batch.items()}


_HISTORY_PHRASES = (
    ("Unverified planner note — ", "Planned: "),  # memories from before 29 Dec 2026
    ("(confirmed by the game; `treasury` already includes it)", "(confirmed, already in `treasury`)"),
)


def _history_line(text: Any) -> Any:
    if isinstance(text, str):
        for long, short in _HISTORY_PHRASES:
            text = text.replace(long, short)
    return text


def declined_deals(deals: dict[str, Any]) -> dict[str, str]:
    """{"trade_agreement": "faction, faction 500g"}: who refused lately, and the most gold offered to them.

    The game itself did not allow a deal marked "(not possible)": gold does not help there.
    """
    refused: dict[str, dict[str, int]] = {}
    blocked: set[tuple[str, str]] = set()
    for key, rec in deals.items():
        target, _, actions = key.partition(":")
        gold = rec.get("max_gold") or 0
        if gold:
            actions = ",".join(a for a in actions.split(",") if a != "payments") or "payments"
        offers = refused.setdefault(actions, {})
        offers[target] = max(gold, offers.get(target, 0))
        if rec.get("unavailable"):
            blocked.add((actions, target))
    return {
        actions: ", ".join(
            f"{t} (not possible)" if (actions, t) in blocked else f"{t} {g}g" if g else t for t, g in offers.items())
        for actions, offers in refused.items()
    }


def compact_memory(memory: dict[str, Any]) -> dict[str, Any]:
    out = dict(memory)
    if isinstance(out.get("strategic_plan"), dict):  # without fields that have no content
        out["strategic_plan"] = {k: v for k, v in out["strategic_plan"].items() if v not in ("", [], {}, None)}
    for field, write in (("combat_history", _fields), ("last_order_results", _order_batch), ("recent_history", _history_line)):
        if isinstance(out.get(field), list):
            out[field] = [write(row) for row in out[field]]
    if isinstance(out.get("declined_deals"), dict):
        out["declined_deals"] = declined_deals(out["declined_deals"])
    return out


def compact_delta(delta: dict[str, Any]) -> dict[str, Any]:
    """The report between two steps of one turn."""
    out = dict(delta)
    if isinstance(out.get("changed_armies"), list):
        out["changed_armies"] = [own_army(a) for a in out["changed_armies"]]
    for field in ("step_results", "failed_orders"):
        if isinstance(out.get(field), list):
            out[field] = _counted([step_result(r) for r in out[field]])
    for field, write in (("updated_build_options", build_option), ("updated_repair_options", repair_option)):
        if isinstance(out.get(field), dict):
            out[field] = {k: [write(o) for o in rows] if isinstance(rows, list) else rows for k, rows in out[field].items()}
    return out


# In reviews of a draft, changes are listed from the structured data, with its field names.
CHANGES_NOTE = (
    "Names in the changes that the briefing shortens: `rel` = relation, `dist` = `d`, `reg` of an army = `in`, `u`/`men`/`val`/`hp` "
    "= units, men, army value and strength %, `role_summary` = `role`, `tier_summary` = `tiers`."
)


# ---------- the model's answer ----------

MAX_RECRUIT_COUNT = 20  # a full army; the limit per turn is checked for every unit later


def move_gold_out_of_actions(orders: Any) -> None:
    """Read "offer_gold:900" written among a deal's `actions` as the gold field it stands for."""
    for order in orders if isinstance(orders, list) else []:
        if not isinstance(order, dict) or order.get("type") != "propose_deal" or not isinstance(order.get("actions"), list):
            continue
        for term in list(order["actions"]):
            gold = re.fullmatch(r"(offer_gold|demand_gold)\s*[:=]\s*(\d+)", str(term).strip())
            if gold:
                order["actions"].remove(term)
                order[gold[1]] = order.get(gold[1]) or int(gold[2])


def expand_recruit_counts(orders: Any) -> Any:
    """`"count": 3` on a recruit_unit order becomes three plain orders, so every later check sees single units.

    An order with an unusable count stays as it is; executor.validate_orders refuses it with a reason.
    """
    if not isinstance(orders, list):
        return orders
    out: list[Any] = []
    for order in orders:
        count = recruit_count(order)
        if count:
            single = {k: v for k, v in order.items() if k != "count"}
            out += [dict(single) for _ in range(count)]
        else:
            out.append(order)
    return out


def recruit_count(order: Any) -> int | None:
    """The valid `count` of a recruit_unit order, or None."""
    if not isinstance(order, dict) or order.get("type") != "recruit_unit" or "count" not in order:
        return None
    count = order["count"]
    return count if type(count) is int and 1 <= count <= MAX_RECRUIT_COUNT else None
