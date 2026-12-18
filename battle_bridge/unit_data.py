"""Unit abilities and shot types from the installed game data (read-only, no schema needed).

    python battle_bridge/unit_data.py att_rom_sagittarii att_rom_legio_comitatenses [--mods <list>]

Tables (data.pack plus the packs of a mod list, later packs win):
- land_units_to_unit_abilites_junctions: (ability, land unit) rows -> per-unit special abilities.
- missile_weapons_to_projectiles: (missile weapon, alternate projectile) rows.
- missile_weapons: weapon -> default projectile.  projectiles: projectile -> shot type enum.
- land_units: the unit's primary missile weapon (taken as the first missile-weapon key in its row).
- unit_special_abilities: every ability key (the denominator for coverage claims).

Generals' abilities (com_rally, com_war_cry, att_gen_*) are not in the unit junction: they come from
the character / the battle XML (<special_ability>), so only runtime can_ability shows them.
This reads what the data says a unit has; whether the engine accepts it is checked live.
"""
from __future__ import annotations

import json
import re
import struct
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from battle_bridge.packs import mod_packs, pack_entries  # noqa: E402

_START = re.compile(rb"[a-z0-9_]{3}")
_FULL = re.compile(rb"[a-z0-9_]+")
SHOT_TYPES = {"artillery_default", "artillery_explosive", "artillery_flammable", "artillery_poison",
              "artillery_whistling", "explosives", "oil", "small_arm_default", "small_arm_extended",
              "small_arm_flaming", "small_arm_heavy", "small_arm_poison", "small_arm_whistling", "torch"}
GENERAL_ABILITIES = ("com_rally", "com_war_cry", "com_rally_and_inspire", "com_war_cry_group", "com_rally_position",
                     "att_gen_rally_01", "att_gen_rally_02", "att_gen_rally_03", "att_gen_rally_04",
                     "att_gen_rally_05", "att_gen_war_01", "att_gen_war_02", "att_gen_war_03", "att_gen_war_04",
                     "att_gen_war_05")


def db_strings(data: bytes) -> list[str]:
    """Every <u16 length><ascii key> string of a db table blob, in file order."""
    out = []
    for m in _START.finditer(data):
        s = m.start()
        if s < 2:
            continue
        n = struct.unpack_from("<H", data, s - 2)[0]
        word = data[s:s + n]
        if 3 <= n <= 120 and len(word) == n and _FULL.fullmatch(word):
            out.append(word.decode())
    return out


@lru_cache(maxsize=64)
def _table(pack: Path, table: str) -> tuple[str, ...]:
    return tuple(w for _n, data in pack_entries(pack, f"db/{table}/") for w in db_strings(data))


def _pairs(strings: tuple[str, ...]) -> list[tuple[str, str]]:
    return list(zip(strings[0::2], strings[1::2]))


def _first_after(strings: tuple[str, ...], keys: set[str], wanted: set[str]) -> dict[str, str]:
    """For each key, the first string from `wanted` that follows it before the next key."""
    out, current = {}, None
    for w in strings:
        if w in keys:
            current = w
        elif current and w in wanted and current not in out:
            out[current] = w
    return out


def inventory(game_root: Path, mods_file: str | Path | None = None) -> dict[str, Any]:
    abilities: dict[str, list[str]] = {}
    alternates: dict[str, list[str]] = {}
    default_proj: dict[str, str] = {}
    shot_of: dict[str, str] = {}
    weapon_of: dict[str, str] = {}
    all_abilities: set[str] = set()
    packs = mod_packs(game_root, mods_file)
    main_keys = {w for pack in packs for w in _table(pack, "main_units_tables")}
    for pack in packs:
        for ability, unit in _pairs(_table(pack, "land_units_to_unit_abilites_junctions_tables")):
            if ability not in abilities.setdefault(unit, []):
                abilities[unit].append(ability)
        for weapon, proj in _pairs(_table(pack, "missile_weapons_to_projectiles_tables")):
            if proj not in alternates.setdefault(weapon, []):
                alternates[weapon].append(proj)
        all_abilities |= set(_table(pack, "unit_special_abilities_tables"))
        default_proj.update(_pairs(_table(pack, "missile_weapons_tables")))
        projs = set(default_proj.values()) | {p for ps in alternates.values() for p in ps}
        shot_of.update(_first_after(_table(pack, "projectiles_tables"), projs, SHOT_TYPES))
        lu = _table(pack, "land_units_tables")
        names = set(lu)
        # Land unit keys: vanilla rows read key_long, key, ..., key_short; mods may not, so also accept
        # any string that is a main unit key in some pack of the list (land unit key = main unit key).
        units = {w for w in lu if (w + "_long" in names and w + "_short" in names) or w in main_keys}
        weapon_of.update(_first_after(lu, units, set(default_proj)))
    return {"abilities": abilities, "alternates": alternates, "default_projectile": default_proj,
            "shot_type": shot_of, "weapon": weapon_of, "all_abilities": sorted(all_abilities)}


def unit_profile(inv: dict[str, Any], unit: str) -> dict[str, Any]:
    """What the data says a land unit (same key as its main unit in vanilla) can do."""
    weapon = inv["weapon"].get(unit)
    default = inv["default_projectile"].get(weapon) if weapon else None
    shots = {}
    for proj in ([default] if default else []) + inv["alternates"].get(weapon, []):
        st = inv["shot_type"].get(proj)
        if st and st not in shots:
            shots[st] = proj
    return {"unit": unit, "abilities": inv["abilities"].get(unit, []), "missile_weapon": weapon,
            "default_shot": inv["shot_type"].get(default) if default else None, "shot_types": shots}


def main() -> int:
    import argparse

    from game_controler.start_game_continue.launch_continue import detect_game_root

    ap = argparse.ArgumentParser()
    ap.add_argument("units", nargs="+")
    ap.add_argument("--mods")
    a = ap.parse_args()
    inv = inventory(detect_game_root(), a.mods)
    print(json.dumps([unit_profile(inv, u) for u in a.units], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
