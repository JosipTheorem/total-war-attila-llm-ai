"""ASCII battlefield prompt for the LLM battle loop (one stateless call every ~3 s).

    python -m ai_agent.battle_ai.battle_prompt [state.json] [--side 1] [--army 2] [--mods <list>]

SYSTEM_PROMPT is the same for every call (rules + order lines). BattleView.prompt(state) draws the
whole battlefield fresh each call: north up, own units A B C, enemies a b c, allies 1 2 3, walls ##,
gates []. Enemies appear only when our alliance sees them (seen_by); the rest is "last seen".
Labels stay fixed for the whole battle (keyed by the unit's XML name, since ids shift).
"""
from __future__ import annotations

import argparse
import json
import math
import re
import string
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from ai_agent.battle_ai.abilities import Abilities  # noqa: E402

DIRS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
CELL_SIZES = (10, 15, 20, 25, 30, 40, 50, 75, 100, 150, 200)
MAX_COLS, MAX_ROWS = 36, 20
MARGIN = 2  # empty cells around the outermost units
FORMATIONS = ("line", "column", "square", "archers_front", "archers_back")
CONTACT_M = 40.0
IN_WAY_M = 25.0  # an enemy this close to the straight line of an order is "in the way"
TREND_S = 20.0  # losses and kills are shown over this many seconds
FORM_DONE_M, FORM_MAX_S = 25.0, 60.0  # a formation is done when every unit is this close to its place (or after this long)  # centres this close = the units are fighting each other
COMING_M, COMING_SPEED, COMING_DEG = 200.0, 2.0, 30.0  # enemy moving >= 2 m/s within 30 deg of a unit <= 200 m away
FIXED_CELL, FIXED_COLS, FIXED_ROWS = 20.0, 40, 24  # live loop map: 20 m cells, doubled until both armies fit
CROP_MARGIN, GAP_KEEP = 3, 2  # live map: empty cells drawn around the units; empty rows kept next to units in a gap

SYSTEM_PROMPT = """You command an army in a real-time Total War battle. Every 3 seconds you get a fresh picture of the whole battlefield and reply with orders.

MAP: top = north. Every cell is 2 characters wide; ". " is empty ground. Your units are CAPITAL letters (A, B, ...), enemy units small letters (a, b, ...), allied units digits (not yours to command). ## = wall, [] = gate. The size of one cell in metres is written above the map. Enemy units you cannot see are not drawn; units far outside the map area are only in the lists.

ORDERS: reply with order lines only, one per line, nothing else (max 12 lines):
A move NE 100          walk 100 m north-east (directions: N NE E SE S SW W NW)
A run NE 100           the same, running
A,B attack c           attack enemy unit c (only enemies drawn on the map)
A halt                 stop where it stands
A,B,C,D form line N    arrange these units around their centre, facing north
all form archers_front N
Formations: line, column, square (units face outwards), archers_front (missile units in front, the rest behind), archers_back (melee in front, missile units behind).
"all" means all your units. Units you do not order keep their last order. Reply "wait" to change nothing."""


_MAP_TEXT = ('MAP: top = north. Columns are numbered along the top, rows down the left side; "." is empty ground. '
             "Your units are CAPITAL letters (A, B, ...), enemy units small letters (a, b, ...), allied units digits "
             "(not yours to command). ## = wall, [] = gate. The size of one cell in metres is written above the map. "
             "Enemy units you cannot see are not drawn; units far outside the map area are only in the lists.")
_INTRO = ("You command an army in a real-time Total War battle. Every 3 seconds you get a fresh picture of the "
          "whole battlefield and reply with orders.")
_FORMS = ("Formations: line, column, square (units face outwards), archers_front (missile units in front, the rest "
          "behind), archers_back (melee in front, missile units behind).")

SYSTEM_PROMPT_CELLS = f"""{_INTRO}

{_MAP_TEXT}

ORDERS: reply with order lines only, one per line, nothing else (max 12 lines). A cell is written column,row:
A to 12,05                 walk to column 12, row 05
A to 12,05 run             the same, running
A,B attack c               attack enemy unit c (only enemies drawn on the map)
A halt                     stop where it stands
A,B,C,D form line 10,08 N  arrange these units centred on that cell, facing north (N NE E SE S SW W NW)
{_FORMS}
"all" means all your units. Units you do not order keep their last order. Reply "wait" to change nothing."""


GOALS = {
    "attacker": "GOAL: kill or rout the enemy army. You are the attacker in this battle, the enemy is the defender.",
    "defender": "GOAL: kill or rout the enemy army. You are the defender in this battle, the enemy is the attacker.",
}


PERSONA = ("You are a veteran general who has fought many battles. You command your army in person in a "
           "real-time Total War battle. Every 3 seconds your officers give you a fresh picture of the battlefield "
           "and you reply with your orders.")
PLAIN_INTRO = ("You command an army in a real-time Total War battle. Every 3 seconds you get a fresh picture of the "
               "battlefield and reply with orders.")


BEFORE_CONTACT = {
    "attacker": " The defender stays where it is and waits for you: nothing happens until you attack. When your units come close, its nearby units charge them.",
    "defender": " The attacker comes to you: its army marches at yours, and its units charge the first of your units they reach, from any side. Your units do not move to meet them on their own: a unit you have not ordered stays where it is and is hit facing the way it faces.",
}


PLANNER_INTRO = ("You are the general of an army in a real-time Total War battle. You are asked for a new plan about "
                 "every 40 seconds; your orders are carried out at once. Between your plans an officer watches every "
                 "3 seconds and adjusts orders only where the situation changed.")
SHOW_ALL = frozenset({"form", "attack", "charge", "pikes", "walls", "allies"})  # see BattleView.show


def order_lines(show: frozenset[str] = SHOW_ALL, width: float | None = None, abilities: str = "") -> str:
    """The order formats, only those that can be used now (show: BattleView.show). width: metres of our units' front.
    abilities: BattleView.ability_lines(), only what our living units have."""
    out = ["A to 12,05          go to column 12, row 05 (A to 12,05 facing N: and face north there)",
           "A move NE 100       go 100 m north-east (N NE E SE S SW W NW)"]
    if "attack" in show:
        out.append("A,B attack c        attack visible enemy unit c; missile units and elephants with ammo stop at their range and shoot")
        if "charge" in show:
            out.append("A,B charge c        go at c and fight hand to hand without stopping to shoot")
        out.append("A attack c via 24,05   go to column 24, row 05 first, then attack c from there without a new order: a way "
                   "around units in between" + (" (A charge c via 24,05 works too)" if "charge" in show else ""))
    out.append("A,B face E          turn to face east where they stand")
    if abilities:
        out.append(abilities)
    if "form" in show:
        out.append(f"""form 12,05 N gap 40    draw a formation in the rows below this line; the middle of the front row stands on 12,05 and it faces north:
B A C
. D .
Front row first, left to right as seen from behind; each letter is one unit, "." is an empty place, a shorter row is centred, any shape works. gap = metres between the centres of neighbours, sideways and between rows{f"; your units are about {width:.0f} m wide" if width else ""}. Without the cell they form where they stand. Each unit takes no new orders until it is in its place.""")
    out += ["Units ordered together in one line keep their shape while moving.", "Every unit runs when it moves.",
            '"all" means all your units. Routing units cannot take orders. ']
    return "\n".join(out)


def _world(role: str, intro: str, contact: bool, facts: str = "GAME FACTS:", show: frozenset[str] = SHOW_ALL) -> str:
    """Intro, goal, map legend and game facts: shared by the order prompt and the planner prompt."""
    goal = GOALS[role] + ("" if contact else BEFORE_CONTACT.get(role, ""))
    allies = ", allied units digits (not yours to command)" if "allies" in show else ""
    walls = " ## = wall, [] = gate." if "walls" in show else ""
    pikes = " and pikes" if "pikes" in show else ""
    return f"""{intro}

{goal}

MAP: top = north, the size of one cell is written above the map. Columns are numbered along the top, rows down the left side; "." is empty ground. Your units are CAPITAL letters (A, B, ...), enemy units small letters (a, b, ...){allies}.{walls} Enemy units you cannot see are not drawn. Units outside the map are in the lists with distance and direction.
Every unit of yours shows its current order. Units keep their order until you change it; a unit stands still when it reaches its destination.
"fighting b 8m, c 25m" = in melee with those units, nearest first (distance between unit centres); "coming: g 60m" = enemy g is closing in on that unit; "in the way: e 80m ahead" = enemy e stands near the straight line of that unit's order.

{facts}
- Move and attack orders go in a straight line, through anything in between.
- A unit in melee fights whatever is next to it. Changing its attack target makes it turn and walk away from that fight.
- Units in melee cannot walk away cleanly; moving them away or through enemies gets them hit in the back.
- Attacks into the flank or rear break enemy morale fast.
- Archers and horse archers lose in melee.
- Cavalry hits hardest charging a flank or rear and weakens in a long melee.
- Spears{pikes} are strong against cavalry.
- Losing the general lowers the morale of the whole army.

"""


def live_system_prompt(role: str = "attacker", persona: bool = False, contact: bool = False,
                       follow_plan: bool = False, show: frozenset[str] = SHOW_ALL, width: float | None = None,
                       abilities: str = "") -> str:
    """contact: the armies have clashed (the before-contact line is dropped from then on).
    follow_plan: a planner's GENERAL'S PLAN is shown in the picture; reply order lines only."""
    world = _world(role, PERSONA if persona else PLAIN_INTRO, contact,
                   "WHAT YOU KNOW FROM EXPERIENCE:" if persona else "GAME FACTS:", show)
    head = ("REPLY: the general's orders are already given (GENERAL'S PLAN at the top of the picture). Change an "
            "order only where the situation changed since then. Order lines, one per line, at most one order per unit:"
            if follow_plan else
            'REPLY: first a line "PLAN: <your plan in a few words>", then order lines, one per line, at most one order per unit:')
    tail = ('Nothing else: if nothing should change, reply "wait".' if follow_plan else
            "Nothing else: if nothing should change, reply with the PLAN line only.")
    return world + head + "\n" + order_lines(show, width, abilities) + tail


def planner_system_prompt(role: str = "attacker", contact: bool = False, show: frozenset[str] = SHOW_ALL,
                          width: float | None = None, abilities: str = "") -> str:
    return (_world(role, PLANNER_INTRO, contact, show=show)
            + 'REPLY: first one or two lines "PLAN: <what you intend and why, short>", then order lines, one per line, '
            "at most one order per unit:\n" + order_lines(show, width, abilities)
            + "Units you do not order keep their current order. Nothing else.")


SYSTEM_PROMPT_LIVE = live_system_prompt("attacker")


# ---------- unit description ----------
def short_name(unit_type: str | None) -> str:
    """att_rom_legio_comitatenses -> legio comitatenses (drop the game and faction prefix)."""
    parts = (unit_type or "?").split("_")
    if len(parts) > 2 and len(parts[0]) <= 4 and len(parts[1]) <= 4:
        parts = parts[2:]
    return " ".join(parts)[:24]


def role(u: dict[str, Any], classes: dict[str, str]) -> str:
    """Battle role from the unit's class in the game data, engine flags as fallback.
    Never from ammo alone: javelin infantry and throwing-axe berserkers carry ammo too."""
    cls = classes.get(u.get("type") or "", "")
    if str(u.get("type") or "").startswith("att_shp_"):
        return "ship"
    if "artillery" in cls or u.get("art"):
        return "artillery"
    if "missile_cav" in cls:
        return "horse archers"
    if "missile" in cls or "ranger" in cls:
        return "missile"
    if "elephant" in cls or "mumakil" in cls:
        return "elephants"
    if "pike" in cls:
        return "pikes"
    if "spear" in cls:
        return "spears" if not u.get("cav") else "cavalry"
    if "cav" in cls or "warg" in cls or "chariot" in cls or u.get("cav"):
        return "cavalry"
    return "melee inf" if cls or u.get("inf") else "infantry"


def bearing_dir(deg: float | None) -> str:
    return DIRS[round((deg or 0) / 45) % 8]


def direction(dx: float, dz: float) -> str:
    """Compass direction of (dx, dz): +z = north, +x = east (same frame as client.formation_slots)."""
    return bearing_dir(math.degrees(math.atan2(dx, dz)) % 360)


def _xz(u: dict[str, Any]) -> tuple[float, float]:
    p = u.get("pos") or {}
    return float(p.get("x") or 0), float(p.get("z") or 0)


def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _label(i: int, alphabet: str) -> str:
    return alphabet[i] if i < len(alphabet) else alphabet[i // len(alphabet) - 1] + alphabet[i % len(alphabet)]


# ---------- the view ----------
class BattleView:
    """Draws one side's picture of the battle. Keep one instance per commander for the whole battle."""

    def __init__(self, own_alliance: int = 1, own_army: int | None = None, classes: dict[str, str] | None = None,
                 numbered: bool = False, cell: float | None = None, generals: set[str] | None = None,
                 abilities: Abilities | None = None):
        self.numbered = numbered  # column numbers on top, row numbers on the left (cells are 3 chars wide)
        self.fixed_cell = cell  # fixed cell size + FIXED_COLS x FIXED_ROWS map (live loop); None = fit the units
        self.center: tuple[float, float] | None = None  # map centre, moved only when a unit leaves the map
        self.cell_used: float | None = None
        self.orders: dict[str, dict[str, Any]] = {}  # own unit key -> current order {verb, x, z, run, target}
        self.plan: str | None = None
        self.general_plan: str | None = None  # the background planner's plan (replaces the model's own PLAN)
        self.general_plan_tick = 0.0
        self.general_plan_grid: tuple[float, float, float, int, int] | None = None  # map the plan's cells refer to
        self.hist: dict[str, list[tuple[float, float, float]]] = {}  # unit key -> [(tick, men, kills)], last ~30 s
        self._trend: dict[str, str] = {}
        self.half_visible = False  # at least half of the living enemy units were in sight at the last prompt
        self.routing: set[str] = set()  # own and visible enemy units routing at the last prompt
        self.contact = False  # set once any own unit is within CONTACT_M of a visible enemy; stays set
        self.nearest_enemy_m = math.inf  # closest visible enemy to any own unit at the last prompt
        self.generals = generals or set()  # XML script names of general units (from the battle XML)
        self.abilities = abilities or Abilities({})  # formations and abilities of our units
        self.drawings: list[dict[str, Any]] = []  # drawn formations: rows of unit keys, gap, ordered places
        self.formations: list[dict[str, Any]] = []  # {"keys": unit keys, "tick": start}: units wait until in place
        self.enemy_start: tuple[float, float] | None = None  # centre of the enemy army at the first prompt
        self.prev: dict[str, tuple[float, float, float]] = {}  # unit key -> (x, z, tick) at the last prompt
        self._tick = 0.0
        self.grid: tuple[float, float, float, int, int] | None = None  # x0, z_top, cell, rows, cols of the last map
        self.own_alliance = own_alliance
        self.own_army = own_army
        self.classes = classes or {}
        self.labels: dict[str, str] = {}  # unit key -> label
        self.counts = {"own": 0, "ally": 0, "enemy": 0}
        self.last_seen: dict[str, dict[str, Any]] = {}  # enemy key -> {x, z, tick}
        self.ids: dict[str, str] = {}  # label -> current unit id (refreshed every prompt, for the order parser)
        self.visible: list[str] = []  # enemy labels drawn in the last prompt (attack targets)

    def side(self, u: dict[str, Any]) -> str:
        a, r, _ = u["id"].split(".")
        if int(a) != self.own_alliance:
            return "enemy"
        return "own" if self.own_army is None or int(r) == self.own_army else "ally"

    @staticmethod
    def key(u: dict[str, Any]) -> str:
        """Stable unit key: XML name (ids are slot indices and shift when a unit leaves)."""
        return u.get("name") or u["id"]

    def label(self, u: dict[str, Any], side: str) -> str:
        key = self.key(u)
        if key not in self.labels:
            alphabet = {"own": string.ascii_uppercase, "enemy": string.ascii_lowercase, "ally": "123456789"}[side]
            self.labels[key] = _label(self.counts[side], alphabet)
            self.counts[side] += 1
        return self.labels[key]

    def prompt(self, state: dict[str, Any], last_result: str | None = None) -> str:
        groups: dict[str, list[dict[str, Any]]] = {"own": [], "ally": [], "enemy": [], "hidden": []}
        tick = float(state.get("tick") or 0)
        all_units = [u for a in state.get("alliances", []) for r in a.get("armies", []) for u in r.get("units", [])]
        for u in all_units:  # label every unit in roster order first, so labels do not depend on visibility
            self.label(u, self.side(u))
        self.ids = {}
        for u in all_units:
            if (u.get("men") or 0) <= 0:
                continue
            side = self.side(u)
            lab = self.label(u, side)
            self.ids[lab] = u["id"]
            seen = self.own_alliance in [int(a) for a in u.get("seen_by") or []]
            if side == "enemy" and not seen:
                groups["hidden"].append(u)
                continue
            if side == "enemy":
                x, z = _xz(u)
                self.last_seen[u.get("name") or u["id"]] = {"x": x, "z": z, "tick": tick}
            groups[side].append(u)
        self.visible = [self.label(u, "enemy") for u in groups["enemy"]]
        self._by_key = {self.key(u): u for u in all_units}
        self._tick = tick
        foes = groups["enemy"] + groups["hidden"]
        if self.enemy_start is None and foes:
            self.enemy_start = (sum(_xz(u)[0] for u in foes) / len(foes), sum(_xz(u)[1] for u in foes) / len(foes))
        self._update_formations(tick, groups["enemy"])
        self.half_visible = bool(groups["enemy"]) and len(groups["enemy"]) >= len(groups["hidden"])
        self.routing = {self.key(u) for u in groups["own"] + groups["enemy"] if u.get("routing") or u.get("shattered")}
        self.nearest_enemy_m = min((_dist(_xz(o), _xz(e)) for o in groups["own"] for e in groups["enemy"]),
                                   default=math.inf)  # closest visible enemy to any own unit
        self.contact = self.contact or self.nearest_enemy_m <= CONTACT_M
        self._heading = self._headings(groups)
        self._groups, self._forts = groups, any((b.get("health") or 0) > 0 for b in state.get("buildings") or [])
        self._trend = self._trends(groups, tick)
        drawn = self._map(state, groups)
        lines = [self._header(state, groups), drawn + self._drawn_formations(), self._own(groups)]
        if groups["ally"]:
            lines.append(self._others("ALLIED UNITS (not yours)", groups["ally"], groups))
        lines.append(self._others("ENEMY UNITS (visible)", groups["enemy"], groups) if groups["enemy"]
                     else "ENEMY UNITS: none visible." + self._deployed())
        if groups["hidden"]:
            lines.append(self._hidden(groups, tick))
        self.prev = {self.key(u): (*_xz(u), tick) for u in all_units if (u.get("men") or 0) > 0}
        if last_result:
            lines.append(f"LAST ORDERS: {last_result}")
        lines.append("Your orders:")
        return "\n\n".join(lines)

    def show(self, general: bool = False) -> frozenset[str]:
        """What the order prompt has to explain right now (from the last prompt's picture)."""
        own = [u for u in self._groups["own"] if self.key(u) not in self.routing]
        out = set()
        if general or not self.contact or self.general_plan is None:  # in the fight only the general re-forms
            out.add("form")
        if general or self.visible:
            out.add("attack")
            if any((u.get("ammo") or 0) > 0 for u in own):
                out.add("charge")
        if any(role(u, self.classes) == "pikes" for u in own):
            out.add("pikes")
        if self._forts:
            out.add("walls")
        if self._groups["ally"]:
            out.add("allies")
        return frozenset(out)

    def ability_lines(self) -> str:
        """Order formats and texts of the formations and abilities our fighting units have now."""
        return self.abilities.explain([self.key(u) for u in self._groups["own"] if self.key(u) not in self.routing], self._tick)

    def unit_width(self) -> float | None:
        """Median ordered front of our foot units in metres."""
        w = sorted(u["width"] for u in self._groups["own"] if u.get("width") and not u.get("cav"))
        return w[len(w) // 2] if w else None

    # --- parts ---
    def _header(self, state: dict[str, Any], g: dict[str, list[dict[str, Any]]]) -> str:
        men = lambda us: sum(u.get("men") or 0 for u in us)
        start = sum(u.get("men_start") or 0 for u in g["own"])
        n_enemy = len(g["enemy"]) + len(g["hidden"])
        out = (f"TIME {float(state.get('tick') or 0):.0f}s | your men {men(g['own']):.0f}/{start:.0f}"
               + (f" | allies {men(g['ally']):.0f}" if g["ally"] else "")
               + f" | enemy visible {men(g['enemy']):.0f} men in {len(g['enemy'])} of {n_enemy} units")
        if state.get("phase") not in (None, "Deployed"):
            out += f" | phase {state['phase']}"
        if self.general_plan:
            age = float(state.get("tick") or 0) - self.general_plan_tick
            out += f"\nGENERAL'S PLAN (made {age:.0f}s ago):\n{self._regrid(self.general_plan, self.general_plan_grid)}"
        elif self.plan:
            out += f"\nYOUR PLAN: {self.plan}"
        return out

    def _map(self, state: dict[str, Any], g: dict[str, list[dict[str, Any]]]) -> str:
        # Bounds from own + visible enemy units; allies are drawn only if they fall inside.
        # Routing units are left out, so a fleeing unit cannot drag the map (and every cell meaning) away.
        steady = lambda u: not (u.get("routing") or u.get("shattered"))
        pts = ([_xz(u) for k in ("own", "enemy") for u in g[k] if steady(u)]
               or [_xz(u) for k in ("own", "enemy") for u in g[k]] or [_xz(u) for u in g["ally"]] or [(0.0, 0.0)])
        xs, zs = [p[0] for p in pts], [p[1] for p in pts]
        if self.fixed_cell:  # smallest of 20/40/80/160 m cells that fits our army and the visible enemies
            cols, rows = FIXED_COLS, FIXED_ROWS
            cell = next((c for c in (self.fixed_cell * k for k in (1, 2, 4, 8))
                         if max(xs) - min(xs) <= (cols - 2) * c and max(zs) - min(zs) <= (rows - 2) * c),
                        self.fixed_cell * 8)
            inside = self.center is not None and all(
                abs(x - self.center[0]) <= (cols / 2 - 1) * cell and abs(z - self.center[1]) <= (rows / 2 - 1) * cell
                for x, z in pts)
            if not inside or cell != self.cell_used:  # otherwise the map stays put, so cells keep their meaning
                cx, cz = (min(xs) + max(xs)) / 2, (min(zs) + max(zs)) / 2
                self.center, self.cell_used = (round(cx / cell) * cell, round(cz / cell) * cell), cell
            x0, z_top = self.center[0] - cols * cell / 2, self.center[1] + rows * cell / 2
        else:
            span_x, span_z = max(xs) - min(xs), max(zs) - min(zs)
            cell = next((s for s in CELL_SIZES if span_x / s + 1 + 2 * MARGIN <= MAX_COLS
                         and span_z / s + 1 + 2 * MARGIN <= MAX_ROWS), CELL_SIZES[-1])
            cols = min(MAX_COLS, int(span_x / cell) + 1 + 2 * MARGIN)
            rows = min(MAX_ROWS, int(span_z / cell) + 1 + 2 * MARGIN)
            x0 = (min(xs) + max(xs)) / 2 - cols * cell / 2  # centre the units in the grid
            z_top = (min(zs) + max(zs)) / 2 + rows * cell / 2
        grid = [[". "] * cols for _ in range(rows)]
        self.grid = (x0, z_top, float(cell), rows, cols)

        def cell_of(x: float, z: float) -> tuple[int, int]:
            return int((z_top - z) // cell), int((x - x0) // cell)

        for b in state.get("buildings") or []:  # fortifications under the units
            if (b.get("health") or 0) <= 0:
                continue
            p = b.get("pos") or b.get("anchor") or {}
            r, c = cell_of(float(p.get("x") or 0), float(p.get("z") or 0))
            if 0 <= r < rows and 0 <= c < cols:
                grid[r][c] = "[]" if "gate" in str(b.get("name")) else "##"
        taken: set[tuple[int, int]] = set()
        for k in ("own", "ally", "enemy"):
            for u in g[k]:
                x, z = _xz(u)
                r, c = cell_of(x, z)
                if not (0 <= r < rows and 0 <= c < cols):
                    continue  # outside the drawn area (e.g. a far ally): listed only, never clamped to the edge
                spot = next((s for s in sorted(((r + dr, c + dc) for dr in (-1, 0, 1) for dc in (-1, 0, 1)),
                                               key=lambda s: (s != (r, c), abs(s[0] - r) + abs(s[1] - c)))
                             if 0 <= s[0] < rows and 0 <= s[1] < cols and s not in taken), None)
                if spot is None:
                    continue  # crowded: the unit list still has it
                taken.add(spot)
                grid[spot[0]][spot[1]] = self.label(u, k).ljust(2)
        if self.numbered and self.fixed_cell:
            return self._cropped(grid, cell, rows, cols)
        if self.numbered:
            head = "    " + "".join(f"{c:02d} " for c in range(cols))
            body = "\n".join(f"{r:02d}  " + "".join(f"{v.strip() or '.':<3}" for v in row) for r, row in enumerate(grid))
            return (f"MAP (north up, 1 cell = {cell:g} m, {cols} columns x {rows} rows)\n"
                    f"{head.rstrip()}\n" + "\n".join(l.rstrip() for l in body.splitlines()))
        border = "+" + "-" * (cols * 2) + "+"
        body = "\n".join("|" + "".join(row) + "|" for row in grid)
        return (f"MAP (north up, 1 cell = {cell} m, {cols * cell} x {rows * cell} m shown)\n"
                f"{border}\n{body}\n{border}")

    @staticmethod
    def _cropped(grid: list[list[str]], cell: float, rows: int, cols: int) -> str:
        """Print only the part of the full grid that has something on it, plus CROP_MARGIN empty cells around it.
        Inside, a run of empty rows further than GAP_KEEP rows from anything becomes one line. Cell numbers stay
        those of the full grid, so orders and the planner's cells mean the same ground either way."""
        full = [(r, c) for r in range(rows) for c in range(cols) if grid[r][c].strip() not in ("", ".")]
        if not full:
            full = [(0, 0), (rows - 1, cols - 1)]
        r0, r1 = max(0, min(r for r, _ in full) - CROP_MARGIN), min(rows - 1, max(r for r, _ in full) + CROP_MARGIN)
        c0, c1 = max(0, min(c for _, c in full) - CROP_MARGIN), min(cols - 1, max(c for _, c in full) + CROP_MARGIN)
        used = {r for r, _ in full}
        lines = [f"MAP (north up, 1 cell = {cell:g} m; the field is columns 00-{cols - 1:02d}, rows 00-{rows - 1:02d}; "
                 f"only the part with units is drawn, the rest is empty ground)",
                 ("    " + "".join(f"{c:02d} " for c in range(c0, c1 + 1))).rstrip()]
        skipped: list[int] = []
        for r in range(r0, r1 + 1):
            if min(abs(r - u) for u in used) > GAP_KEEP and min(used) < r < max(used):
                skipped.append(r)
                continue
            if len(skipped) >= 3:
                lines.append(f"    ~~ rows {skipped[0]:02d}-{skipped[-1]:02d} empty ({len(skipped) * cell:g} m) ~~")
            else:  # too short to be worth a line: draw them
                lines += [f"{s:02d}  " + "".join(f"{v.strip() or '.':<3}" for v in grid[s][c0:c1 + 1]).rstrip()
                          for s in skipped]
            skipped = []
            lines.append(f"{r:02d}  " + "".join(f"{v.strip() or '.':<3}" for v in grid[r][c0:c1 + 1]).rstrip())
        return "\n".join(lines)

    def cell_center(self, col: int, row: int) -> tuple[float, float] | None:
        """World (x, z) of a map cell from the last prompt, or None outside the map."""
        if self.grid is None:
            return None
        x0, z_top, cell, rows, cols = self.grid
        if not (0 <= col < cols and 0 <= row < rows):
            return None
        return x0 + (col + 0.5) * cell, z_top - (row + 0.5) * cell

    def cell_of(self, x: float, z: float) -> tuple[int, int] | None:
        """(col, row) of a world point on the last map, or None when it is off the map."""
        if self.grid is None:
            return None
        x0, z_top, cell, rows, cols = self.grid
        col, row = int((x - x0) // cell), int((z_top - z) // cell)
        return (col, row) if 0 <= col < cols and 0 <= row < rows else None

    def _regrid(self, text: str, grid: tuple[float, float, float, int, int] | None) -> str:
        """Rewrite 'col,row' cells written on an older map so they name the same ground on the current map."""
        if grid is None or grid == self.grid:
            return text
        x0, z_top, cell, rows, cols = grid

        def fix(m: re.Match) -> str:
            col, row = int(m[1]), int(m[2])
            if not (0 <= col < cols and 0 <= row < rows):
                return m[0]
            return self._where(x0 + (col + 0.5) * cell, z_top - (row + 0.5) * cell)

        return re.sub(r"(?<![\d.])(\d{1,2}),(\d{1,2})(?![\d.])", fix, text)

    def _trends(self, g: dict[str, list[dict[str, Any]]], tick: float) -> dict[str, str]:
        """unit key -> '-24 men, +3 kills in 20s' (own and visible enemy units; empty when nothing changed)."""
        out = {}
        for u in g["own"] + g["enemy"]:
            k = self.key(u)
            h = [e for e in self.hist.get(k, []) if e[0] >= tick - TREND_S - 10] + [
                (tick, float(u.get("men") or 0), float(u.get("kills") or 0))]
            self.hist[k] = h
            past = [e for e in h if e[0] <= tick - TREND_S] or h[:1]
            t0, men0, kills0 = past[-1]
            lost, killed = men0 - h[-1][1], h[-1][2] - kills0
            if tick > t0 and (lost >= 1 or killed >= 1):
                out[k] = f"-{lost:.0f} men, +{killed:.0f} kills in {min(TREND_S, tick - t0):.0f}s"
        return out

    def _deployed(self) -> str:
        ctr = self._army_centre()
        if self.enemy_start is None or ctr is None:
            return ""
        d = _dist(ctr, self.enemy_start)
        return (f" Enemy army deployed about {round(d / 50) * 50:.0f} m "
                f"{direction(self.enemy_start[0] - ctr[0], self.enemy_start[1] - ctr[1])} of your army.")

    def _update_formations(self, tick: float, foes: list[dict[str, Any]]) -> None:
        """Free each unit of a formation once it is in its place, a visible enemy is within CONTACT_M of it,
        it is dead or routing, or the formation took too long."""
        keep = []
        for f in self.formations:
            if tick - f["tick"] >= FORM_MAX_S:
                continue
            left = set()
            for k in f["keys"]:
                u, o = self._by_key.get(k), self.orders.get(k, {})
                if not u or (u.get("men") or 0) <= 0 or u.get("routing") or u.get("shattered") or o.get("verb") != "move":
                    continue
                if any(_dist(_xz(u), _xz(e)) <= CONTACT_M for e in foes):
                    continue  # attacked on the way: it must be able to take orders
                if _dist(_xz(u), (o["x"], o["z"])) >= FORM_DONE_M:
                    left.add(k)
            if left:
                keep.append({**f, "keys": left})
        self.formations = keep

    def _drawn_formations(self) -> str:
        """The formations still standing as drawn, with their true spacing (20 m cells make even gaps look uneven).
        A unit that got another place, an attack order, or routs leaves its spot empty."""
        out = []
        for d in self.drawings:
            def holds(k: str | None) -> bool:
                o, u = self.orders.get(k, {}), self._by_key.get(k)
                return bool(k and u and (u.get("men") or 0) > 0 and k not in self.routing and o.get("verb") == "move"
                            and _dist((o["x"], o["z"]), d["at"][k]) < 10)
            d["rows"] = [[k if holds(k) else None for k in row] for row in d["rows"]]
            if sum(k is not None for row in d["rows"] for k in row) >= 2:
                rows = "\n".join(" ".join(self.labels[k] if k else "." for k in row) for row in d["rows"])
                out.append(f"\n\nYOUR FORMATION, neighbours {d['gap']:.0f} m apart (true distance; the map rounds to its cells, "
                           f"so even gaps can look like holes there):\n{rows}")
        self.drawings = [d for d in self.drawings if sum(k is not None for row in d["rows"] for k in row) >= 2]
        return "".join(out)

    def forming(self) -> set[str]:
        """Keys of own units still walking into a formation (they take no new orders)."""
        return {k for f in self.formations for k in f["keys"]}

    def _army_centre(self) -> tuple[float, float] | None:
        own = [u for u in self._by_key.values() if self.side(u) == "own" and (u.get("men") or 0) > 0]
        if not own:
            return None
        return sum(_xz(u)[0] for u in own) / len(own), sum(_xz(u)[1] for u in own) / len(own)

    def _where(self, x: float, z: float) -> str:
        """'12,05' on the map, else '300m NE of your army'."""
        c = self.cell_of(x, z)
        if c:
            return f"{c[0]:02d},{c[1]:02d}"
        ctr = self._army_centre() or (0.0, 0.0)
        return f"{_dist(ctr, (x, z)):.0f}m {direction(x - ctr[0], z - ctr[1])} of your army"

    def order_text(self, u: dict[str, Any]) -> str:
        o = self.orders.get(self.key(u))
        if not o:
            return "order: none"
        if o["verb"] == "halt":
            return "order: halt"
        if o["verb"] == "attack":
            t = self._by_key.get(o["target"])
            lab = self.labels.get(o["target"], "?")
            word = "charge" if o.get("charge") else "attack"
            if t is None or (t.get("men") or 0) <= 0:
                return f"order: {word} {lab} (gone)"
            since = [f"since {self._tick - o['tick']:.0f}s"] if "tick" in o else []
            if "dist" in o:
                since.append(f"{lab} was {o['dist']:.0f}m away, now {_dist(_xz(u), _xz(t)):.0f}m")
            if u.get("via") and "via" in o:  # read back from the game: still on the first leg
                since.insert(0, f"{_dist(_xz(u), o['via']):.0f}m to that point")
                lab += f" via {self._where(*o['via'])}"
            return (f"order: {word} {lab}" + (" (routing)" if t.get("routing") or t.get("shattered") else "")
                    + (f" ({', '.join(since)})" if since else ""))
        left = _dist(_xz(u), (o["x"], o["z"]))
        verb = "to"
        if self.key(u) in self.forming():
            verb = "forming, " + verb
        facing = f" facing {bearing_dir(o['face'])}" if "face" in o else ""
        since = f" (since {self._tick - o['tick']:.0f}s)" if "tick" in o else ""
        return (f"order: {verb} {self._where(o['x'], o['z'])}{facing}"
                + (" (arrived)" if left < 25 else f", {left:.0f}m to go") + since)

    def remember(self, cmds: dict[str, tuple[str, ...]], replies: list[dict[str, Any]], state: dict[str, Any],
                 plan: str | None = None, forms: list[dict[str, Any]] | None = None, by: str = "officer") -> None:
        """Store the orders the game accepted (keyed by unit key, so they survive id shifts).

        by: "officer" or "general", so a plan does not replace officer orders the general had not seen.

        forms: the accepted drawings (line_orders._formation); those units wait until the formation is in place."""
        if plan and not self.general_plan:
            self.plan = plan
        units = {u["id"]: u for a in state.get("alliances", []) for r in a.get("armies", []) for u in r.get("units", [])}
        for cmd, rep in zip(cmds.values(), replies):
            u = units.get(cmd[1])
            if u is not None and cmd[0] == "ability":  # beside the unit's other order
                key, tick = self.key(u), float(state.get("tick") or 0)
                if "timeout" not in str(rep.get("detail")):
                    self.abilities.note(key, cmd[2], tick, bool(rep.get("ok")))
                if self.abilities.static_on(key) and self.orders.get(key, {}).get("verb") == "attack":
                    self.orders.pop(key)  # it stands still now
                continue
            if u is None or not rep.get("ok"):
                continue
            if cmd[0] in ("move", "place"):
                o = {"verb": "move", "x": float(cmd[2]), "z": float(cmd[3]), "run": cmd[-1] == "1"}
                if cmd[0] == "place":
                    o["face"] = float(cmd[4])
            elif cmd[0] in ("attack", "charge", "attack_via"):
                t = units.get(cmd[2])
                o = {"verb": "attack", "target": self.key(t) if t else cmd[2]}
                if cmd[0] == "attack_via":
                    o["via"] = (float(cmd[3]), float(cmd[4]))
                if cmd[0] == "charge" or (cmd[0] == "attack_via" and cmd[-1] == "1"):
                    o["charge"] = True
                if t:
                    o["dist"] = _dist(_xz(u), _xz(t))  # shown later as "was Nm away, now Mm"
            else:
                o = {"verb": cmd[0]}
            o["tick"], o["by"] = float(state.get("tick") or 0), by
            self.orders[self.key(u)] = o
        sent = {cmd[1] for cmd, rep in zip(cmds.values(), replies) if rep.get("ok") and cmd[0] == "place"}
        for f in forms or []:
            keys = {self.key(units[i]) for i in f["ids"] if i in sent and i in units}
            if keys:
                self.drawings.append({"gap": f["gap"], "rows": [[self.key(units[i]) if i in sent and i in units else None
                                                                 for i in row] for row in f["rows"]],
                                      "at": {k: (self.orders[k]["x"], self.orders[k]["z"]) for k in keys}})
                self.formations.append({"keys": keys, "tick": float(state.get("tick") or 0)})

    def _status(self, u: dict[str, Any], nearest_m: float | None, rl: str, engaged: list[str] | None = None) -> str:
        if u.get("routing") or u.get("shattered"):
            return "ROUTING"
        if engaged:
            return "fighting " + ", ".join(engaged)
        if u.get("moving"):
            return "moving"
        if u.get("idle"):
            return "idle"
        if nearest_m is not None and nearest_m <= 40:
            return "fighting"
        return "shooting" if rl in ("missile", "horse archers", "artillery") else "busy"

    def _row(self, u: dict[str, Any], side: str, foes: list[dict[str, Any]]) -> str:
        rl = role(u, self.classes)
        near = min(foes, key=lambda e: _dist(_xz(u), _xz(e)), default=None)
        d = _dist(_xz(u), _xz(near)) if near else None
        engaged = sorted(((_dist(_xz(u), _xz(e)), e) for e in foes if _dist(_xz(u), _xz(e)) <= CONTACT_M),
                         key=lambda me: me[0])
        fighting = [self.label(e, self.side(e)) + f" {m:.0f}m" for m, e in engaged]
        name = short_name(u.get("type")) + (" (GENERAL)" if self.key(u) in self.generals else "")
        bits = [f"{self.label(u, side):<2}", f"{name:<24}", f"{rl:<13}",
                f"{u.get('men') or 0:>4.0f}/{u.get('men_start') or 0:<4.0f}", f"facing {bearing_dir(u.get('bearing')):<2}",
                f"{self._status(u, d, rl, fighting):<8}"]
        where = self.cell_of(*_xz(u)) if self.numbered else None
        if where:
            bits.insert(5, f"at {where[0]:02d},{where[1]:02d}")
        if side == "own":
            bits[3] += f" {u.get('kills') or 0:>3.0f} kills in total"
        if side == "own" and self.abilities.row(self.key(u), self._tick):
            bits.append(f"| {self.abilities.row(self.key(u), self._tick)}")
        if self._trend.get(self.key(u)):
            bits.append(f"({self._trend[self.key(u)]})")
        if rl in ("missile", "horse archers", "artillery") or (rl in ("cavalry", "elephants") and (u.get("ammo") or 0) > 0):
            bits.append(f"ammo {u.get('ammo') or 0:.0f}")
            if (u.get("range") or 0) > 0:
                bits.append(f"range {u['range']:.0f}m")
        if side == "own" and near is not None:
            ex, ez = _xz(near)
            ux, uz = _xz(u)
            fs = "enemy" if self.side(near) == "enemy" else "unit"
            bits.append(f"nearest {fs} {self.label(near, self.side(near))} {d:.0f}m {direction(ex - ux, ez - uz)}")
        if self.fixed_cell and self.cell_of(*_xz(u)) is None:
            bits.append(f"(off map, {self._where(*_xz(u))})")
        if side == "own":
            coming = self._heading.get(self.key(u))
            if coming:
                bits.append("| coming: " + ", ".join(coming))
        if side == "own" and self.fixed_cell:
            bits.append("| " + self.order_text(u))
            shoots = rl in ("missile", "artillery") and not self.orders.get(self.key(u), {}).get("charge")
            in_way = [] if shoots else self._in_way(u, foes)  # they shoot over
            if in_way:
                bits.append("| in the way: " + ", ".join(in_way))
        return " ".join(bits).rstrip()

    def _in_way(self, u: dict[str, Any], foes: list[dict[str, Any]]) -> list[str]:
        """'e 30m ahead' for each visible enemy near the straight line from u to its order's end point (over its via point),
        nearest first. Enemies already in melee range of u are left out (they show under "fighting")."""
        o = self.orders.get(self.key(u))
        if not o or o["verb"] not in ("move", "attack"):
            return []
        if o["verb"] == "attack":
            t = self._by_key.get(o["target"])
            if t is None or (t.get("men") or 0) <= 0:
                return []
            end, skip = _xz(t), self.key(t)
        else:
            end, skip = (o["x"], o["z"]), None
        points = [_xz(u)] + ([o["via"]] if u.get("via") and "via" in o else []) + [end]
        found: dict[str, float] = {}  # enemy label -> metres ahead along the path
        done = 0.0
        for (ax, az), (bx, bz) in zip(points, points[1:]):
            length = _dist((ax, az), (bx, bz))
            if length < 1:
                continue
            for e in foes:
                if self.key(e) == skip or _dist(_xz(u), _xz(e)) <= CONTACT_M:
                    continue
                ex, ez = _xz(e)
                along = ((ex - ax) * (bx - ax) + (ez - az) * (bz - az)) / length
                off = abs((ex - ax) * (bz - az) - (ez - az) * (bx - ax)) / length  # metres beside the path
                if 0 < along < length and off <= IN_WAY_M:
                    found.setdefault(self.label(e, "enemy"), done + along)
            done += length
        return [f"{lab} {m:.0f}m ahead" for lab, m in sorted(found.items(), key=lambda lm: lm[1])]

    def _headings(self, g: dict[str, list[dict[str, Any]]]) -> dict[str, list[str]]:
        """own unit key -> 'g 60m' for each enemy moving at it: speed >= COMING_SPEED since the last prompt,
        that unit within COMING_M and within COMING_DEG of the enemy's direction of travel (best match only)."""
        out: dict[str, list[str]] = {}
        for e in g["enemy"]:
            pe = self.prev.get(self.key(e))
            if pe is None or self._tick <= pe[2]:
                continue
            ex, ez = _xz(e)
            vx, vz = (ex - pe[0]) / (self._tick - pe[2]), (ez - pe[1]) / (self._tick - pe[2])
            if math.hypot(vx, vz) < COMING_SPEED:
                continue
            best = None
            for u in g["own"]:
                ux, uz = _xz(u)
                d = _dist((ux, uz), (ex, ez))
                off = abs((math.degrees(math.atan2(ux - ex, uz - ez)) - math.degrees(math.atan2(vx, vz)) + 180) % 360 - 180)
                if d <= COMING_M and off <= COMING_DEG and (best is None or off < best[0]):
                    best = (off, u, d)
            if best:
                out.setdefault(self.key(best[1]), []).append(f"{self.label(e, 'enemy')} {best[2]:.0f}m")
        return out

    def _own(self, g: dict[str, list[dict[str, Any]]]) -> str:
        if not g["own"]:
            return "YOUR UNITS: none left."
        steady = [u for u in g["own"] if self.key(u) not in self.routing]
        fled = [f"{self.label(u, 'own')} {short_name(u.get('type'))} {u.get('men') or 0:.0f} men"
                + (" (GENERAL)" if self.key(u) in self.generals else "") for u in g["own"] if self.key(u) in self.routing]
        return "\n".join(["YOUR UNITS"] + [self._row(u, "own", g["enemy"]) for u in steady]
                         + (["ROUTING, take no orders: " + ", ".join(fled)] if fled else []))

    def _others(self, title: str, units: list[dict[str, Any]], g: dict[str, list[dict[str, Any]]]) -> str:
        side = "ally" if title.startswith("ALLIED") else "enemy"
        foes = g["own"] + g["ally"] if side == "enemy" else g["enemy"]
        return title + "\n" + "\n".join(self._row(u, side, foes) for u in units)

    def _hidden(self, g: dict[str, list[dict[str, Any]]], tick: float) -> str:
        if not g["own"]:
            return f"ENEMY NOT VISIBLE: {len(g['hidden'])} units"
        cx = sum(_xz(u)[0] for u in g["own"]) / len(g["own"])
        cz = sum(_xz(u)[1] for u in g["own"]) / len(g["own"])
        seen, never = [], 0
        for u in g["hidden"]:
            m = self.last_seen.get(u.get("name") or u["id"])
            if m is None:
                never += 1
                continue
            seen.append(f"{self.label(u, 'enemy')} {short_name(u.get('type'))} last seen {tick - m['tick']:.0f}s ago "
                        f"{_dist((cx, cz), (m['x'], m['z'])):.0f}m {direction(m['x'] - cx, m['z'] - cz)} of your army")
        out = ["ENEMY NOT VISIBLE NOW:"] + seen
        if never:
            out.append(f"{never} enemy units never seen yet")
        return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("state", nargs="?", default=str(REPO / "battle_bridge/runtime/battle_state.json"))
    ap.add_argument("--side", type=int, default=1)
    ap.add_argument("--army", type=int, default=None)
    ap.add_argument("--mods", default=None, help="mod list file, for unit classes of mod units")
    ap.add_argument("--no-classes", action="store_true", help="skip reading unit classes from the game data")
    a = ap.parse_args()
    classes: dict[str, str] = {}
    if not a.no_classes:
        from battle_bridge.unit_data import unit_classes
        from game_controler.start_game_continue.launch_continue import detect_game_root

        classes = unit_classes(detect_game_root(), a.mods)
    view = BattleView(a.side, a.army, classes)
    state = json.loads(Path(a.state).read_text(encoding="utf-8"))
    print("===== SYSTEM PROMPT (once) =====\n" + SYSTEM_PROMPT + "\n\n===== PROMPT (every call) =====\n" + view.prompt(state))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
