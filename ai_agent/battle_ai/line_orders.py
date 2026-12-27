"""Order lines from the model -> battle_bridge commands (one command per unit, last order per unit wins).

Accepted lines (labels from battle_prompt.BattleView; "all" = every own unit):
  PLAN: <text>                             kept and shown in the next prompt
  A move NE 100 (run/walk accepted too)    8 compass directions, metres (group keeps its shape)
  A to 12,05 [run|walk]                    map cell column,row (group keeps its shape, centred on the cell)
Every move runs: the words run/walk are accepted but ignored.
  A,B attack c                             visible enemy only
  A,B charge c                             the same, but hand to hand: units with bows do not stop to shoot
  A attack c via 24,05                     go to that cell first, then attack (or charge) from there
  A,B face E                               turn where they stand
  form [col,row] <dir> [gap <m>]           then the formation drawn in rows of unit letters and "."; units run to their
                                           places and each takes no new orders until it is in place
  A,B <formation> on|off                   own units that have it (abilities.py); their other order stays
  A,B use <ability>                        the same, for abilities with a duration and a recharge
  wait
One order per unit per reply (the first counts). An order equal to the unit's current one
(same target, destination within SAME_M) is not sent again. Routing units take no orders.
Everything else is rejected with a reason. Model output is data: only these verbs, own labels,
visible enemy labels, cells on the drawn map and bounded distances reach the game.
"""
from __future__ import annotations

import math
import re
from typing import Any

from ai_agent.battle_ai.abilities import plain
from ai_agent.battle_ai.battle_prompt import DIRS, BattleView

COORD_LIMIT = 950.0
MAX_DIST = 1000
GAP, GAP_MIN, GAP_MAX = 40.0, 15.0, 150.0  # metres between the centres of neighbours in a drawn formation
SAME_M = 20.0  # a new destination this close to the current one is the same order
_SEL = r"(all|[A-Z]{1,2}(?:\s*,\s*[A-Z]{1,2})*)"
_DIR = "(" + "|".join(sorted(DIRS, key=len, reverse=True)) + ")"
_CELL = r"(\d{1,2})\s*,\s*(\d{1,2})"
PATTERNS = [
    ("move", re.compile(_SEL + r"\s+(move|run|walk)\s+" + _DIR + r"\s+(\d{1,4})\s*m?", re.I)),
    ("to", re.compile(_SEL + r"\s+to\s+" + _CELL + r"(\s+run|\s+walk)?(?:,?\s+fac(?:e|ing)\s+" + _DIR + ")?", re.I)),
    ("attack", re.compile(_SEL + r"\s+(?:attack|charge)\s+([a-z]{1,2})(?:\s+via\s+" + _CELL + r")?")),
    ("face", re.compile(_SEL + r"\s+face\s+" + _DIR, re.I)),
]
_ABILITY = re.compile(_SEL + r"\s+(?:(?i:use)\s+)?(\S.*?)(?:\s+((?i:on|off)))?")  # the name must be one our units have
_ROW = re.compile(r"(?:\.|[A-Z]{1,2})(?:\s+(?:\.|[A-Z]{1,2}))*")
_FORM = re.compile(r"form(?:\s+" + _CELL + r")?\s+" + _DIR + r"(?:\s+gap\s+(\d{1,3})\s*m?)?\s*\[(.*)\]", re.I)


def dir_deg(d: str) -> float:
    return DIRS.index(d.upper()) * 45.0


def _clamp(v: float) -> float:
    return max(-COORD_LIMIT, min(COORD_LIMIT, v))


def _xz(u: dict[str, Any]) -> tuple[float, float]:
    return float(u["pos"]["x"]), float(u["pos"]["z"])


def drawn_slots(rows: list[list[dict[str, Any] | None]], at: tuple[float, float] | None, deg: float,
                gap: float) -> list[tuple[dict[str, Any], float, float]]:
    """(unit, x, z) for a drawn formation: front row first, left to right as seen facing deg (0 = north), None = empty.
    at = the middle of the front row; without it the units form around their own centre."""
    a = math.radians(deg)
    local = [(u, (i - (len(row) - 1) / 2) * gap, -r * gap) for r, row in enumerate(rows) for i, u in enumerate(row) if u]
    out = [(u, lx * math.cos(a) + lz * math.sin(a), -lx * math.sin(a) + lz * math.cos(a)) for u, lx, lz in local]
    if at is None:
        n = len(out)
        at = (sum(_xz(u)[0] - x for u, x, _ in out) / n, sum(_xz(u)[1] - z for u, _, z in out) / n)
    return [(u, _clamp(at[0] + x), _clamp(at[1] + z)) for u, x, z in out]


def _join_drawings(reply: str) -> list[str]:
    """Reply lines, with the rows drawn under a `form` line joined to it: 'form 12,05 N gap 40 [B A C / . D .]'."""
    out: list[str] = []
    head, rows = None, []
    for raw in reply.replace("```", "").splitlines() + [""]:
        line = raw.strip()
        if head is not None and _ROW.fullmatch(line):
            rows.append(" ".join(line.split()))
            continue
        if head is not None and (line or rows):  # a blank line before the first row is skipped
            out.append(f"{head} [{' / '.join(rows)}]")
            head, rows = None, []
        if re.match(r"form\b", line, re.I) and "[" not in line:
            head = line.rstrip(".:")
        elif line:
            out.append(line)
    return out + ([f"{head} []"] if head is not None else [])


def same_order(cmd: tuple[str, ...], cur: dict[str, Any] | None, target_key: str | None = None,
               on_via: bool = False) -> bool:
    """True when cmd repeats the unit's current order (nothing would change in the game).
    on_via: the unit is still on the way to its via point, so a plain attack would cut that short."""
    if not cur:
        return False
    if cmd[0] == "halt":
        return cur["verb"] == "halt"
    if cmd[0] == "attack_via":
        return (cur["verb"] == "attack" and target_key == cur["target"] and "via" in cur
                and (cmd[-1] == "1") == bool(cur.get("charge"))
                and math.hypot(float(cmd[3]) - cur["via"][0], float(cmd[4]) - cur["via"][1]) < SAME_M)
    if cmd[0] in ("attack", "charge"):
        return (cur["verb"] == "attack" and target_key == cur["target"] and not on_via
                and (cmd[0] == "charge") == bool(cur.get("charge")))
    if cmd[0] in ("move", "place") and cur["verb"] == "move":
        return (math.hypot(float(cmd[2]) - cur["x"], float(cmd[3]) - cur["z"]) < SAME_M
                and (cmd[-1] == "1") == bool(cur.get("run"))
                and (cmd[0] == "move" or abs((float(cmd[4]) - cur.get("face", -999) + 180) % 360 - 180) < 30))
    return False


def _take(new: dict[str, tuple[str, ...]], cmds: dict[str, tuple[str, ...]], view: BattleView,
          by_id: dict[str, dict[str, Any]]) -> int:
    """Add the orders that change something to cmds; returns how many repeat the unit's current order."""
    same = 0
    for uid, cmd in new.items():
        target = view.key(by_id[cmd[2]]) if cmd[0] in ("attack", "charge", "attack_via") and cmd[2] in by_id else None
        if same_order(cmd, view.orders.get(view.key(by_id[uid])), target, bool(by_id[uid].get("via"))):
            same += 1
        else:
            cmds[uid] = cmd
    return same


def _formation(line: str, m: re.Match | None, own: dict[str, dict[str, Any]], view: BattleView, ordered: set[str],
               forms: list[dict[str, Any]], bad: list[str]) -> dict[str, tuple[str, ...]] | None:
    """Orders for one drawn formation. Letters that cannot take part leave their place empty (noted in bad)."""
    if m is None or not re.search(r"[A-Z]", m[5]):
        bad.append(f"'{line}' (write: form 12,05 N gap 40, then rows of unit letters below it)")
        return None
    at = view.cell_center(int(m[1]), int(m[2])) if m[1] is not None else None
    if m[1] is not None and at is None:
        bad.append(f"'{line}' (cell {m[1]},{m[2]} is not on the map)")
        return None
    gap = min(GAP_MAX, max(GAP_MIN, float(m[4]))) if m[4] else GAP
    busy, used, skipped = view.forming(), set(), []
    rows: list[list[dict[str, Any] | None]] = []
    for text in m[5].split("/"):
        row: list[dict[str, Any] | None] = []
        for lab in text.split():
            u = own.get(lab)
            why = None if lab == "." else "no such unit" if u is None else "drawn twice" if lab in used else \
                "routing" if u.get("routing") or u.get("shattered") else \
                "still forming" if view.key(u) in busy else "already ordered" if u["id"] in ordered else ""
            if why:
                skipped.append(f"{lab} {why}")
            if why == "":
                used.add(lab)
            row.append(u if why == "" else None)
        rows.append(row)
    if skipped:
        bad.append(f"'{line}' ({', '.join(skipped)}{'; the rest done' if used else ''})")
    if not used:
        return None
    deg = dir_deg(m[3])
    new = {u["id"]: ("place", u["id"], f"{x:.0f}", f"{z:.0f}", f"{deg:.0f}", ".", "1")  # run into place
           for u, x, z in drawn_slots(rows, at, deg, gap)}
    forms.append({"ids": list(new), "gap": gap, "rows": [[u["id"] if u else None for u in row] for row in rows]})
    return new


def _ability(name: str, onoff: str | None, u: dict[str, Any], view: BattleView, by_id: dict[str, dict[str, Any]],
             cmds: dict[str, tuple[str, ...]], tick: float) -> str:
    """Add the command for one unit's formation or ability to cmds. Returns "" (done), "same" or why not."""
    ab, key = view.abilities, view.key(u)
    a = ab.find(key, name)
    if a is None:
        return "does not have it"
    if u.get("routing") or u.get("shattered"):
        return "routing"
    c = ab.cat[a]
    if c["toggle"]:
        if (ab.formation.get(key) == a) == (onoff != "off"):
            return "same"
        if any(k.startswith(u["id"] + " ") and ab.cat[x[2]]["toggle"] for k, x in cmds.items()):
            return "already changes its formation"
        order = cmds.get(u["id"])
        if c["static"] and onoff != "off" and (key in view.forming() or order or u.get("moving")):
            return "not yet in place, cannot move in it"
    else:
        if onoff == "off":
            return "ends by itself"
        wait = ab.ready_in(key, a, tick)
        if wait > 0:
            return f"ready in {wait:.0f}s"
        if c["enemies"] and c["range"] and not any(
                math.hypot(_xz(by_id[view.ids[e]])[0] - _xz(u)[0], _xz(by_id[view.ids[e]])[1] - _xz(u)[1]) <= c["range"]
                for e in view.visible if view.ids.get(e) in by_id):
            return f"no enemy within {c['range']:.0f}m"
    cmds[f"{u['id']} {a}"] = ("ability", u["id"], a)
    return ""


def parse(reply: str, view: BattleView, state: dict[str, Any]) -> dict[str, Any]:
    """Return {"cmds": {unit id: command}, "ok": lines, "bad": 'line (reason)', "unchanged": n, "plan": str|None}."""
    by_id: dict[str, dict[str, Any]] = {}
    for a in state.get("alliances", []):
        for r in a.get("armies", []):
            for u in r.get("units", []):
                by_id[u["id"]] = u
    own = {lab: by_id[i] for lab, i in view.ids.items() if lab.isupper() and i in by_id}
    visible = set(view.visible)
    cmds: dict[str, tuple[str, ...]] = {}
    ordered: set[str] = set()  # units that already got an order in this reply
    ok, bad = [], []
    unchanged, plan = 0, None
    forms: list[dict[str, Any]] = []
    ability_lines: list[tuple[str, str, str | None, list[str]]] = []  # handled last: they depend on the other orders
    for raw in _join_drawings(reply):
        line = raw.strip().rstrip(".")
        if line.upper().startswith("PLAN:"):
            plan = plan or line[5:].strip()[:200] or None
            continue
        if not line or line.lower() in ("wait", "orders:", "your orders:"):
            continue
        drawing = _FORM.fullmatch(line)
        if drawing or re.match(r"form\b", line, re.I):
            new = _formation(line, drawing, own, view, ordered, forms, bad)
            if new is None:
                continue
            ordered.update(new)
            unchanged += _take(new, cmds, view, by_id)
            ok.append(line)
            continue
        kind = m = None
        for kind, pat in PATTERNS:
            m = pat.fullmatch(line)
            if m:
                break
        if not m:
            m, kind = _ABILITY.fullmatch(line), "ability"
            if m and plain(m[2]) not in view.abilities.names():
                m = None
        if not m:
            bad.append(f"'{line}' (not an order)")
            continue
        every = m[1].lower() == "all"  # "all" skips routing units without a note
        labels = [lab for lab, u in own.items() if not (u.get("routing") or u.get("shattered"))] if every \
            else [s.strip() for s in m[1].split(",")]
        missing = [lab for lab in labels if lab not in own]
        if missing:
            bad.append(f"'{line}' (no unit of yours called {missing[0]})")
            continue
        if kind == "ability":
            ability_lines.append((line, m[2], m[3].lower() if m[3] else None, labels))
            continue
        busy = view.forming()
        if every:
            labels = [lab for lab in labels if view.key(own[lab]) not in busy]
        forming = [lab for lab in labels if view.key(own[lab]) in busy]
        labels = [lab for lab in labels if lab not in forming]
        routing = [lab for lab in labels if own[lab].get("routing") or own[lab].get("shattered")]
        twice = [lab for lab in labels if own[lab]["id"] in ordered]
        labels = [lab for lab in labels if lab not in routing and lab not in twice]
        notes = ([f"{','.join(forming)} still forming, wait until in place"] if forming else []) + \
                ([f"{','.join(routing)} routing, cannot take orders"] if routing else []) + \
                ([f"{','.join(twice)} already ordered, kept the first" if len(twice) > 1 else f"{twice[0]} already ordered, kept the first"] if twice else [])
        if not labels:
            bad.append(f"'{line}' ({'; '.join(notes) or 'all units still forming or routing'})")
            continue
        if notes:
            bad.append(f"'{line}' ({'; '.join(notes)}; the rest done)")
        units = [own[lab] for lab in labels]
        cx = sum(_xz(u)[0] for u in units) / len(units)
        cz = sum(_xz(u)[1] for u in units) / len(units)
        new: dict[str, tuple[str, ...]] = {}
        if kind == "move":
            dist = int(m[4])
            if not 0 < dist <= MAX_DIST:
                bad.append(f"'{line}' (distance must be 1..{MAX_DIST})")
                continue
            a = math.radians(dir_deg(m[3]))
            dx, dz = dist * math.sin(a), dist * math.cos(a)
            for u in units:
                x, z = _xz(u)
                new[u["id"]] = ("move", u["id"], f"{_clamp(x + dx):.0f}", f"{_clamp(z + dz):.0f}",
                                "1")  # every move runs
        elif kind == "to":
            target = view.cell_center(int(m[2]), int(m[3]))
            if target is None:
                bad.append(f"'{line}' (cell {m[2]},{m[3]} is not on the map)")
                continue
            for u in units:
                x, z = _xz(u)
                tx, tz = f"{_clamp(target[0] + x - cx):.0f}", f"{_clamp(target[1] + z - cz):.0f}"
                new[u["id"]] = ("move", u["id"], tx, tz, "1") if m[5] is None else \
                    ("place", u["id"], tx, tz, f"{dir_deg(m[5]):.0f}", ".", "1")
        elif kind == "face":  # turn where it stands (place at its own position)
            for u in units:
                x, z = _xz(u)
                new[u["id"]] = ("place", u["id"], f"{x:.0f}", f"{z:.0f}", f"{dir_deg(m[2]):.0f}", ".", "1")
        elif kind == "attack":
            if m[2] not in visible:
                bad.append(f"'{line}' ({m[2]} is not a visible enemy)")
                continue
            verb = "charge" if re.search(r"\bcharge\b", line) else "attack"
            at = None
            if m[3] is not None:
                at = view.cell_center(int(m[3]), int(m[4]))
                if at is None:
                    bad.append(f"'{line}' (cell {m[3]},{m[4]} is not on the map)")
                    continue
            for u in units:  # via: every unit goes through the same spot
                new[u["id"]] = (verb, u["id"], view.ids[m[2]], "1") if at is None else \
                    ("attack_via", u["id"], view.ids[m[2]], f"{at[0]:.0f}", f"{at[1]:.0f}", "1", "1" if verb == "charge" else "0")
        ordered.update(new)
        unchanged += _take(new, cmds, view, by_id)
        if line not in ok:
            ok.append(line)
    for line, name, onoff, labels in ability_lines:
        done, notes = 0, []
        for lab in labels:
            why = _ability(name, onoff, own[lab], view, by_id, cmds, float(state.get("tick") or 0))
            if why == "same":
                unchanged += 1
            elif why:
                notes.append(f"{lab} {why}")
            done += why in ("", "same")
        if notes and not (line.lower().startswith("all ") and done):  # "all": whoever has it
            bad.append(f"'{line}' ({'; '.join(notes)}{'; the rest done' if done else ''})")
        if done:
            ok.append(line)
    # a unit in a static formation has to leave it before it can carry out a new order
    leave: dict[str, tuple[str, ...]] = {}
    for uid, cmd in cmds.items():
        f = view.abilities.static_on(view.key(by_id[cmd[1]])) if cmd[0] != "ability" else None
        if f and not any(c[0] == "ability" and c[1] == uid and view.abilities.cat[c[2]]["toggle"] for c in cmds.values()):
            leave[f"{uid} {f}"] = ("ability", uid, f)
    cmds = {**leave, **{k: c for k, c in cmds.items() if c[0] == "ability"}, **{k: c for k, c in cmds.items() if c[0] != "ability"}}
    return {"cmds": cmds, "ok": ok, "bad": bad, "unchanged": unchanged, "plan": plan, "forms": forms}
