"""Shorten the change list of an early draft to what can matter for army orders (early_turn.build_army_review_prompt).

A change among other factions stays in the list when at least one of these is true:
- the draft or the strategic plan names that army or city;
- it is within one march of an own army or city, before or after the change;
- it is a large army that appeared or came closer within about two marches.
Everything that touches the faction itself (lost cities, sieges, wars, new threats) always stays.
The next prompt of the same turn shows the full map state again, so nothing is hidden for long.

Pure functions: no game, disk or model access.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

ONE_MARCH_TILES = 40.0  # a full turn is about 37 open tiles
TWO_MARCHES_TILES = 80.0
BIG_ARMY_UNITS = 15
_CAME_CLOSER_TILES = 5.0
_BUILDING_RULE_MARKS = ("repair_building", "`repair_options`")
# Facts about another faction that can change what an army should do. Trade, religion and size cannot.
_FACTION_FIELDS = ("rel", "treaties", "vassals", "overlord", "allies")


def _walk(value: Any):
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from _walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)


class Named:
    """Armies and cities that the faction's own plans talk about."""

    def __init__(self, *plans: Any) -> None:
        self.text = " ".join(json.dumps(p, ensure_ascii=False) for p in plans if p)
        self.cqis = {int(n) for n in re.findall(r"\((\d+)\)", self.text)}  # "Nimrod (2898)"
        for part in _walk(list(plans)):
            for field in ("cqi", "target_cqi"):
                if isinstance(part.get(field), int):
                    self.cqis.add(part[field])
            for field in ("support_cqis", "link_with_cqis", "required_cqis"):
                val = part.get(field)
                if isinstance(val, list):
                    self.cqis.update(c for c in val if isinstance(c, int))

    def __contains__(self, record: dict[str, Any]) -> bool:
        if record.get("cqi") in self.cqis:
            return True
        words = [w for w in (record.get("key"), record.get("name")) if isinstance(w, str) and len(w) > 3]
        return any(re.search(rf"\b{re.escape(w)}\b", self.text) for w in words)


def _own_places(view: dict[str, Any]) -> list[tuple[float, float]]:
    own = view.get("our_faction") or {}
    return [(r["x"], r["y"]) for kind in ("armies", "regions") for r in own.get(kind) or []
            if isinstance(r, dict) and isinstance(r.get("x"), (int, float)) and isinstance(r.get("y"), (int, float))]


def _distance(record: dict[str, Any] | None, places: list[tuple[float, float]]) -> float:
    """Tiles to the nearest own army or city. The briefing's `dist` also covers quiet cities without coordinates."""
    if not record:
        return math.inf
    known = [float(record["dist"])] if isinstance(record.get("dist"), (int, float)) else []
    if isinstance(record.get("x"), (int, float)) and isinstance(record.get("y"), (int, float)):
        known += [math.dist((record["x"], record["y"]), p) for p in places]
    return min(known, default=math.inf)


def _by_id(records: Any, field: str) -> dict[Any, dict[str, Any]]:
    return {r[field]: r for r in records or [] if isinstance(r, dict) and r.get(field) is not None}


def _verdict(odds: Any) -> str | None:
    found = re.search(r"\(([A-Z_]+)\)", odds) if isinstance(odds, str) else None
    return found.group(1) if found else None


class _Filter:
    def __init__(self, before: dict[str, Any], now: dict[str, Any], named: Named) -> None:
        self.named = named
        self.places_before, self.places_now = _own_places(before), _own_places(now)

    def _tiles(self, old: dict[str, Any] | None, new: dict[str, Any] | None) -> tuple[float, float]:
        return _distance(old, self.places_before), _distance(new, self.places_now)

    def army(self, old: dict[str, Any] | None, new: dict[str, Any] | None) -> bool:
        if (new or old or {}) in self.named:
            return True
        was, is_now = self._tiles(old, new)
        if min(was, is_now) <= ONE_MARCH_TILES:
            return True
        return bool(new) and int(new.get("u") or 0) >= BIG_ARMY_UNITS and is_now <= TWO_MARCHES_TILES \
            and is_now <= was - _CAME_CLOSER_TILES

    def city(self, old: dict[str, Any] | None, new: dict[str, Any] | None) -> bool:
        return (new or old or {}) in self.named or min(self._tiles(old, new)) <= ONE_MARCH_TILES

    def odds_matter(self, old: dict[str, Any] | None, new: dict[str, Any]) -> bool:
        """New odds against a target nobody planned for matter only at war, and only when the verdict changed."""
        if new in self.named:
            return True
        odds = new.get("odds")
        if isinstance(odds, str) and odds.startswith("if_war_declared"):
            return False
        return _verdict((old or {}).get("odds")) != _verdict(odds)

    def records(self, delta: Any, old_rows: Any, new_rows: Any, field: str) -> dict[str, Any]:
        """The part of a `new`/`gone`/`changed` list that matters."""
        old, new = _by_id(old_rows, field), _by_id(new_rows, field)
        keep = self.army if field == "cqi" else self.city
        if delta is None or isinstance(delta, list):  # the whole list appeared or disappeared
            delta = {"new": [r for k, r in new.items() if k not in old], "gone": [k for k in old if k not in new],
                     "changed": []}
        added = []
        for row in delta.get("new") or []:
            if keep(None, row):
                drop = {"reinf"} | (set() if self.odds_matter(None, row) else {"odds"})
                added.append({k: v for k, v in row.items() if k not in drop})
        gone = [{field: k, "name": old[k].get("name")} for k in delta.get("gone") or [] if k in old and keep(old[k], None)]
        changed = []
        for row in delta.get("changed") or []:
            was, is_now = old.get(row.get(field)), new.get(row.get(field), row)
            if not keep(was, is_now):
                continue
            row = {k: v for k, v in row.items() if k != "reinf" and (k != "odds" or self.odds_matter(was, is_now))}
            if field == "cqi" and ("x" in row or "y" in row):
                row.update(x=is_now.get("x"), y=is_now.get("y"))
            if set(row) - {field, "name"}:
                changed.append(row)
        return {k: v for k, v in (("new", added), ("gone", gone), ("changed", changed)) if v}

    def faction(self, delta: dict[str, Any], old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any] | None:
        out: dict[str, Any] = {k: delta[k] for k in _FACTION_FIELDS if k in delta}
        for kind, field in (("regs", "key"), ("armies", "cqi")):
            if kind in delta and (kept := self.records(delta[kind], old.get(kind), new.get(kind), field)):
                out[kind] = kept
        return {"key": delta.get("key"), **out} if out else None


def _grew_only(old: dict[str, Any], new: dict[str, Any]) -> bool:
    """True when an own army only received recruits and did not lose meaningful strength."""
    def counts(army: dict[str, Any]) -> dict[str, int]:
        out: dict[str, int] = {}
        for unit in army.get("units") or []:
            if isinstance(unit, dict):
                out[str(unit.get("key"))] = out.get(str(unit.get("key")), 0) + int(unit.get("count") or 1)
        return out

    was, is_now = counts(old), counts(new)
    if not all(is_now.get(key, 0) >= n for key, n in was.items()):
        return False
    old_hp, new_hp = old.get("avg_strength_pct"), new.get("avg_strength_pct")
    if isinstance(old_hp, (int, float)) and isinstance(new_hp, (int, float)) and new_hp < old_hp - 10.0:
        return False
    old_men, new_men = old.get("men"), new.get("men")
    if isinstance(old_men, (int, float)) and isinstance(new_men, (int, float)) and new_men < old_men * 0.9:
        return False
    return True


def _own_changes(delta: dict[str, Any], before: dict[str, Any], now: dict[str, Any], lost: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in delta.items() if k not in ("region_count", "interior_summary", "regions", "armies")}
    old_armies, new_armies = _by_id(before.get("armies"), "cqi"), _by_id(now.get("armies"), "cqi")
    for kind, label in (("regions", "cities_lost"), ("armies", "armies_lost")):
        part = delta.get(kind)
        if not isinstance(part, dict):
            if kind in delta:
                out[kind] = part
            continue
        part = dict(part)
        if set(part.get("gone") or []) <= set(lost.get(label) or []):
            part.pop("gone", None)  # already listed as lost
        rows = []
        for row in part.pop("changed", None) or []:
            row = dict(row)
            if kind == "armies" and "units" in row:
                army = new_armies.get(row["cqi"])
                if army and _grew_only(old_armies.get(row["cqi"], {}), army):
                    row.pop("units")
                    row.pop("men", None)  # unit_count tells it
            elif kind == "regions":
                row.pop("public_order", None)  # unrest has its own field
            if set(row) - {"cqi", "key", "name"}:
                rows.append(row)
        if rows:
            part["changed"] = rows
        if part:
            out[kind] = part
    return out


def army_changes(
    changes: dict[str, Any], before: dict[str, Any], now: dict[str, Any], draft_plan: dict[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    """The changes that can matter for army orders, and the factions of which something was left out.

    `before` and `now` are the briefing views that `changes` was made from (plan_ahead.diff_view).
    """
    memory = [((view.get("your_memory") or {}).get("strategic_plan")) for view in (before, now)]
    army_plan = {**draft_plan, "orders": [
        o for o in draft_plan.get("orders") or [] if isinstance(o, dict) and o.get("slot_index") is None]}
    check = _Filter(before, now, Named(army_plan, *memory))
    out: dict[str, Any] = {}
    left_out: list[str] = []
    for field, value in changes.items():
        if field == "our_faction" and isinstance(value, dict):
            value = _own_changes(value, before.get(field) or {}, now.get(field) or {}, changes)
        elif field == "situational_rules" and isinstance(value, dict):
            new_rules = [r for r in value.get("new") or [] if not any(m in r for m in _BUILDING_RULE_MARKS)]
            value = {"new": new_rules} if new_rules else {}
        elif field == "notable_factions" and isinstance(value, dict) and isinstance(value.get("tactical"), dict):
            old = _by_id((before.get(field) or {}).get("tactical"), "key")
            new = _by_id((now.get(field) or {}).get("tactical"), "key")
            tactical: dict[str, Any] = {}
            for part, rows in value["tactical"].items():
                kept = []
                for row in rows:
                    key = row.get("key") if isinstance(row, dict) else row
                    if part == "gone":
                        found = check.faction({"key": key, "armies": None, "regs": None}, old.get(key, {}), {})
                    elif part == "new":
                        found = check.faction({"armies": row.get("armies") or [], "regs": row.get("regs") or [],
                                               **{k: row[k] for k in _FACTION_FIELDS if k in row}, "key": key}, {}, row)
                    else:
                        found = check.faction(row, old.get(key, {}), new.get(key, {}))
                    if found:
                        kept.append(found)
                    if not found or json.dumps(found, default=str) != json.dumps(row, default=str):
                        left_out.append(str(key))
                if kept:
                    # A faction that is no longer listed is shown by the armies and cities that went with it.
                    tactical.setdefault("changed" if part == "gone" else part, []).extend(kept)
            value = {"tactical": tactical} if tactical else {}
        if value != {}:
            out[field] = value
    return out, sorted(set(left_out))


# News about an own city that is worth one more question in the middle of a turn. A garrison that grew is not.
_CITY_ALARMS = ("under_siege", "threatened", "rebel_army_present", "neutral_threat_1t")


def urgent_changes(changes: dict[str, Any]) -> dict[str, Any]:
    """The part of `army_changes` that justifies asking the model again a few seconds after its check.

    Orders that became impossible are handled separately, so own movement points and stances are not news here.
    """
    out = {k: v for k, v in changes.items() if k in (
        "cities_lost", "cities_gained", "armies_lost", "armies_gained", "notable_factions")}
    own = changes.get("our_faction")
    kept: dict[str, Any] = {}
    if isinstance(own, dict):
        if "at_war_with" in own:
            kept["at_war_with"] = own["at_war_with"]
        for kind in ("regions", "armies"):
            part = own.get(kind)
            if not isinstance(part, dict):
                continue
            fields = _CITY_ALARMS if kind == "regions" else ("x", "y", "units", "men", "avg_strength_pct")
            rows = [r for r in part.get("changed") or [] if any(f in r for f in fields)]
            news = {k: v for k, v in part.items() if k == "gone" or (k == "new" and kind == "armies")}
            if kind == "regions":
                new_alarms = [r for r in part.get("new") or [] if isinstance(r, dict) and any(r.get(f) for f in _CITY_ALARMS)]
                if new_alarms:
                    news["new"] = new_alarms
            if rows:
                news["changed"] = rows
            if news:
                kept[kind] = news
    if kept:
        out["our_faction"] = kept
    return out


def worth_a_call(
    changes: dict[str, Any], before: dict[str, Any], now: dict[str, Any], orders: list[dict[str, Any]],
) -> dict[str, Any]:
    """The part of `urgent_changes` for which a model is asked. A model that is asked still sees everything.

    Left out: garrisons, odds and strength of others that stand still and that no drafted order targets, and own armies
    that only recovered. In the recorded runs 30 calls had no other reason, and 2 of them changed an order.
    """
    targets = {o.get(k) for o in orders for k in ("target_cqi", "target_region_key")} - {None}
    out = dict(changes)
    tactical = (changes.get("notable_factions") or {}).get("tactical")
    if isinstance(tactical, dict):
        kept: dict[str, list[Any]] = {}
        for part, factions in tactical.items():
            for faction in factions:
                news = {k: faction[k] for k in _FACTION_FIELDS if k in faction}
                for kind, field in (("regs", "key"), ("armies", "cqi")):
                    rows = {
                        what: found for what, listed in (faction.get(kind) or {}).items()
                        if (found := [r for r in listed if r.get(field) in targets or (
                            kind == "armies" and (what != "changed" or "x" in r or "y" in r))])
                    }
                    if rows:
                        news[kind] = rows
                if news:
                    kept.setdefault(part, []).append({"key": faction.get("key"), **news})
        out.pop("notable_factions")
        if kept:
            out["notable_factions"] = {"tactical": kept}

    own = dict(changes.get("our_faction") or {})
    if isinstance(own.get("armies"), dict) and own["armies"].get("changed"):
        old, new = (_by_id((view.get("our_faction") or {}).get("armies"), "cqi") for view in (before, now))

        def weaker(cqi: Any) -> bool:
            pairs = [(old.get(cqi, {}).get(f), new.get(cqi, {}).get(f)) for f in ("men", "avg_strength_pct")]
            return any(b < a for a, b in pairs if isinstance(a, (int, float)) and isinstance(b, (int, float)))

        rows = [r for r in own["armies"]["changed"] if {"x", "y", "units"} & set(r) or weaker(r.get("cqi"))]
        own["armies"] = {k: v for k, v in {**own["armies"], "changed": rows}.items() if v}
        own = {k: v for k, v in own.items() if v}
        out.pop("our_faction")
        if own:
            out["our_faction"] = own
    return out
