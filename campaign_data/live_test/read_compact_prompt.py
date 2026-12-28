"""Turn the short texts of ai_agent/faction_ai/prompt_format.py back into structured data.

Used by the replay tools on recorded prompts and by the tests, which compare the result with the original briefing.
`expand_facts` accepts old (long) and new (short) briefings. The only field it cannot bring back is `force_cqi`.
"""

from __future__ import annotations

import json
import re
from typing import Any

_ROLES = {"cav": "cavalry", "inf": "inf_melee", "rng": "inf_ranged", "art": "artillery", "sge": "siege", "oth": "other"}
_HEAD = re.compile(r"^(?P<label>[^(@]+)(?:\((?P<name>.*)\))?(?:@(?P<x>-?[\d.]+),(?P<y>-?[\d.]+))?$")


def _number(text: str) -> Any:
    return float(text) if "." in text or "e" in text else int(text)


def _value(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return text


def _counts(text: str, names: dict[str, str]) -> dict[str, int]:
    pairs = (re.fullmatch(r"(\d+)(.+)", part) for part in text.split("/") if part)
    return {names.get(m[2], m[2]): int(m[1]) for m in pairs if m}


def _head(text: str) -> dict[str, Any]:
    found = _HEAD.match(text)
    assert found, text
    out: dict[str, Any] = {"label": found["label"], "name": found["name"] or found["label"]}
    if found["x"]:
        out.update(x=_number(found["x"]), y=_number(found["y"]))
    return out


def build_option(text: Any, slots: dict[str, str]) -> Any:
    if not isinstance(text, str):
        return text
    first, *more = text.split("|")
    slot, kind, key, price = first.split(":")
    cost, *rest = price.split("/")
    out: dict[str, Any] = {"kind": {"u": "upgrade", "s": "swap", "n": "new_building"}[kind], "slot_index": _value(slot), "building_key": key,
                           "cost": _number(cost[:-1])}
    for part in rest:
        out.update({"upkeep_cost": _number(part[3:])} if part.startswith("upk") else {"create_time": _number(part[:-1])})
    if kind in ("u", "s") and slot in slots:
        out["from_building"] = slots[slot]
    for part in more:
        name, _, value = part.partition("=")
        out["from_building" if name == "from" else name] = _value(value)
    return out


def recruit_option(text: Any) -> Any:
    if not isinstance(text, str):
        return text
    first, *flags = text.split("|")
    key, price = first.rsplit(":", 1)
    cost, *rest = price.split("/")
    out: dict[str, Any] = {"unit_key": key, "cost": _number(cost[:-1]), "needs_muster": "muster" in flags}
    if "instant" in flags:
        out["instant"] = True
    for part in rest:
        out.update({"upkeep_cost": _number(part[3:])} if part.startswith("upk") else {"create_time": _number(part[:-1])})
    for flag in flags:
        if "=" in flag:
            name, _, value = flag.partition("=")
            out[name] = _value(value)
    return out


def unit_card(text: Any) -> Any:
    if not isinstance(text, str):
        return text
    first, *more = text.split("|")
    ids, card = first.split(":", 1)
    key, _, pct = card.partition("@")
    indices = [int(i) for i in ids.rstrip("*").split(",")]
    out: dict[str, Any] = {"key": key, **({"idx": indices[0]} if len(indices) == 1 else {"count": len(indices), "indices": indices})}
    if ids.endswith("*"):
        out["cmd"] = True
    if pct:
        out["pct"] = None if pct == "?%" else _number(pct[:-1])
    for part in more:
        if "=" in part:
            name, _, value = part.partition("=")
            out[name] = _value(value)
    return out


def _reinforcements(text: str, region_key: Any) -> Any:
    if text.startswith("{"):
        return json.loads(text)
    out: dict[str, list[Any]] = {}
    for who, inside in re.findall(r"([^(),]+)\(([^)]*)\)", text):
        size, *more = inside.split(",")
        strength, dist = size.rsplit("@", 1)
        if who.startswith("cqi"):
            out.setdefault("defending_armies", []).append(
                {"cqi": int(who[3:]), "unit_count": int(strength[:-1]), "distance": _number(dist[:-1]), **({"faction": more[0]} if more else {})})
            continue
        row: dict[str, Any] = {"avg_strength_pct": 100.0, "region_key": who[4:] if who.startswith("gar:") else region_key, "distance": _number(dist[:-1])}
        for part in strength.split("/"):
            row.update({"estimated_value": _number(part[3:])} if part.startswith("val") else
                       {"unit_count": int(part[:-1])} if part.endswith("u") else {"estimated_known_men": _number(part[:-1])})
        for part in more:
            row.update({"units_with_roster_data": int(part.split("u")[0])} if part.endswith("known") else {"avg_strength_pct": None if part == "?%" else _number(part[:-1])})
        out.setdefault("defending_garrisons", []).append(row)
    return out


def _parts(text: str) -> tuple[str, list[str]]:
    """The record without `odds`, which has separators of its own, and the odds."""
    body, found, odds = text.partition("|odds=")
    return body, [f"odds={odds}"] if found else []


def foreign_city(text: Any) -> Any:
    if not isinstance(text, str):
        return text
    body, odds = _parts(text)
    body, found, naval = body.partition("|naval_odds=")
    first, *parts = body.split("|")
    head = _head(first)
    out: dict[str, Any] = {"key": head.pop("label"), **head}
    for part in [*parts, *([f"naval_odds={naval}"] if found else []), *odds]:
        name, given, value = part.partition("=")
        if part.startswith("besieged"):
            out["besieged"] = True
            if "(" in part:
                out["siege"] = {k: _value(v) for k, v in (p.split("=") for p in part[9:-1].split(","))}
        elif not given:
            out[name] = True
        elif name == "d":
            out["dist"] = _number(value)
        elif name == "reinf":
            out["reinf"] = _reinforcements(value, out["key"])
        else:
            out[name] = value if name in ("gar", "odds", "naval_odds") else _value(value)
    return out


def foreign_army(text: Any) -> Any:
    if not isinstance(text, str):
        return text
    body, odds = _parts(text)
    first, *parts = body.split("|")
    head = _head(first)
    out: dict[str, Any] = {"cqi": int(head.pop("label")[3:]), **head}
    for part in [*parts, *odds]:
        name, given, value = part.partition("=")
        if size := re.fullmatch(r"(?:(\d+)u)?/?(?:(\d+)m)?/?(?:val(\d+))?(?:@([\d.]+)%)?", part):
            out.update({k: _number(v) for k, v in zip(("u", "men", "val", "hp"), size.groups()) if v is not None})
        elif given:
            out[{"d": "dist", "in": "reg"}.get(name, name)] = (
                _number(value) if name == "d" else _reinforcements(value, out.get("reg")) if name == "reinf"
                else _counts_of_tiers(value) if name == "tiers" else value if name in ("in", "odds") else _value(value))
        elif re.fullmatch(r"\d+[a-z_]+(/\d+[a-z_]+)*", part):
            out["role"] = part
        elif part.isupper():
            out["stance"] = part
        else:
            out[part] = True
    return out


def _counts_of_tiers(text: str) -> dict[str, int]:
    return {f"t{m[2]}": int(m[1]) for m in (re.fullmatch(r"(\d+)t(\d+)", p) for p in text.split("/")) if m}


def foreign_faction(row: Any, own_key: Any = None) -> Any:
    if not isinstance(row, dict) or "f" not in row:
        return row
    key, rel, regions, *parts = row["f"].split("|")
    out: dict[str, Any] = {"key": key, "rel": rel, "reg": int(regions[:-1])}
    for part in parts:
        name, given, value = part.partition("=")
        label = {"d": "dist", "rk": "rank", "rel": "religion", "war": "wars"}.get(name, name)
        out[label] = (True if not given else _number(value) if name in ("d", "rk") else value.split(",")
                      if label in ("treaties", "wars", "allies", "vassals", "overlord") else value)
    if rel == "at_war" and own_key and key != "rebels" and own_key not in out.get("wars", []):  # rebels have no war list
        out["wars"] = [*out.get("wars", []), own_key]
    for kind, read in (("regs", foreign_city), ("armies", foreign_army)):
        if kind in row:
            out[kind] = [read(r) for r in row[kind]]
    return out


def _own_region(region: Any, own_key: Any, names: dict[str, str]) -> Any:
    if not isinstance(region, dict):
        return region
    out = dict(region)
    out.setdefault("town_wealth_growth", 0)
    slots = {p[0]: p[2].split("@")[0] for s in region.get("slots") or [] if isinstance(s, str) and len(p := s.split(":", 2)) == 3}
    if "build_options" in out:
        out["build_options"] = [build_option(o, slots) for o in out["build_options"] or []]
    if "repair_options" in out:
        out["repair_options"] = [
            {"slot_index": int(m[1]), "building_key": m[2], "health_pct": _number(m[3]), "estimated_cost": _number(m[4])}
            if isinstance(o, str) and (m := re.fullmatch(r"(\d+):(.+)@([\d.]+)%:(\d+)g", o)) else o for o in out["repair_options"]]
    if "adjacent" in out:
        rows = []
        for row in out["adjacent"]:
            if isinstance(row, str):
                place, foreign, owner = row.partition(":")
                head = _head(place)
                name = head["name"] if "(" in place else names.get(place, place)
                row = {"key": head["label"], "name": name, "owner": owner if foreign else own_key}
            rows.append(row)
        out["adjacent"] = rows
    return out


def _own_army(army: Any, names: dict[str, str]) -> Any:
    if not isinstance(army, dict):
        return army
    out = {**{"max_units": 20, "avg_strength_pct": 100.0}, **army}
    if army.get("region_key") in names:
        out.setdefault("region_name", names[army["region_key"]])
    if isinstance(out.get("role"), str):
        out["role_summary"] = _counts(out.pop("role"), _ROLES)
    if isinstance(out.get("tiers"), str):
        out["tier_summary"] = _counts_of_tiers(out.pop("tiers"))
    if isinstance(out.get("units"), list):
        out["units"] = [unit_card(u) for u in out["units"]]
    if isinstance(out.get("recruit_options"), list):
        out["recruit_options"] = [recruit_option(o) for o in out["recruit_options"]]
    return out


def _candidate_rows(texts: list[Any]) -> list[Any]:
    rows = []
    for text in texts:
        if not isinstance(text, str):
            rows.append(text)
            continue
        first, *more = text.split("|")
        ids, cost, *cqi = first.split(":")
        flags = next((int(m[6:]) for m in more if m.startswith("flags=")), 0)
        extras = {
            k: _value(v)
            for m in more
            if "=" in m and not m.startswith("flags=")
            for k, _, v in (m.partition("="),)
        }
        rows += [{
            "flags": flags, "index": int(i), "cost": _number(cost[:-1]), "affordable": "not affordable" not in more,
            "character_cqi": int(cqi[0][3:]) if cqi else 0, **extras,
        } for i in ids.split(",")]
    return sorted(rows, key=lambda r: r["index"])


def expand_facts(facts: dict[str, Any]) -> dict[str, Any]:
    out = dict(facts)
    others = facts.get("notable_factions")
    if isinstance(others, dict) and isinstance(others.get("tactical"), list):
        out["notable_factions"] = others = {**others, "tactical": [foreign_faction(f, (facts.get("our_faction") or {}).get("key")) for f in others["tactical"]]}
    own = facts.get("our_faction")
    if not isinstance(own, dict) or not isinstance(own.get("regions", []), list) or not isinstance(own.get("armies", []), list):
        return out
    own = dict(own)
    if isinstance(own.get("interior_summary"), dict):
        inner = dict(own["interior_summary"])
        for field in ("quiet_cities", "other_border_cities"):
            if field in inner:
                inner[field] = [{"key": h.pop("label"), **h} if isinstance(c, str) and (h := _head(c)) else c for c in inner[field]]
        own["interior_summary"] = inner
    inner = own.get("interior_summary") or {}
    known = [*(own.get("regions") or []), *(inner.get("quiet_cities") or []), *(inner.get("other_border_cities") or [])]
    if isinstance(others, dict):
        known += [r for f in others.get("tactical") or [] if isinstance(f, dict) for r in f.get("regs") or []]
    names = {r["key"]: r["name"] for r in known if isinstance(r, dict) and r.get("key") and r.get("name")}
    if "regions" in own:
        own["regions"] = [_own_region(r, own.get("key"), names) for r in own["regions"]]
    if "armies" in own:
        own["armies"] = [_own_army(a, names) for a in own["armies"]]
    if isinstance(own.get("force_management"), dict):
        force = {"treasury": own.get("treasury"), **own["force_management"]}
        if isinstance(force.get("candidates"), list):
            force["candidates"] = _candidate_rows(force["candidates"])
        own["force_management"] = force
    if isinstance(own.get("levy_pool"), dict):
        own["levy_pool"] = {
            key: {"unit": key, "group": key, **{k: _value(v) for p in text.split("|") if "=" in p for k, _, v in (p.partition("="),)}}
            if isinstance(text, str) else text for key, text in own["levy_pool"].items()}
    out["our_faction"] = own
    return out
