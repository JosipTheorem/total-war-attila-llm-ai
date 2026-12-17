"""Build a Total War: ATTILA battle definition XML from a small JSON spec.

Spec (see battle_bridge/specs/*.json):
    {
      "map": "terrain/battles/ad_decimum/",        # battle_map_definition/name
      "tile_map_position": null,                   # optional {"x":0.15,"y":0.22} for campaign-map tiles
      "type": "land_normal", "time_of_day": "day", "season": "Autumn",
      "duration": 1800, "skip_deployment": true,
      "weather": "Weather\\ROME_Med\\default\\Land\\day\\dry\\morn_med_1.environment",
      "alliances": [
        {"faction": "att_fact_western_roman_empire", "units": ["att_rom_magister_militum", ...]},
        {"faction": "att_fact_vandali", "units": [...]}
      ]
    }
The human player is the first army of alliance 0 (engine convention); alliance 1 is AI.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

KEY_RE = re.compile(r"^[A-Za-z0-9_]+$")
SCRIPT_NAME = "llm_battle.lua"

# Alliance 0 deploys south facing north, alliance 1 north facing south (as in the shipped historical XMLs).
_SIDES = [
    {"centre_y": -368.0, "line_y": -250.0, "radians": 0.0},
    {"centre_y": 368.0, "line_y": 250.0, "radians": 3.14},
]
UNIT_SPACING_M = 32.0
ROW_DEPTH_M = 40.0
UNITS_PER_ROW = 10


def _key(value: Any, what: str) -> str:
    if not isinstance(value, str) or not KEY_RE.fullmatch(value):
        raise ValueError(f"invalid {what}: {value!r}")
    return value


def _unit_entries(units: list[Any]) -> list[dict[str, Any]]:
    out = []
    for u in units:
        if isinstance(u, str):
            u = {"type": u}
        if not isinstance(u, dict):
            raise ValueError(f"invalid unit entry: {u!r}")
        out.append({"type": _key(u.get("type"), "unit key"), "experience": int(u.get("experience", 0))})
    if not out:
        raise ValueError("alliance has no units")
    return out


def _army_xml(side: int, faction: str, units: list[dict[str, Any]]) -> str:
    s = _SIDES[side]
    sign = 1.0 if side == 0 else -1.0  # rows extend away from the enemy
    lines = [
        "\t\t<army>",
        f"\t\t\t<faction>{faction}</faction>",
        "\t\t\t<deployment_area>",
        f'\t\t\t\t<centre x="0.00" y="{s["centre_y"]:.2f}"/>',
        '\t\t\t\t<width metres="832.00"/>',
        '\t\t\t\t<height metres="352.00"/>',
        f'\t\t\t\t<orientation radians="{s["radians"]:.2f}"/>',
        "\t\t\t</deployment_area>",
    ]
    for i, u in enumerate(units):
        row, col = divmod(i, UNITS_PER_ROW)
        in_row = min(UNITS_PER_ROW, len(units) - row * UNITS_PER_ROW)
        x = (col - (in_row - 1) / 2.0) * UNIT_SPACING_M
        y = s["line_y"] - sign * row * ROW_DEPTH_M
        lines += [
            f'\t\t\t<unit script_name="a{side + 1}_u{i + 1}">',
            f'\t\t\t\t<unit_type type="{u["type"]}"/>',
            f'\t\t\t\t<position x="{x:.2f}" y="{y:.2f}"/>',
            f'\t\t\t\t<orientation radians="{s["radians"]:.2f}"/>',
            '\t\t\t\t<width metres="20.00"/>',
            f'\t\t\t\t<unit_experience level="{u["experience"]}"/>',
            "\t\t\t</unit>",
        ]
    lines.append("\t\t</army>")
    return "\n".join(lines)


def build_battle_xml(spec: dict[str, Any]) -> str:
    alliances = spec.get("alliances")
    if not isinstance(alliances, list) or len(alliances) != 2:
        raise ValueError("spec needs exactly two alliances")
    parts = ['<?xml version="1.0"?>', "<battle>"]
    for side, al in enumerate(alliances):
        faction = _key(al.get("faction"), "faction key")
        parts.append(f'\t<alliance id="{side}">')
        parts.append(_army_xml(side, faction, _unit_entries(al.get("units") or [])))
        # Required: without a victory condition Attila crashes (0xC0000005) while loading the battle.
        parts += [
            "\t\t<victory_condition>",
            "\t\t\t<kill_or_rout_enemy></kill_or_rout_enemy>",
            "\t\t</victory_condition>",
            '\t\t<rout_position x="0.00" y="0.00"/>',
            "\t</alliance>",
        ]

    battle_type = _key(spec.get("type", "land_normal"), "battle type")
    tod = _key(spec.get("time_of_day", "day"), "time_of_day")
    season = _key(spec.get("season", "Autumn"), "season")
    duration = float(spec.get("duration", 1800))
    if not (60 <= duration <= 7200) or math.isnan(duration):
        raise ValueError("duration must be 60..7200 seconds")
    parts += [
        "\t<battle_description>",
        f'\t\t<battle_script prepare_for_fade_in="false">{SCRIPT_NAME}</battle_script>',
        f"\t\t<time_of_day>{tod}</time_of_day>",
        f"\t\t<season>{season}</season>",
        "\t\t<precipitation_type>dry</precipitation_type>",
        f"\t\t<type>{battle_type}</type>",
        f"\t\t<duration>{duration:.2f}</duration>",
        "\t\t<timeout_winning_alliance_index>1</timeout_winning_alliance_index>",
        "\t\t<boiling_oil></boiling_oil>",
        "\t</battle_description>",
    ]
    weather = spec.get("weather")
    if weather:
        parts += [
            "\t<weather>",
            f"\t\t<environment_key>{escape(str(weather))}</environment_key>",
            '\t\t<prevailing_wind x="1.00" y="0.00"/>',
            "\t</weather>",
        ]
    if spec.get("skip_deployment", True):
        parts.append("\t<skip_deployment></skip_deployment>")
    battle_map = str(spec.get("map", "terrain/battles/ad_decimum/"))
    if not re.fullmatch(r"[A-Za-z0-9_/\\.]+", battle_map) or ".." in battle_map:
        raise ValueError(f"invalid map path: {battle_map!r}")
    parts += ["\t<battle_map_definition>", f"\t\t<name>{battle_map}</name>"]
    tmp = spec.get("tile_map_position")
    if tmp:
        parts.append(f'\t\t<tile_map_position x="{float(tmp["x"]):.6f}" y="{float(tmp["y"]):.6f}">/</tile_map_position>')
    for up in spec.get("tile_upgrades", []):
        parts.append(f"\t\t<tile_upgrade>{_key(up, 'tile upgrade')}</tile_upgrade>")
    parts += ["\t</battle_map_definition>", '\t<playable_area dimension="1924"></playable_area>', "</battle>", ""]
    return "\n".join(parts)


def load_spec(path: Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


if __name__ == "__main__":
    import sys

    print(build_battle_xml(load_spec(Path(sys.argv[1]))))
