"""Read-only access to the game's .pack files: shipped battle XMLs and database keys.

- shipped_battle_xml(): a shipped battle (siege benchmark, naval Cartagena ...) with our script swapped in.
- db_keys() / validate_spec(): unit and faction keys from db/main_units_tables and db/factions_tables of
  data.pack plus the packs of a mod list (MK 1212, Dawnless Days ...), to reject typos before launch.
Pack files are never modified.
"""
from __future__ import annotations

import re
import struct
from functools import lru_cache
from pathlib import Path
from typing import Iterator

from battle_bridge.battle_builder import SCRIPT_NAME, spec_keys

_MAX_INDEX = 64 * 1024 * 1024
_KEY_START = re.compile(rb"[a-z0-9_]{3}")
_KEY_FULL = re.compile(rb"[a-z0-9_]+")


def pack_entries(pack: Path, prefix: str = "") -> Iterator[tuple[str, bytes]]:
    """(path, bytes) of every uncompressed file in a PFH4/PFH5 pack whose path starts with prefix."""
    prefix = prefix.lower()
    with Path(pack).open("rb") as fh:
        magic = fh.read(4)
        if magic not in (b"PFH4", b"PFH5"):
            return
        flags, _deps, dep_size, file_cnt, idx_size, _ts = struct.unpack("<6I", fh.read(24))
        if flags & 0x80 or idx_size > _MAX_INDEX or dep_size > _MAX_INDEX:
            return  # encrypted or implausible index
        start = 28 + (20 if flags & 0x100 else 0) + dep_size
        fh.seek(start)
        idx = fh.read(idx_size)
        offset, pos = start + idx_size, 0
        for _ in range(file_cnt):
            size = struct.unpack_from("<I", idx, pos)[0]
            pos += 4 + (4 if flags & 0x40 else 0)
            compressed = magic == b"PFH5" and bool(idx[pos])
            pos += 1 if magic == b"PFH5" else 0
            nul = idx.index(b"\x00", pos)
            name = idx[pos:nul].decode("utf-8", "replace").replace("\\", "/").lower()
            pos = nul + 1
            if name.startswith(prefix) and not compressed:
                here = fh.tell()
                fh.seek(offset)
                yield name, fh.read(size)
                fh.seek(here)
            offset += size


def read_pack_file(pack: Path, path: str) -> bytes:
    for name, data in pack_entries(pack, path):
        if name == path.lower().replace("\\", "/"):
            return data
    raise FileNotFoundError(f"{path} not in {pack}")


# ---------- shipped battles ----------
def with_bridge_script(xml_text: str) -> str:
    new, n = re.subn(r"<battle_script[^>]*>[^<]*</battle_script>",
                     f'<battle_script prepare_for_fade_in="false">{SCRIPT_NAME}</battle_script>', xml_text)
    if n != 1:
        raise ValueError(f"expected one <battle_script>, found {n}")
    return new


def shipped_battle_xml(game_root: Path, path: str, pack_name: str = "data.pack") -> str:
    raw = read_pack_file(Path(game_root) / "data" / pack_name, path)
    text = raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8", "replace")
    return with_bridge_script(text)


# ---------- database keys ----------
def mod_packs(game_root: Path, mods_file: str | Path | None) -> list[Path]:
    """data.pack plus every pack a mod list names: mod "x.pack"; looked up in data/ and in each
    add_working_directory "<dir>"; (Steam Workshop folders, as in the MK 1212 list)."""
    packs = [Path(game_root) / "data" / "data.pack"]
    if mods_file:
        text = Path(mods_file).read_text(encoding="utf-8", errors="replace")
        dirs = [Path(game_root) / "data"] + [Path(d) for d in re.findall(r'add_working_directory\s+"([^"]+)"', text)]
        for name in re.findall(r'mod\s+"([^"]+\.pack)"', text):
            packs += [d / name for d in dirs if (d / name).is_file()][:1]
    return [p for p in packs if p.is_file()]


@lru_cache(maxsize=16)
def _table_strings(pack: Path, table: str) -> frozenset[str]:
    # TW db rows store text as <u16 length><ascii>; every key column value is such a string. Without
    # a schema we take all of them: a superset of the keys, which is what membership checks need.
    found: set[str] = set()
    for _name, data in pack_entries(pack, f"db/{table}/"):
        for m in _KEY_START.finditer(data):
            start = m.start()
            if start < 2:
                continue
            length = struct.unpack_from("<H", data, start - 2)[0]
            word = data[start:start + length]
            if 3 <= length <= 120 and len(word) == length and _KEY_FULL.fullmatch(word):
                found.add(word.decode())
    return frozenset(found)


def db_keys(game_root: Path, table: str, mods_file: str | Path | None = None) -> set[str]:
    keys: set[str] = set()
    for pack in mod_packs(game_root, mods_file):
        keys |= _table_strings(pack, table)
    return keys


def validate_spec(spec: dict, game_root: Path, mods_file: str | Path | None = None) -> list[str]:
    """Unknown faction/unit keys in a battle spec (empty list = all known)."""
    used = spec_keys(spec)
    problems = [f"unknown faction {k}" for k in sorted(used["factions"] - db_keys(game_root, "factions_tables", mods_file))]
    problems += [f"unknown unit {k}" for k in sorted(used["units"] - db_keys(game_root, "main_units_tables", mods_file))]
    return problems
