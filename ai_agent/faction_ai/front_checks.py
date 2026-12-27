"""plan_ahead "early": correct a drafted turn front by front, with one small model call per front that changed.

The draft was planned by one model with the whole briefing. When the faction's turn starts, Python groups the armies
into fronts, finds what changed around each front and asks a small agent only where something did. An agent sees its
own armies and cities, everything near them, its drafted orders and the idea behind the draft. All agents run at the
same time. Armies that work together are always in the same front.

Pure functions: no game, disk or model access.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

from . import config, planner, prompt_format, two_part_turn
from .change_filter import army_changes, urgent_changes
from .plan_ahead import diff_view, idle_armies, is_drift

_COMPACT_JSON: dict[str, Any] = {"ensure_ascii": True, "separators": (",", ":")}
SAME_FRONT_TILES = 40.0  # one march: armies this close can support each other
MAX_AGENTS = 4
SEEN_TILES = 60.0  # what an agent is shown around its armies and cities
_NOT_FOR_FRONTS = ("- Memory & strategy", "- Economy & spending", "- Diplomacy & attitude", "- Ruler & faction identity")
_MAP_PATCH = re.compile(r"TACTICAL PATCH \(\w=([^)]*)\).*?(?=\n\s*\n|\nTACTICAL PATCH|\Z)", re.S)


def _xy(row: dict[str, Any]) -> tuple[float, float] | None:
    x, y = row.get("x"), row.get("y")
    return (float(x), float(y)) if isinstance(x, (int, float)) and isinstance(y, (int, float)) else None


def _near(row: dict[str, Any], places: list[tuple[float, float]]) -> float:
    here = _xy(row)
    return min((math.dist(here, p) for p in places), default=math.inf) if here else math.inf


def _own(view: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    return [r for r in (view.get("our_faction") or {}).get(kind) or [] if isinstance(r, dict)]


def split_fronts(before: dict[str, Any], now: dict[str, Any], orders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Groups of own armies. Every own army and city, also a lost one, belongs to exactly one front."""
    armies = {a["cqi"]: a for a in [*_own(before, "armies"), *_own(now, "armies")] if isinstance(a.get("cqi"), int)}
    root = {cqi: cqi for cqi in armies}

    def find(cqi: int) -> int:
        while root[cqi] != cqi:
            cqi = root[cqi]
        return cqi

    def join(ids: list[Any]) -> None:
        known = [find(i) for i in ids if i in root]
        for other in known[1:]:
            root[other] = known[0]
            known = [find(i) for i in known]

    rows = list(armies.values())
    for i, a in enumerate(rows):
        for b in rows[:i]:
            if (p := _xy(a)) and (q := _xy(b)) and math.dist(p, q) <= SAME_FRONT_TILES:
                join([a["cqi"], b["cqi"]])
    targets: dict[Any, list[Any]] = {}
    for order in orders:
        join([order.get("cqi"), order.get("target_cqi"), *(order.get("support_cqis") or [])])
        if order.get("cqi") is not None and (goal := order.get("target_cqi") or order.get("target_region_key")):
            targets.setdefault(goal, []).append(order["cqi"])
    for ids in targets.values():
        join(ids)

    groups: dict[int, set[int]] = {}
    for cqi in armies:
        groups.setdefault(find(cqi), set()).add(cqi)
    fronts = [{"cqis": cqis, "places": [p for c in cqis if (p := _xy(armies[c]))], "regions": set()} for cqis in groups.values()]
    for region in [*_own(before, "regions"), *_own(now, "regions")]:
        if fronts:
            min(fronts, key=lambda f: _near(region, f["places"]))["regions"].add(region.get("key"))
    return fronts


def _tactical(view: dict[str, Any]) -> list[dict[str, Any]]:
    listed = view.get("notable_factions") or {}
    return [f for f in (listed.get("tactical") or [] if isinstance(listed, dict) else listed) if isinstance(f, dict)]


def _others_for_front(
    view: dict[str, Any], front: dict[str, Any], fronts: list[dict[str, Any]], enemies: set[Any], targets: set[Any],
) -> list[dict[str, Any]]:
    """Enemies, and targets of drafted orders, with `dist` measured to this front instead of to the whole realm.

    The briefing's own `dist` also covers quiet cities without coordinates. Such a threat goes to the closest front.
    """
    out = []
    for faction in _tactical(view):
        def rows(kind: str, field: str) -> list[dict[str, Any]]:
            found = []
            for row in faction.get(kind) or []:
                if faction.get("key") not in enemies and row.get(field) not in targets:
                    continue
                dist = _near(row, front["area"])
                if min(fronts, key=lambda f: _near(row, f["area"])) is front and isinstance(row.get("dist"), (int, float)):
                    dist = min(dist, row["dist"])
                if dist <= SEEN_TILES or row.get(field) in targets:
                    found.append({**row, "dist": round(dist, 1)})
            return found
        armies, regs = rows("armies", "cqi"), rows("regs", "key")
        if armies or regs:
            out.append({"key": faction.get("key"), "rel": faction.get("rel"), "armies": armies, "regs": regs})
    return out


def _front_view(view: dict[str, Any], front: dict[str, Any]) -> dict[str, Any]:
    own = {**(view.get("our_faction") or {}),
           "armies": [a for a in _own(view, "armies") if a.get("cqi") in front["cqis"]],
           "regions": [r for r in _own(view, "regions") if r.get("key") in front["regions"]]}
    for field in ("interior_summary", "at_war_with"):  # an enemy's new `rel` is seen where that enemy stands
        own.pop(field, None)
    return {"our_faction": own}


def front_orders(front: dict[str, Any], orders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [o for o in orders if o.get("cqi") in front["cqis"]
            or (o.get("cqi") is None and o.get("region_key") in front["regions"])]


def _neighbours(before: dict[str, Any], now: dict[str, Any], places: list[tuple[float, float]]) -> list[dict[str, Any]]:
    """Other factions near the front, as they are now. A moved army also shows where the draft saw it."""
    old = {a["cqi"]: a for f in _tactical(before) for a in f.get("armies") or [] if a.get("cqi") is not None}
    seen: set[Any] = set()
    out = []
    for faction in _tactical(now):
        armies = []
        for army in faction.get("armies") or []:
            seen.add(army.get("cqi"))
            was = old.get(army.get("cqi"))
            if min(_near(army, places), _near(was or {}, places)) > SEEN_TILES:
                continue
            row = {k: v for k, v in army.items() if k != "reinf"}
            if was is None:
                row["new_since_draft"] = True
            elif (_xy(was), _xy(army)) != (None, None) and _xy(was) != _xy(army):
                row["was_at"] = [was.get("x"), was.get("y")]
            armies.append(row)
        regs = [{k: v for k, v in r.items() if k != "reinf"} for r in faction.get("regs") or [] if _near(r, places) <= SEEN_TILES]
        if armies or regs:
            out.append({**{k: faction[k] for k in ("key", "rel", "wars", "allies") if k in faction},
                        **({"armies": armies} if armies else {}), **({"regs": regs} if regs else {})})
    gone = [{"cqi": c, "name": a.get("name"), "was_at": [a.get("x"), a.get("y")]} for c, a in old.items()
            if c not in seen and _near(a, places) <= SEEN_TILES]
    return out + ([{"no_longer_visible": gone}] if gone else [])


def front_reports(
    before: dict[str, Any], now: dict[str, Any], *, orders: list[dict[str, Any]], problems: list[dict[str, Any]],
    holdings: dict[str, list[Any]],
) -> list[dict[str, Any]]:
    """One entry per front. `reasons` says why an agent is needed; without reasons its drafted orders stand.

    `before` and `now` are two_part_turn._military_view of the draft and of the faction's turn. `orders` are all drafted
    army orders, `problems` the ones that are impossible now ({"order", "reason"}). `holdings` is
    plan_ahead.changed_holdings of the full briefings: a view can also just stop listing a quiet city.
    """
    bad = [p.get("order") for p in problems]
    reports = []
    fronts = split_fronts(before, now, orders)
    known = {key for front in fronts for key in front["regions"]}
    if fronts:  # new armies in quiet cities that the view does not place on the map
        fronts[0]["regions"] |= {o["region_key"] for o in orders if o.get("region_key") and o["region_key"] not in known}
    cities = {r.get("key"): p for view in (before, now) for r in _own(view, "regions") if (p := _xy(r))}
    for front in fronts:
        front["area"] = [*front["places"], *(cities[k] for k in front["regions"] if k in cities)]
    enemies = {f.get("key") for view in (before, now) for f in _tactical(view) if f.get("rel") == "at_war"}
    for front in fronts:
        old, new = _front_view(before, front), _front_view(now, front)
        mine = front_orders(front, orders)
        targets = {o.get(k) for o in mine for k in ("target_cqi", "target_region_key")} - {None}
        for view, source in ((old, before), (new, now)):
            view["notable_factions"] = {"tactical": _others_for_front(source, front, fronts, enemies, targets)}
        plan = {"orders": mine}
        mine_now = {"cities": front["regions"], "armies": front["cqis"]}
        held = {k: ids for k, v in holdings.items() if (ids := [i for i in v if i in mine_now[k.split("_")[0]]])}
        news, _ = army_changes({**held, **diff_view(old, new, is_drift)}, old, new, plan)
        news = urgent_changes(news)
        for kind in ("regions", "armies"):
            news.get("our_faction", {}).get(kind, {}).pop("gone", None)  # real losses are in `held`
        news["our_faction"] = {k: v for k, v in (news.get("our_faction") or {}).items() if v}
        news = {k: v for k, v in news.items() if v}
        invalid = [p for p in problems if p.get("order") in mine]
        idle_before = {a["cqi"] for a in idle_armies(mine, old)}
        idle = [a for a in idle_armies([o for o in mine if o not in bad], new) if a["cqi"] not in idle_before]
        reasons = [*news, *(["impossible_orders"] if invalid else []), *(["free_armies"] if idle else [])]
        places = [p for r in [*new["our_faction"]["armies"], *new["our_faction"]["regions"]] if (p := _xy(r))]
        reports.append({
            "front": front, "reasons": reasons, "orders": mine, "problems": invalid, "idle": idle, "changes": news,
            "armies": new["our_faction"]["armies"], "regions": new["our_faction"]["regions"],
            "neighbours": _neighbours(before, now, places),
        })
    return reports


def share_out(reports: list[dict[str, Any]], limit: int = MAX_AGENTS) -> list[dict[str, Any]]:
    """The fronts that need an agent, the smallest ones put together until there are at most `limit`."""
    def size(report: dict[str, Any]) -> int:
        return len(json.dumps([report[k] for k in ("armies", "regions", "neighbours", "orders")], default=str))

    todo = [r for r in reports if r["reasons"]]
    while len(todo) > max(1, limit):
        todo.sort(key=size)
        a, b, *rest = todo
        changes: dict[str, Any] = {"parts": [*(a["changes"].get("parts") or [a["changes"]]), *(b["changes"].get("parts") or [b["changes"]])]}
        neighbours = a["neighbours"] + [n for n in b["neighbours"] if n not in a["neighbours"]]
        todo = [{
            "front": {**{k: a["front"][k] | b["front"][k] for k in ("cqis", "regions")},
                      "places": a["front"]["places"] + b["front"]["places"]},
            "reasons": sorted({*a["reasons"], *b["reasons"]}), "changes": changes, "neighbours": neighbours,
            **{k: a[k] + b[k] for k in ("orders", "problems", "idle", "armies", "regions")},
        }, *rest]
    return todo


def _own_changes(changes: dict[str, Any]) -> Any:
    """Changes to the faction itself. What others did is visible in the list of who is nearby."""
    if "parts" in changes:
        return [part for c in changes["parts"] if (part := _own_changes(c))]
    return {k: v for k, v in changes.items() if k != "notable_factions"}


def build_front_system_prompt() -> str:
    """The same for every front and turn, so that all calls can share the cached text."""
    rules = [line for line in two_part_turn._rule_lines() if not line.startswith(_NOT_FOR_FRONTS)]
    return "\n".join([
        planner.BASE_SYSTEM_ROLE, "",
        "You check the drafted orders of one front just before they are sent. The ruler planned the whole turn a short while "
        "ago with the full picture of the realm. Other factions have moved since then. Your message shows the front as it is "
        "now. Keep what still works and correct what no longer does, in the spirit of the ruler's plan.",
        "", 'If the drafted orders still fit, return {"keep_draft":true}. Otherwise return only what changes:',
        '{"orders":[...],"cancel":[...],"note":"One short sentence on what changed and why."}',
        "- `orders`: new or replacement orders for armies of this front. A new order for an army replaces its drafted "
        "orders; its drafted recruits stay unless you order other recruits for it or cancel the army.",
        "- `cancel`: army cqis, region keys (`raise_army` there) or faction keys (war declarations) whose drafted orders "
        "should not be sent.",
        "- Drafted orders you do not mention are sent as they are. Orders listed as not possible are dropped: that army does "
        "nothing this turn unless you give it a new order.",
        "", "Order types:", *two_part_turn._army_order_examples(),
        "", "Rules:", *rules, *planner.DIRECTED_MOVEMENT_RULES.splitlines(),
        "- War: attack only factions in `at_war_with`; an attack on anyone else is refused. `declare_war` only outside `at_war_with`. `break_treaty` cancels a treaty; trade and military access end by "
        "themselves on `declare_war`.",
    ])


def build_front_prompt(
    report: dict[str, Any], *, turn: Any, faction: dict[str, Any], intent: dict[str, Any], gold: int,
    elsewhere: list[dict[str, Any]], rules: list[str] | None = None, ascii_map: str = "",
) -> str:
    def section(title: str, value: Any) -> list[str]:
        return ["", f"=== {title} ===", value if isinstance(value, str) else json.dumps(value, **_COMPACT_JSON)] if value else []

    names = {a.get("name") for a in report["armies"]}
    armies, regions, neighbours = report["armies"], report["regions"], report["neighbours"]
    if config.COMPACT_PROMPT_TEXT:
        view = prompt_format.compact_facts({
            "our_faction": {"key": faction.get("key"), "armies": armies, "regions": regions},
            "notable_factions": {"tactical": neighbours},
        })
        armies, regions = view["our_faction"]["armies"], view["our_faction"]["regions"]
        neighbours = view["notable_factions"]["tactical"]
    patches = [m.group(0) for m in _MAP_PATCH.finditer(ascii_map) if m.group(1) in names]
    return "\n".join([
        f"=== TURN {turn}: {faction.get('name')} ({faction.get('key')}), ONE FRONT ===",
        f"At war with: {', '.join(faction.get('at_war_with') or []) or 'nobody'}.",
        f"Gold for recruitment on this front, drafted recruits included: about {gold}. It is not final; recruits that turn "
        "out too expensive are skipped.",
        *section("THE RULER'S PLAN", {k: v for k, v in intent.items() if v}),
        *section("DRAFTED ORDERS OF THIS FRONT", report["orders"]),
        *section("OF THESE, NOT POSSIBLE NOW (dropped unless you replace them)", report["problems"]),
        *section("ARMIES THAT CAN MOVE NOW AND HAVE NO ORDER", report["idle"]),
        *section("WHAT CHANGED HERE SINCE THE DRAFT", _own_changes(report["changes"])),
        *section("YOUR ARMIES NOW", armies),
        *section("YOUR CITIES HERE NOW", regions),
        *section("OTHERS NEARBY NOW (`was_at` = where the draft saw them)", neighbours),
        *section("SITUATION RULES THIS TURN", "\n".join(rules or [])),
        *section("ORDERS OF YOUR OTHER FRONTS", elsewhere),
        *section("TERRAIN", "\n\n".join(patches)),
    ])


def ruler_intent(plan: dict[str, Any], memory: dict[str, Any]) -> dict[str, Any]:
    """Why the draft looks the way it does, for agents that did not write it."""
    update = {**{k: memory.get(k) for k in ("current_goal", "plan_notes")}, **(plan.get("memory_update") or {})}
    strategy = memory.get("strategic_plan") or {}
    return {"summary": plan.get("thought_summary"), "goal": update.get("current_goal"), "notes": update.get("plan_notes"),
            "strategy": strategy.get("focus"), "avoid": strategy.get("avoid")}


def front_prompts(
    plan: dict[str, Any], before: dict[str, Any], now: dict[str, Any], *, orders: list[dict[str, Any]],
    problems: list[dict[str, Any]], holdings: dict[str, list[Any]], gold: int, turn: Any, memory: dict[str, Any],
    ascii_map: str, rules: list[str], quiet: bool = False,
) -> list[tuple[dict[str, Any], str]]:
    """(front report, prompt) for every agent that is needed; empty when the whole draft can stand.

    `quiet`: the fronts where nothing changed instead, one by one, in case something happens there later in the turn.
    """
    own = now.get("our_faction") or {}
    armies = max(1, len(own.get("armies") or []))
    rules = [r for r in rules if not r.startswith(two_part_turn._ECONOMY_SITUATIONS + two_part_turn._NOT_ARMY_SITUATIONS)]
    reports = front_reports(before, now, orders=orders, problems=problems, holdings=holdings)
    todo = [r for r in reports if not r["reasons"]] if quiet else share_out(reports)
    return [(report, build_front_prompt(
        report, turn=turn, faction=own, intent=ruler_intent(plan, memory), gold=int(gold * len(report["armies"]) / armies),
        elsewhere=[
            {k: o[k] for k in ("type", "cqi", "target_cqi", "target_region_key", "target_faction_key", "x", "y") if k in o}
            for o in orders if o not in report["orders"] and o.get("type") not in ("recruit_unit", "hold")],
        rules=rules, ascii_map=ascii_map,
    )) for report in todo]


def join_answers(plan: dict[str, Any], answers: list[tuple[dict[str, Any], dict[str, Any]]]) -> dict[str, Any]:
    """The agents' answers as one review of the draft. An agent cannot order armies of another front."""
    orders, cancel, notes = [], [], []
    for report, answer in answers:
        front = report["front"]
        for order in answer.get("orders") or []:
            if isinstance(order, dict) and (order.get("cqi") is None or order["cqi"] in front["cqis"]) and order not in (
                    o for o in orders if o.get("type") in ("declare_war", "break_treaty")):
                orders.append(order)
        own = {str(cqi) for cqi in front["cqis"]}  # a number is an army; names are cities or factions
        cancel += [c for c in answer.get("cancel") or [] if isinstance(c, (int, str)) and (str(c) in own or not str(c).isdigit())] \
            if isinstance(answer.get("cancel"), list) else []
        if isinstance(answer.get("note"), str) and answer["note"].strip():
            notes.append(answer["note"].strip())
    review: dict[str, Any] = {"orders": orders, "cancel": cancel}
    if notes:
        said = "At turn start: " + " ".join(notes)
        review["thought_summary"] = f"{plan.get('thought_summary') or ''} {said}".strip()
        turn_note = (plan.get("memory_update") or {}).get("turn_note")
        review["memory_update"] = {"turn_note": f"{turn_note or ''} {said}".strip()}
    if not orders and not cancel:
        review["keep_draft"] = True
    return review


def _attacked(delta: dict[str, Any]) -> set[Any]:
    return {o.get("cqi") for o in delta.get("committed_orders") or [] if str(o.get("type")).startswith("attack_")}


def split_followup(delta: dict[str, Any], fronts: list[dict[str, Any]]) -> list[tuple[int, dict[str, Any]]]:
    """What happened after the last orders, cut into one report per front that has something to decide.

    `delta` is the report the drafting session would get (run_turn._assess_step_and_build_delta), `fronts` the parts of the
    faction ({"cqis", "regions", "places"}). A front also gets a report when one of its land armies can still move. A new
    army joins the closest front. Returns (index of the front, its report).
    """
    if not fronts:
        return []
    changed = [a for a in delta.get("changed_armies") or [] if isinstance(a, dict)]
    known = {c for f in fronts for c in f["cqis"]}
    spots = {i: list(f.get("places") or []) for i, f in enumerate(fronts)}
    for army in changed:
        for i, front in enumerate(fronts):
            if army.get("cqi") in front["cqis"] and (here := _xy(army)):
                spots[i].append(here)

    def closest(row: dict[str, Any]) -> int:
        return min(spots, key=lambda i: _near(row, spots[i]))

    raised = set()
    for army in changed:
        if army.get("cqi") not in known:
            fronts[closest(army)]["cqis"].add(army["cqi"])
            raised.add(army["cqi"])
    regions = {key: i for i, f in enumerate(fronts) for key in f["regions"]}
    triggers = set(delta.get("triggers") or [])
    seen: dict[int, dict[str, list[Any]]] = {i: {} for i in spots}
    for kind, rows in (delta.get("new_visible") or {}).items():
        for row in rows:
            seen[closest(row)].setdefault(kind, []).append(row)
    fought = _attacked(delta) | {c.get("army_cqi") for c in delta.get("combat_updates") or []}

    out = []
    for i, front in enumerate(fronts):
        def mine(rows: Any, field: str = "cqi") -> list[Any]:
            return [r for r in rows or [] if isinstance(r, dict) and r.get(field) in front["cqis"]]

        refused = [r for r in delta.get("validation_rejected") or [] if (o := r.get("order") or {}).get("cqi") in front["cqis"]
                   or (o.get("cqi") is None and regions.get(o.get("region_key"), 0) == i)]
        armies = mine(changed)
        blocked = any(a.get("move_blocked") for a in armies)
        ended_short = [m for m in mine(delta.get("movement_outcomes")) if m.get("status") in ("blocked", "writer_rejected", "settlement_not_entered", "merged_into_city_army")]
        reasons = [name for name, there in (
            ("post_combat_or_siege", bool(fought & front["cqis"])),
            ("stuck_move", blocked or bool(ended_short)),
            ("validation_rejected", bool(refused)),
            ("support_staged", bool(mine(delta.get("support_staged")))),
            ("army_raised", bool(raised & front["cqis"])),
            ("movement_restored", any(a.get("can_move") and not a.get("movement_estimated") for a in armies)),
            ("new_visible", bool(seen[i])),
        ) if there and name in triggers]
        if any(a.get("can_move") and not a.get("is_navy") and (a.get("movement_estimated") or reasons) for a in armies):
            reasons.append("movement_left")  # nobody else would give this army its next order
        if not reasons:
            continue
        part = {"triggers": reasons, "treasury": delta.get("treasury"), **{key: rows for key, rows in (
            ("failed_orders", [r for r in delta.get("step_results") or [] if r.get("ok") is False and r.get("slot_name") is None]),
            ("validation_rejected", refused), ("combat_updates", mine(delta.get("combat_updates"), "army_cqi")),
            ("movement_outcomes", mine(delta.get("movement_outcomes"))), ("changed_armies", armies),
            ("support_staged", mine(delta.get("support_staged"))), ("new_visible", seen[i]),
            ("committed_orders", mine(delta.get("committed_orders"))), ("changed_since_plan", delta.get("changed_since_plan")),
        ) if rows}}
        if "stuck_move" in reasons and delta.get("ascii_map"):
            part["ascii_map"] = delta["ascii_map"]
        out.append((i, part))
    return out


def build_front_followup(part: dict[str, Any], *, step: int, max_steps: int, first_message: str = "") -> str:
    """`first_message`: the front's report from the start of the turn, for an agent that was not asked yet."""
    lines = planner.build_followup_prompt(part, step=step, max_steps=max_steps)
    if "movement_left" in part["triggers"]:
        lines = "MOVEMENT LEFT: an army with `can_move` true in `changed_armies` can still act this turn.\n" + lines
    text = (
        "The orders of all fronts were sent. Below is what happened on your front. `treasury` is shared by all fronts. Return "
        'only new orders for this front as {"orders":[...],"note":"..."}, or {"orders":[]} when nothing more is worth doing '
        "this turn.\n" + lines
    )
    return f"{first_message}\n\n{text}" if first_message else text


def drafting_session_note(review: dict[str, Any], problems: list[dict[str, Any]], skipped: list[dict[str, Any]]) -> str:
    """The drafting session did not see the agents' work; its next message starts with this."""
    done = {
        "changed_army_orders": review.get("orders"), "cancelled": review.get("cancel"),
        "impossible_army_orders": problems, "skipped_buildings_and_deals": skipped,
    }
    done = {k: v for k, v in done.items() if v}
    return "=== WHAT HAPPENED TO YOUR DRAFT AT TURN START ===\n" + (
        "Your front commanders corrected your army orders with the latest map. Everything else was sent as you drafted it.\n"
        + json.dumps(done, **_COMPACT_JSON) if done else "All your drafted orders were sent as they were.") + "\n\n"
