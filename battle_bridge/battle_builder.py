"""Build a Total War: ATTILA battle definition XML from a JSON spec (examples: battle_bridge/specs/).

    {"map": "terrain/battles/ad_decimum/",            # or "Terrain/battles/main_attila_map/" + tile
     "tile_map_position": {"x": 0.15, "y": 0.22}, "tile_upgrades": ["level1"],   # campaign-map tile
     "type": "land_normal",                             # | settlement_standard (siege) | naval_normal
     "time_of_day": "day", "season": "Autumn", "precipitation": "dry", "duration": 1800,
     "weather": "Weather\\\\ROME_Med\\\\...environment", "sea_surface": "wind_level_4",
     "skip_deployment": true, "fortification_wall_damage": 0.0, "fortification_building_damage": 0.0,
     "alliances": [                                     # exactly two; alliance 0's first army = human
        {"faction": "att_fact_eastern_roman_empire", "units": ["att_rom_legio", {...}]},
        {"armies": [{"faction": ..., "units": [...], "assault_equipment": [{"name", "x", "z"}]}, ...]}]}

Army options: "deployment": "map" | {"x", "z", "width", "height"}, "assault_equipment": [...],
"deployment_area_alliance_index". Alliance options: "victory": ["kill_or_rout_enemy", "capture_settlement"],
"starting_tickets", "deploys_first". Battle options: "battlefield_owner", "subculture", "timeout_winner".
Unit entries: "unit_key" or {"type", "experience", "abilities": [...], "shot_type", "x", "z", "angle",
"width", "general": {"name": <loc id>, "stars": n}}. Coordinates: x/z metres, centre 0,0.
Live-verified facts: every alliance needs <victory_condition> or Attila crashes on load; reinforcement
armies (<reinforcement_army>) crash in every tag layout tried, so they are refused.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

SCRIPT_NAME = "llm_battle.lua"
KEY_RE = re.compile(r"^[A-Za-z0-9_]+$")
# Alliance 0 deploys south facing north, alliance 1 north facing south (as in the shipped XMLs).
SIDES = ({"centre": -368.0, "line": -250.0, "radians": 0.0}, {"centre": 368.0, "line": 250.0, "radians": 3.14})
SPACING, ROW_DEPTH, PER_ROW, ARMY_GAP = 32.0, 40.0, 10, 360.0
DEFAULT_WEATHER = "Weather\\ROME_Med\\default\\Land\\day\\dry\\morn_med_1.environment"


def _key(value: Any, what: str) -> str:
    if not isinstance(value, str) or not KEY_RE.fullmatch(value):
        raise ValueError(f"invalid {what}: {value!r}")
    return value


def _unit_xml(u: Any, side: int, army: int, i: int, x: float, z: float) -> list[str]:
    u = {"type": u} if isinstance(u, str) else u
    if not isinstance(u, dict):
        raise ValueError(f"invalid unit entry: {u!r}")
    radians = float(u.get("angle", SIDES[side]["radians"]))
    out = [f'<unit script_name="a{side + 1}_r{army + 1}_u{i + 1}">',
           f'<unit_type type="{_key(u.get("type"), "unit key")}"/>',
           f'<position x="{float(u.get("x", x)):.2f}" y="{float(u.get("z", z)):.2f}"/>',
           f'<orientation radians="{radians:.2f}"/>', f'<width metres="{float(u.get("width", 20.0)):.2f}"/>',
           f'<unit_experience level="{int(u.get("experience", 0))}"/>']
    if u.get("general"):
        g = u["general"] if isinstance(u["general"], dict) else {}
        out += [f'<general><name>{int(g.get("name", 2147350398))}</name>'
                f'<star_rating level="{int(g.get("stars", 3))}"/></general>']
    caps = [f"<special_ability>{_key(a, 'ability key')}</special_ability>" for a in u.get("abilities", [])]
    if u.get("shot_type"):
        caps.append(f"<shot_type>{_key(u['shot_type'], 'shot type')}</shot_type>")
    if caps:
        out += ["<unit_capabilities>", *caps, "</unit_capabilities>"]
    return out + ["</unit>"]


def _deployment_xml(army: dict[str, Any], s: dict[str, float], index: int, x_off: float) -> str:
    """Units outside their deployment area are clamped to its edge at load (live: a general placed at
    (-800,-800) ended at (-416,-542)). "map" = the whole map, as in the shipped siege benchmark."""
    d = army.get("deployment")
    if d == "map":
        corners = "".join(f"<position x='{x}' y='{y}'/>" for x, y in ((-950, -950), (-950, 950), (950, 950), (950, -950)))
        return f"<deployment_area><boundary type='standard additive'>{corners}<orientation radians=\"0.00\"/></boundary></deployment_area>"
    d = d if isinstance(d, dict) else {}
    return (f'<deployment_area><centre x="{float(d.get("x", x_off)):.2f}" y="{float(d.get("z", s["centre"])):.2f}"/>'
            f'<width metres="{float(d.get("width", 832.0 if index == 0 else 320.0)):.2f}"/>'
            f'<height metres="{float(d.get("height", 352.0)):.2f}"/>'
            f'<orientation radians="{s["radians"]:.2f}"/></deployment_area>')


def _army_xml(army: dict[str, Any], side: int, index: int) -> list[str]:
    if army.get("reinforcement"):
        raise ValueError("reinforcement armies crash Attila in XML battles; not supported")
    s = SIDES[side]
    x_off = 0.0 if index == 0 else ARMY_GAP * ((index + 1) // 2) * (1 if index % 2 else -1)  # +360, -360, +720
    out = ["<army>", f"<faction>{_key(army.get('faction'), 'faction key')}</faction>"]
    if "deployment_area_alliance_index" in army:  # sieges: the map's own areas (benchmark: defender 1, attacker 0)
        out.append(f"<deployment_area_alliance_index>{int(army['deployment_area_alliance_index'])}</deployment_area_alliance_index>")
    out.append(_deployment_xml(army, s, index, x_off))
    equipment = army.get("assault_equipment") or []
    if equipment:  # siege equipment for an attacking army (rams, ladders, towers)
        out.append("<assault_equipment>")
        out += [f'<assault_equipment_item equipment_name="{_key(e.get("name"), "equipment")}">'
                f'<position x="{float(e["x"]):.2f}" y="{float(e["z"]):.2f}"/>'
                f'<orientation radians="{float(e.get("angle", s["radians"])):.2f}"/></assault_equipment_item>'
                for e in equipment]
        out.append("</assault_equipment>")
    units = army.get("units") or []
    if not units:
        raise ValueError("an army has no units")
    back = 1.0 if side == 0 else -1.0  # extra rows stand further from the enemy
    for i, u in enumerate(units):
        row, col = divmod(i, PER_ROW)
        in_row = min(PER_ROW, len(units) - row * PER_ROW)
        out += _unit_xml(u, side, index, i, x_off + (col - (in_row - 1) / 2) * SPACING, s["line"] - back * row * ROW_DEPTH)
    return out + ["</army>"]


def build_battle_xml(spec: dict[str, Any]) -> str:
    alliances = spec.get("alliances")
    if not isinstance(alliances, list) or len(alliances) != 2:
        raise ValueError("spec needs exactly two alliances")
    out = ['<?xml version="1.0"?>', "<battle>"]
    for side, al in enumerate(alliances):
        armies = al.get("armies") or [al]  # one army, or several (e.g. player + allied faction)
        if not 1 <= len(armies) <= 4:
            raise ValueError("an alliance needs 1..4 armies")
        out.append(f'<alliance id="{side}">')
        for r, army in enumerate(armies):
            out += _army_xml(army, side, r)
        # A victory condition is required (Attila crashes without one). Sieges: the attacker also gets
        # capture_settlement and deploys_first, the defender starting_tickets (as in the benchmark).
        out += [f"<victory_condition><{_key(v, 'victory')}></{v}></victory_condition>"
                for v in al.get("victory", ["kill_or_rout_enemy"])]
        if "starting_tickets" in al:
            out.append(f"<starting_tickets>{int(al['starting_tickets'])}</starting_tickets>")
        out.append('<rout_position x="0.00" y="0.00"/>')
        if al.get("deploys_first"):
            out.append("<deploys_first></deploys_first>")
        out.append("</alliance>")
    duration = float(spec.get("duration", 1800))
    if math.isnan(duration) or not 60 <= duration <= 7200:
        raise ValueError("duration must be 60..7200 seconds")
    out += ["<battle_description>",
            f'<battle_script prepare_for_fade_in="false">{SCRIPT_NAME}</battle_script>',
            f"<time_of_day>{_key(spec.get('time_of_day', 'day'), 'time_of_day')}</time_of_day>",
            f"<season>{_key(spec.get('season', 'Autumn'), 'season')}</season>",
            f"<precipitation_type>{_key(spec.get('precipitation', 'dry'), 'precipitation')}</precipitation_type>",
            f"<type>{_key(spec.get('type', 'land_normal'), 'battle type')}</type>",
            f"<duration>{duration:.2f}</duration>",
            f"<timeout_winning_alliance_index>{int(spec.get('timeout_winner', 1))}</timeout_winning_alliance_index>"]
    if "battlefield_owner" in spec:  # sieges: index of the defending alliance
        out.append(f"<battlefield_owner_alliance_index>{int(spec['battlefield_owner'])}</battlefield_owner_alliance_index>")
    if spec.get("subculture"):
        out.append(f"<subculture>{_key(spec['subculture'], 'subculture')}</subculture>")
    out += ["<boiling_oil></boiling_oil>", "</battle_description>"]
    # Always written: a campaign-map battle (main_attila_map + tile) without <weather> crashes on load
    # (live: shipped Cartagena minus its weather block -> 0xC0000005).
    out.append(f"<weather><environment_key>{escape(str(spec.get('weather') or DEFAULT_WEATHER))}</environment_key>"
               '<prevailing_wind x="1.00" y="0.00"/></weather>')
    if spec.get("sea_surface"):
        out.append(f"<sea_surface_name>{_key(spec['sea_surface'], 'sea surface')}</sea_surface_name>")
    for tag in ("fortification_wall_damage", "fortification_building_damage"):
        if tag in spec:
            out.append(f"<{tag}>{min(1.0, max(0.0, float(spec[tag]))):.2f}</{tag}>")
    if spec.get("skip_deployment", True):
        out.append("<skip_deployment></skip_deployment>")
    battle_map = str(spec.get("map", "terrain/battles/ad_decimum/"))
    if not re.fullmatch(r"[A-Za-z0-9_/\\.]+", battle_map) or ".." in battle_map:
        raise ValueError(f"invalid map path: {battle_map!r}")
    out += ["<battle_map_definition>", f"<name>{battle_map}</name>"]
    if spec.get("tile_map_position"):
        t = spec["tile_map_position"]
        out.append(f'<tile_map_position x="{float(t["x"]):.6f}" y="{float(t["y"]):.6f}"></tile_map_position>')
    out += [f"<tile_upgrade>{_key(up, 'tile upgrade')}</tile_upgrade>" for up in spec.get("tile_upgrades", [])]
    out += ["</battle_map_definition>", '<playable_area dimension="1924"></playable_area>', "</battle>", ""]
    return "\n".join(out)


def spec_keys(spec: dict[str, Any]) -> dict[str, set[str]]:
    """Faction and unit keys a spec uses (for game_db.validate_spec)."""
    keys: dict[str, set[str]] = {"factions": set(), "units": set()}
    for al in spec.get("alliances", []):
        for army in al.get("armies") or [al]:
            keys["factions"].add(army.get("faction"))
            keys["units"].update(u if isinstance(u, str) else u.get("type") for u in army.get("units", []))
    return keys


def load_spec(path: Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


if __name__ == "__main__":
    import sys

    print(build_battle_xml(load_spec(Path(sys.argv[1]))))
