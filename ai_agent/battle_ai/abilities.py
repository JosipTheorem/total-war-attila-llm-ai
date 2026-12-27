"""Formations and special abilities our units can use right now: names, prompt text and on/off/recharge tracking.

Nothing here knows an ability by its key, because mods give the same keys other meanings (Dawnless Days: com_rally is
the Horn of Gondor). What an ability is comes from the numbers in the game's own table (unit_data.ability_catalogue),
who has it from asking every unit in the running battle (can_ability). The game reports no state back, so it is tracked
from the orders it accepted. Rules seen live (27 Dec 2026):
- A formation is a toggle; a unit has one at a time, and it survives moving, attacking and routing.
- Units with the pike phalanx start in it; every other formation starts off.
- "Static" formations hold the unit in place: a new order needs the formation switched off first (line_orders does it).
- The recharge counts from the moment of use; the game refuses an ability that is still recharging.
- There is no target: it works on or around the unit itself (enemies: the nearest ones in range).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Callable

STARTS_ON = "pike_phalanx_formation"
MAX_REFUSED = 2  # refused this often although it looked ready: not usable for this unit, stop offering it


def plain(name: str) -> str:
    """Name as compared in orders: 'Shield Wall (Stationary)' = 'shield wall stationary' = 'shieldwallstationary'."""
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", name.lower()))  # nazgûl = nazgul


class Abilities:
    def __init__(self, catalogue: dict[str, dict[str, Any]]):
        self.cat = catalogue
        self.has: dict[str, list[str]] = {}  # unit key -> ability keys, asked once per unit
        self.formation: dict[str, str | None] = {}  # unit key -> formation it stands in
        self.used: dict[tuple[str, str], tuple[float, int]] = {}  # (unit, ability) -> (tick of last use, times used)
        self.refused: dict[tuple[str, str], int] = {}

    def discover(self, units: list[tuple[str, str]], send_many: Callable[[list[tuple[str, ...]]], list[dict[str, Any]]]) -> None:
        """Ask the game what each new unit can do. units: (unit key, current id)."""
        new = [(k, i) for k, i in units if k not in self.has]
        if not new or not self.cat:
            return
        for (key, _), rep in zip(new, send_many([("can_ability", i, "+".join(self.cat)) for _, i in new])):
            if rep.get("ok"):
                self.set_unit(key, [a for a in str(rep.get("detail") or "").removeprefix("can:").split("+") if a in self.cat])

    def set_unit(self, key: str, abilities: list[str]) -> None:
        self.has[key] = abilities
        self.formation[key] = next((a for a in abilities if self.cat[a]["form"] == STARTS_ON), None)

    def usable(self, key: str) -> list[str]:
        """The unit's abilities that are not used up or refused by the game."""
        return [a for a in self.has.get(key, []) if self.refused.get((key, a), 0) < MAX_REFUSED
                and not 0 <= self.cat[a]["uses"] <= self.used.get((key, a), (0, 0))[1]]

    def find(self, key: str, name: str) -> str | None:
        return next((a for a in self.usable(key) if plain(self.cat[a]["name"]) == plain(name)), None)

    def names(self) -> set[str]:
        return {plain(self.cat[a]["name"]) for keys in self.has.values() for a in keys}

    def ready_in(self, key: str, ability: str, tick: float) -> float:
        a, last = self.cat[ability], self.used.get((key, ability))
        return max(0.0, (last[0] + max(a["recharge"], a["active"]) if last else a["first"]) - tick)

    def static_on(self, key: str) -> str | None:
        """The formation the unit must leave before it can move, turn or attack."""
        f = self.formation.get(key)
        return f if f and self.cat[f]["static"] else None

    def note(self, key: str, ability: str, tick: float, ok: bool) -> None:
        """Remember what the game answered to an ability command."""
        if not ok:
            self.refused[key, ability] = self.refused.get((key, ability), 0) + 1
        elif self.cat[ability]["toggle"]:
            self.formation[key] = None if self.formation.get(key) == ability else ability
        else:
            self.used[key, ability] = (tick, self.used.get((key, ability), (0, 0))[1] + 1)

    def row(self, key: str, tick: float) -> str:
        """'shield wall off, mobile testudo on, frenzy ready' for the unit's line."""
        bits = []
        for a in self.usable(key):
            c, last = self.cat[a], self.used.get((key, a))
            wait = self.ready_in(key, a, tick)
            if c["toggle"]:
                state = "on" if self.formation.get(key) == a else "off"
            elif last and tick - last[0] < c["active"]:
                state = f"active {c['active'] - (tick - last[0]):.0f}s more"
            else:
                state = f"in {wait:.0f}s" if wait > 0 else "ready"
            bits.append(f"{c['name']} {state}")
        return ", ".join(bits)

    def explain(self, keys: list[str], tick: float) -> str:
        """Order formats and one line per ability these units have; abilities nobody has ready are left out."""
        toggles: dict[str, str] = {}
        timed: dict[str, str] = {}
        for key in keys:
            for a in self.usable(key):
                c = self.cat[a]
                if c["toggle"]:
                    toggles.setdefault(a, f"  {c['name']}: {c['text']}" + (" Cannot move in it: a new order ends it." if c["static"] else "")
                                       + (" These units start in it; without it they do not lower their pikes." if c["form"] == STARTS_ON else ""))
                elif self.ready_in(key, a, tick) <= 0:
                    timed.setdefault(a, f"  {c['name']}: {self._facts(c)}{c['text']}")
        out = []
        if toggles:
            name = self.cat[next(iter(toggles))]["name"]
            out += [f"A,B {name} on    switch a formation on or off, only for units that show it; one at a time per unit. Their other order stays:",
                    *toggles.values()]
        if timed:
            name = self.cat[next(iter(timed))]["name"]
            out += [f"A use {name}    use an ability that shows \"ready\". The unit's other order stays:", *timed.values()]
        return "\n".join(out)

    @staticmethod
    def _facts(c: dict[str, Any]) -> str:
        bits = [f"{c['active']:.0f}s"] if c["active"] > 0 else []
        if c["uses"] > 0:
            bits.append(f"{c['uses']}x per battle")
        if c["uses"] != 1:
            bits.append(f"again after {c['recharge']:.0f}s")
        if c["enemies"]:
            bits.append(f"works on enemies within {c['range']:.0f}m" if c["range"] else "works on enemies")
        elif c["range"]:
            bits.append(f"works within {c['range']:.0f}m")
        elif c["itself"]:
            bits.append("works on the unit itself")
        if c["static"]:
            bits.append("the unit cannot move meanwhile")
        return ", ".join(bits) + ". "
