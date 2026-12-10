"""Read-only extractor for official in-game faction descriptions from Total War: ATTILA packs.

Reads PFH4/PFH5 `.pack` archives (active mods from `used_mods.txt` plus vanilla fallback),
maps `faction_key -> start_pos_factions_description_<id>` via `startpos.esf`, and resolves
the localized text from `start_pos_factions*.loc`. Works universally across Vanilla ATTILA,
MK 1212 AD, The Dawnless Days (LOTR), Ancient Empires, and other mods without hardcoding.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import struct
from typing import Any

from game_controler.start_game_continue.launch_continue import DEFAULT_GAME_ROOT, parse_used_mods

_FACTION_KEY_RE = re.compile(r"[a-z0-9_]{3,64}")
_CACHE: dict[tuple[str, str, tuple[int, int] | None], dict[str, str]] = {}


def list_pack_entries(pack_path: Path) -> dict[str, tuple[int, int]]:
    """Return `{lowercased_virtual_path: (file_offset, byte_size)}` for a PFH4/PFH5 pack."""
    try:
        with pack_path.open("rb") as fh:
            magic = fh.read(4)
            if magic not in (b"PFH4", b"PFH5"):
                return {}
            hdr = fh.read(24)
            if len(hdr) < 24:
                return {}
            flags, _dep_cnt, dep_size, file_cnt, idx_size, _ts = struct.unpack("<6I", hdr)
            if bool(flags & 0x80) or idx_size == 0:
                return {}
            # Extended header (0x100) adds 20 bytes between the 28-byte header and dependency table.
            ext_hdr = 20 if (flags & 0x100) else 0
            fh.seek(28 + ext_hdr + dep_size)
            idx = fh.read(idx_size)
            if len(idx) < idx_size:
                return {}
            off = 28 + ext_hdr + dep_size + idx_size
            pos = 0
            out: dict[str, tuple[int, int]] = {}
            # Real PFH4/PFH5 bitmask: 0x40 = HAS_INDEX_WITH_TIMESTAMPS (4 bytes),
            # PFH5 also adds a 1-byte is_compressed flag immediately before each NUL-terminated path.
            has_ts = bool(flags & 0x40)
            is_pfh5 = magic == b"PFH5"
            entry_prefix = 4 + (4 if has_ts else 0) + (1 if is_pfh5 else 0)
            for _ in range(file_cnt):
                if pos + entry_prefix > len(idx):
                    break
                size = struct.unpack_from("<I", idx, pos)[0]
                pos += entry_prefix
                nul = idx.find(b"\x00", pos)
                if nul == -1:
                    break
                name = idx[pos:nul].decode("utf-8", errors="replace").lower()
                pos = nul + 1
                out[name] = (off, size)
                off += size
            return out
    except OSError:
        return {}


def parse_loc_bytes(data: bytes) -> dict[str, str]:
    """Parse a Total War binary `.loc` file into `{key: localized_text}`."""
    if len(data) < 14 or data[2:6] != b"LOC\x00":
        return {}
    cnt = struct.unpack_from("<I", data, 10)[0]
    pos = 14
    out: dict[str, str] = {}
    end = len(data)
    for _ in range(cnt):
        if pos + 2 > end:
            break
        klen = struct.unpack_from("<H", data, pos)[0]
        pos += 2
        if pos + klen * 2 + 2 > end:
            break
        key = data[pos : pos + klen * 2].decode("utf-16le", errors="replace")
        pos += klen * 2
        vlen = struct.unpack_from("<H", data, pos)[0]
        pos += 2
        if pos + vlen * 2 + 1 > end:
            break
        val = data[pos : pos + vlen * 2].decode("utf-16le", errors="replace")
        pos += vlen * 2 + 1
        out[key] = val
    return out


def extract_esf_faction_description_keys(esf: bytes) -> dict[str, list[str]]:
    """Map `faction_key -> [start_pos_factions_description_<id>, ...]` from a CAAB `startpos.esf`."""
    if len(esf) < 16 or struct.unpack_from("<I", esf, 0)[0] != 0x0000ABCA:
        return {}
    node_names_off = struct.unpack_from("<I", esf, 12)[0]
    if node_names_off <= 16 or node_names_off >= len(esf):
        return {}
    pos = node_names_off
    if pos + 2 > len(esf):
        return {}
    node_cnt = struct.unpack_from("<H", esf, pos)[0]
    pos += 2
    for _ in range(node_cnt):
        if pos + 2 > len(esf):
            return {}
        slen = struct.unpack_from("<H", esf, pos)[0]
        pos += 2 + slen
    if pos + 4 > len(esf):
        return {}
    utf16_cnt = struct.unpack_from("<I", esf, pos)[0]
    pos += 4
    for _ in range(utf16_cnt):
        if pos + 2 > len(esf):
            return {}
        slen = struct.unpack_from("<H", esf, pos)[0]
        pos += 2 + slen * 2 + 4
    if pos + 4 > len(esf):
        return {}
    ascii_cnt = struct.unpack_from("<I", esf, pos)[0]
    pos += 4
    asc: dict[int, str] = {}
    for _ in range(ascii_cnt):
        if pos + 2 > len(esf):
            break
        slen = struct.unpack_from("<H", esf, pos)[0]
        pos += 2
        if pos + slen + 4 > len(esf):
            break
        text = esf[pos : pos + slen].decode("latin1", errors="replace")
        pos += slen
        idx = struct.unpack_from("<I", esf, pos)[0]
        pos += 4
        asc[idx] = text

    body = esf[:node_names_off]
    out: dict[str, list[str]] = {}
    for sid, s in asc.items():
        if not (
            s.startswith("start_pos_factions_description_")
            or s.startswith("start_pos_factions_long_description_")
        ):
            continue
        needle = b"\x0f" + struct.pack("<I", sid)
        hit = body.find(needle, 16)
        if hit == -1:
            continue
        for back in range(5, min(28, hit - 16 + 1)):
            if body[hit - back] == 0x0F:
                cand_sid = struct.unpack_from("<I", body, hit - back + 1)[0]
                cand = asc.get(cand_sid, "")
                if (
                    _FACTION_KEY_RE.fullmatch(cand)
                    and not cand.startswith("start_pos_")
                    and not cand.startswith("data")
                ):
                    out.setdefault(cand, []).append(s)
                    break
    return out


def _clean_description(text: str, *, max_chars: int = 750) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").replace("\r", " ").replace("\n", " ")).strip()
    if not cleaned or cleaned.upper() == "PLACEHOLDER":
        return ""
    if len(cleaned) <= max_chars:
        return cleaned
    cut = cleaned[:max_chars]
    last_dot = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if last_dot >= max_chars // 2:
        return cut[: last_dot + 1].strip()
    return cut.rstrip(" ,;:-") + "…"


def _resolve_active_mod_packs(game_root: Path) -> list[Path]:
    packs: list[Path] = []
    seen: set[str] = set()

    def _add(p: Path) -> None:
        if not p.is_file():
            return
        try:
            key = str(p.resolve()).casefold()
        except OSError:
            key = str(p).casefold()
        if key not in seen:
            seen.add(key)
            packs.append(p)

    # 1. used_mods.txt + user.script.txt (resolving relative working directories against game_root)
    script_paths: list[Path] = [game_root / "used_mods.txt"]
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        u_script = Path(appdata) / "The Creative Assembly" / "Attila" / "scripts" / "user.script.txt"
        if u_script.is_file():
            script_paths.append(u_script)
    for sp in script_paths:
        if not sp.is_file():
            continue
        try:
            parsed = parse_used_mods(sp, game_root)
        except OSError:
            continue
        search_dirs = [game_root / "data"]
        for d in parsed.get("working_directories") or []:
            dp = Path(d)
            search_dirs.append(dp if dp.is_absolute() else (game_root / dp))
        for mod_name in parsed.get("mods") or []:
            for folder in search_dirs:
                cand = folder / mod_name
                if cand.is_file():
                    _add(cand)
                    break
            else:
                if mod_name.lower().startswith(("data/", "data\\")):
                    _add(game_root / mod_name)

    # 2. Movie-type packs (flags & 7 == 4) in data/ are auto-loaded by Attila unconditionally.
    data_dir = game_root / "data"
    if data_dir.is_dir():
        try:
            for p in sorted(data_dir.glob("*.pack")):
                try:
                    with p.open("rb") as fh:
                        hdr = fh.read(8)
                    if len(hdr) == 8 and hdr[:4] in (b"PFH4", b"PFH5"):
                        flags = struct.unpack_from("<I", hdr, 4)[0]
                        if (flags & 7) == 4:
                            _add(p)
                except OSError:
                    continue
        except OSError:
            pass
    return packs


def _read_pack_member(pack_path: Path, offset: int, size: int) -> bytes:
    with pack_path.open("rb") as fh:
        fh.seek(offset)
        return fh.read(size)


def load_campaign_faction_descriptions(
    game_root: Path = DEFAULT_GAME_ROOT,
    campaign_folder: str = "main_attila",
) -> dict[str, str]:
    """Load `{faction_key: official_description}` from active mod packs and vanilla fallback."""
    root = Path(game_root)
    used_mods = root / "used_mods.txt"
    try:
        st = used_mods.stat()
        sig: tuple[int, int] | None = (st.st_mtime_ns, st.st_size)
    except OSError:
        sig = None
    camp = (campaign_folder or "main_attila").strip().lower()
    cache_key = (str(root.resolve()), camp, sig)
    if cache_key in _CACHE:
        return dict(_CACHE[cache_key])

    loc_map: dict[str, str] = {}
    esf_desc_keys: dict[str, list[str]] = {}
    target_esf = f"campaigns\\{camp}\\startpos.esf"

    # 1. Vanilla fallback: local_en.pack (or any installed local_*.pack for non-English Steam) + loose startpos.esf
    vanilla_loc_packs: list[Path] = []
    data_dir = root / "data"
    if data_dir.is_dir():
        en_pack = data_dir / "local_en.pack"
        if en_pack.is_file():
            vanilla_loc_packs.append(en_pack)
        else:
            vanilla_loc_packs.extend(sorted(data_dir.glob("local_*.pack")))
    for vanilla_loc in vanilla_loc_packs:
        v_entries = list_pack_entries(vanilla_loc)
        for vname, (off, sz) in v_entries.items():
            if vname.endswith(".loc") and "start_pos_factions" in vname:
                try:
                    loc_map.update(parse_loc_bytes(_read_pack_member(vanilla_loc, off, sz)))
                except OSError:
                    pass
    vanilla_esf = root / "data" / "campaigns" / camp / "startpos.esf"
    if vanilla_esf.is_file():
        try:
            esf_desc_keys.update(extract_esf_faction_description_keys(vanilla_esf.read_bytes()))
        except OSError:
            pass

    # 2. Active mod packs in reverse load order so earlier (higher-priority) packs override later ones.
    mod_packs = _resolve_active_mod_packs(root)
    fallback_mod_esf: list[tuple[Path, int, int]] = []
    found_exact_mod_esf = False
    for pack in reversed(mod_packs):
        entries = list_pack_entries(pack)
        if not entries:
            continue
        for name, (off, sz) in entries.items():
            if name.endswith(".loc") and "start_pos_factions" in name:
                try:
                    loc_map.update(parse_loc_bytes(_read_pack_member(pack, off, sz)))
                except OSError:
                    pass
            elif name == target_esf:
                try:
                    esf_desc_keys.update(extract_esf_faction_description_keys(_read_pack_member(pack, off, sz)))
                    found_exact_mod_esf = True
                except OSError:
                    pass
            elif name.startswith("campaigns\\") and name.endswith("\\startpos.esf"):
                fallback_mod_esf.append((pack, off, sz))

    # If active mod uses a custom campaign folder (e.g. main_attila_map in LOTR) and exact folder wasn't found:
    if not found_exact_mod_esf and fallback_mod_esf:
        for pack, off, sz in fallback_mod_esf:
            try:
                esf_desc_keys.update(extract_esf_faction_description_keys(_read_pack_member(pack, off, sz)))
            except OSError:
                pass

    descriptions: dict[str, str] = {}
    for fkey, dkeys in esf_desc_keys.items():
        chosen = ""
        for dk in dkeys:
            candidates = [dk]
            if "_description_" in dk and "_long_description_" not in dk:
                candidates.append(dk.replace("_description_", "_long_description_"))
            elif "_long_description_" in dk:
                candidates.append(dk.replace("_long_description_", "_description_"))
            for ckey in candidates:
                raw = loc_map.get(ckey) or ""
                cleaned = _clean_description(raw, max_chars=2400)
                if cleaned:
                    chosen = cleaned
                    break
            if chosen:
                break
        if chosen:
            descriptions[fkey] = chosen

    _CACHE[cache_key] = descriptions
    return dict(descriptions)


def get_faction_description(
    faction_key: str,
    *,
    game_root: Path = DEFAULT_GAME_ROOT,
    campaign_folder: str = "main_attila",
    max_chars: int = 750,
) -> str | None:
    """Return the cleaned official in-game description for `faction_key`, or None if unavailable."""
    if not faction_key:
        return None
    descs = load_campaign_faction_descriptions(game_root=game_root, campaign_folder=campaign_folder)
    raw = descs.get(faction_key)
    if not raw:
        return None
    cleaned = _clean_description(raw, max_chars=max_chars)
    return cleaned or None


def inject_faction_lore(personality_prompt: str, faction_description: str | None) -> str:
    """Append the official in-game faction description to a personality prompt if present."""
    base = (personality_prompt or "").strip()
    lore = (faction_description or "").strip()
    if not lore or lore in base:
        return base
    return (
        f"{base}\n\n"
        "=== OFFICIAL IN-GAME FACTION BACKGROUND ===\n"
        f"{lore}\n"
        "Let this historical/mod background color your diplomacy, rivalries, and grand strategy alongside your personality above."
    )
