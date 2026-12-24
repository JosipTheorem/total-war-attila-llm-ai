"""Universal ATTILA terrain grid loader/cache and compact ASCII map renderer."""

from __future__ import annotations

import array
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import heapq
import math
import os
from pathlib import Path
import re
import struct
from typing import Any

from game_controler.start_game_continue.launch_continue import detect_game_root

MAGIC = b"TWTERR01"
HEADER_STRUCT = struct.Struct("<8s7I")

# Verified CGT_* enum indices from empire.retail.dll (0x11D34178 / 0x11D341C8).
CGT_PLAINS = 0
CGT_TUNDRA = 1
CGT_SWAMP = 2
CGT_MARSH = 3
CGT_LIGHT_FOREST = 4
CGT_JUNGLE = 5
CGT_HILLY_LIGHT_FOREST = 6
CGT_HILLS = 7
CGT_MOUNTAIN = 8
CGT_GRASSLAND = 9
CGT_DESERT = 10
CGT_DENSE_FOREST = 11
CGT_SEA_OCEAN = 12
CGT_SEA_COAST = 13
CGT_SEA_LAKE = 14
CGT_RIVER = 15

_FOREST_CGTS = frozenset((CGT_LIGHT_FOREST, CGT_JUNGLE, CGT_HILLY_LIGHT_FOREST, CGT_DENSE_FOREST))
_SEA_CGTS = frozenset((CGT_SEA_OCEAN, CGT_SEA_COAST, CGT_SEA_LAKE))
_ATTRITION_CGTS = frozenset((CGT_SWAMP, CGT_MARSH, CGT_DESERT))

BIT_LAND_PASSABLE = 0x0020
BIT_IS_SEA = 0x0040
BIT_IS_LANDBRIDGE = 0x0080
BIT_EDGE_BARRIER = 0x1000
BIT_CM6_NONZERO = 0x2000

import app_paths

DEFAULT_CACHE_DIR = app_paths.terrain_cache_dir()

TERRAIN_LEGEND_TEXT = (
    "Legend: S/1..9=own army, E=enemy army, A=ally army, N=neutral army, "
    "H=own city, X=enemy city, c=other city, B=bridge/crossing, F=forest, "
    "~=sea/river/water, #=mountain/impassable, .=open land."
)
TERRAIN_ATTRITION_LEGEND = " !=attrition land (winter/desert/swamp; end turn in H or SET_CAMP)."


def winter_cold_y_threshold(
    state_or_briefing: dict[str, Any],
    *,
    terrain_map: TerrainMap | None = None,
) -> float | None:
    """Return map Y latitude above which winter attrition applies, or None outside winter."""
    if not isinstance(state_or_briefing, dict):
        return None
    season = state_or_briefing.get("season")
    is_win = bool(state_or_briefing.get("is_winter"))
    if not is_win:
        if isinstance(season, int) and not isinstance(season, bool):
            is_win = season == 3
        elif season is not None:
            is_win = str(season).strip().lower() in ("3", "winter")
    if not is_win:
        return None
    phase = max(0, int(state_or_briefing.get("climate_phase_index") or 0))
    if terrain_map is not None:
        tundra_y = terrain_map.tundra_min_y()
        if tundra_y is not None:
            return max(float(terrain_map.height) * 0.45, float(tundra_y) - 40.0 * phase)
    camp = str(state_or_briefing.get("campaign_name") or "").strip().lower()
    if camp == "main_attila_map":
        return max(380.0, 545.0 - 40.0 * phase)
    return max(300.0, 460.0 - 40.0 * phase)


def exposed_move_tile(terrain: TerrainMap, briefing: dict, tile: tuple[int, int]) -> bool:
    boundary = winter_cold_y_threshold(briefing, terrain_map=terrain)
    winter = boundary is not None
    return terrain.is_attrition_tile(*tile, is_winter=winter) or (winter and tile[1] >= boundary)


@dataclass
class TerrainMap:
    """In-memory compact terrain & passability grid extracted from empire.retail.dll."""

    width: int
    height: int
    tiles: array.array
    pf_width: int = 0
    pf_height: int = 0
    gt_count: int = 0
    bridge_count: int = 0
    flags: int = 0
    source_path: str = ""
    _tundra_min_y_cached: int | None = None
    _tundra_scanned: bool = False
    _landmass_labels_cached: array.array | None = None

    def tundra_min_y(self) -> int | None:
        """Return lowest map Y coordinate containing CGT_TUNDRA tiles, or None if absent."""
        if self._tundra_scanned:
            return self._tundra_min_y_cached
        self._tundra_scanned = True
        if self.width <= 0 or self.height <= 0:
            self._tundra_min_y_cached = None
            return None
        tiles = self.tiles
        w = self.width
        for y in range(self.height):
            row_start = y * w
            for x in range(w):
                if (tiles[row_start + x] & 0x1F) == CGT_TUNDRA:
                    self._tundra_min_y_cached = y
                    return y
        self._tundra_min_y_cached = None
        return None

    def tile_raw(self, x: int, y: int) -> int:
        if x < 0 or y < 0 or x >= self.width or y >= self.height:
            return 0
        return int(self.tiles[y * self.width + x])

    def classify(self, x: int, y: int) -> str:
        """Return base static terrain symbol ('B', '#', '~', 'F', or '.')."""
        return classify_raw_tile(self.tile_raw(x, y))

    def is_land_passable(self, x: int, y: int) -> bool:
        if x < 0 or y < 0 or x >= self.width or y >= self.height:
            return False
        return bool(self.tile_raw(x, y) & BIT_LAND_PASSABLE)

    def is_open_sea(self, x: int, y: int) -> bool:
        raw = self.tile_raw(x, y)
        terrain = raw & 0x1F
        return (
            not (raw & BIT_IS_LANDBRIDGE)
            and terrain not in (CGT_RIVER, CGT_SEA_LAKE)
            and (bool(raw & BIT_IS_SEA) or terrain in (CGT_SEA_OCEAN, CGT_SEA_COAST))
        )

    def is_water(self, x: int, y: int) -> bool:
        raw = self.tile_raw(x, y)
        if raw & BIT_IS_LANDBRIDGE:
            return False
        cgt = raw & 0x1F
        pf_class = (raw >> 8) & 0x0F
        land_passable = bool(raw & BIT_LAND_PASSABLE)
        if bool(raw & BIT_IS_SEA) or cgt in _SEA_CGTS:
            return True
        if cgt == CGT_RIVER:
            return not land_passable
        if not land_passable and pf_class == 6 and cgt != CGT_MOUNTAIN:
            return True
        return False

    def is_attrition_tile(self, x: int, y: int, *, is_winter: bool = False) -> bool:
        """Return True for static attrition terrain (swamp/marsh/desert) or winter tundra."""
        if x < 0 or y < 0 or x >= self.width or y >= self.height:
            return False
        raw = self.tile_raw(x, y)
        if not (raw & BIT_LAND_PASSABLE) or self.is_water(x, y):
            return False
        cgt = raw & 0x1F
        if cgt in _ATTRITION_CGTS:
            return True
        if is_winter and cgt == CGT_TUNDRA:
            return True
        return False


def classify_raw_tile(raw: int) -> str:
    """Map one packed uint16 terrain tile into '.', 'F', '~', 'B', or '#'."""
    if raw & BIT_IS_LANDBRIDGE:
        return "B"
    cgt = raw & 0x1F
    pf_class = (raw >> 8) & 0x0F
    land_passable = bool(raw & BIT_LAND_PASSABLE)
    is_sea = bool(raw & BIT_IS_SEA)
    if is_sea or cgt in _SEA_CGTS:
        return "~"
    if cgt == CGT_RIVER:
        return "~" if not land_passable else "B"
    # Unfordable major river channels in ATTILA use pf_class == 6 on non-mountain terrain.
    if not land_passable and pf_class == 6 and cgt != CGT_MOUNTAIN:
        return "~"
    if (raw & BIT_CM6_NONZERO) and not (raw & BIT_IS_LANDBRIDGE):
        return "~" if pf_class == 6 else "#"
    if cgt == CGT_MOUNTAIN or (not land_passable):
        return "#"
    if cgt in _FOREST_CGTS:
        return "F"
    return "."


def build_raw_tile(
    *,
    cgt: int = CGT_PLAINS,
    land_passable: bool = True,
    is_sea: bool = False,
    is_landbridge: bool = False,
    pf_class: int = 0,
    edge_barrier: bool = False,
) -> int:
    """Pack terrain flags into the exact uint16 representation produced by state_writer.dll."""
    val = (int(cgt) & 0x1F) | ((int(pf_class) & 0x0F) << 8)
    if land_passable:
        val |= BIT_LAND_PASSABLE
    if is_sea:
        val |= BIT_IS_SEA
    if is_landbridge:
        val |= BIT_IS_LANDBRIDGE
    if edge_barrier:
        val |= BIT_EDGE_BARRIER
    return val


def save_terrain_bin(path: str | Path, tmap: TerrainMap) -> None:
    """Write a TerrainMap cleanly in TWTERR01 format (primarily for tests/tools)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    hdr = HEADER_STRUCT.pack(
        MAGIC,
        tmap.width,
        tmap.height,
        tmap.pf_width or tmap.width,
        tmap.pf_height or tmap.height,
        tmap.gt_count,
        tmap.bridge_count,
        tmap.flags,
    )
    arr = array.array("H", tmap.tiles)
    if arr.itemsize != 2:
        raise ValueError("unexpected uint16 itemsize")
    path.write_bytes(hdr + arr.tobytes())


def load_terrain_bin(path: str | Path) -> TerrainMap:
    """Load and validate a TWTERR01 binary terrain grid."""
    path = Path(path)
    data = path.read_bytes()
    if len(data) < HEADER_STRUCT.size:
        raise ValueError(f"terrain file too small: {path}")
    magic, w, h, pf_w, pf_h, gt_cnt, bridge_cnt, flags = HEADER_STRUCT.unpack_from(data, 0)
    if magic != MAGIC:
        raise ValueError(f"invalid terrain magic {magic!r} in {path}")
    if w <= 0 or h <= 0 or w > 4096 or h > 4096:
        raise ValueError(f"invalid terrain dimensions {w}x{h} in {path}")
    expected_len = HEADER_STRUCT.size + (w * h * 2)
    if len(data) != expected_len:
        raise ValueError(f"terrain file size mismatch: got {len(data)}, expected {expected_len}")
    arr = array.array("H")
    arr.frombytes(data[HEADER_STRUCT.size :])
    if len(arr) != w * h:
        raise ValueError("decoded array count mismatch")
    return TerrainMap(
        width=w,
        height=h,
        tiles=arr,
        pf_width=pf_w,
        pf_height=pf_h,
        gt_count=gt_cnt,
        bridge_count=bridge_cnt,
        flags=flags,
        source_path=str(path),
    )


def _active_mods_signature(used_mods_path: Path | None = None) -> str:
    candidates: list[Path] = []
    if used_mods_path is not None:
        candidates.append(used_mods_path)
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.append(Path(appdata) / "The Creative Assembly" / "Attila" / "scripts" / "used_mods.txt")
    game_root = detect_game_root()
    candidates.append(game_root / "used_mods.txt")
    for p in candidates:
        try:
            if p.is_file():
                norm = "\n".join(
                    line.strip()
                    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines()
                    if line.strip()
                )
                return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:10]
        except OSError:
            pass
    return "vanilla_or_unknown"


def cache_path_for_state(
    state: dict[str, Any],
    *,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    used_mods_path: Path | None = None,
) -> Path:
    """Compute a deterministic mod-and-campaign cache path for a campaign's static terrain."""
    camp = str(state.get("campaign_name") or "campaign")
    safe_camp = re.sub(r"[^A-Za-z0-9._-]+", "_", camp).strip("_") or "campaign"
    sig = _active_mods_signature(used_mods_path=used_mods_path)
    return cache_dir / f"terrain_{safe_camp}_{sig}.twmap"


def load_or_probe_terrain_map(
    state: dict[str, Any],
    *,
    refresh_state: bool = False,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    used_mods_path: Path | None = None,
    probe_fn: Any | None = None,
) -> TerrainMap | None:
    """Return cached TerrainMap or probe running Attila once to populate cache."""
    cache_path = cache_path_for_state(state, cache_dir=cache_dir, used_mods_path=used_mods_path)
    if cache_path.is_file():
        try:
            return load_terrain_bin(cache_path)
        except Exception:  # noqa: BLE001
            pass

    if not refresh_state and probe_fn is None:
        return None

    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        if probe_fn is not None:
            res = probe_fn(str(cache_path))
        else:
            from .executor import sw_write

            cmd = sw_write.build_command(
                [{"type": "probe_terrain_map", "output_path": str(cache_path)}],
                turn_phase="immediate",
            )
            sw_write.write_command(cmd)
            res = sw_write.wait_for_result(cmd["command_id"], timeout_s=15.0)
        act = (res.get("actions") or [{}])[0] if isinstance(res, dict) else {}
        if act.get("ok") and cache_path.is_file():
            return load_terrain_bin(cache_path)
    except Exception:  # noqa: BLE001
        return None
    return None


def _entity_overlays(
    state_or_briefing: dict[str, Any],
    faction_key: str,
    *,
    tmap: TerrainMap | None = None,
    labels_out: dict[tuple[int, int], list[tuple[int, str]]] | None = None,
) -> tuple[
    dict[tuple[int, int], tuple[int, str, str]],
    dict[int, tuple[int, int, str]],
]:
    """Collect grid markers ``(priority, symbol, label)`` and own army positions by CQI.

    Supports both raw ``state.json`` dicts and compact ``briefing`` dicts.
    When ``labels_out`` is supplied, populates all co-located ``(prio, label)`` entries per ``(x, y)``
    so garrisoned/besieged cities still appear in ``Theater cities:`` and tactical ``Markers:``.
    """
    markers: dict[tuple[int, int], tuple[int, str, str]] = {}
    own_armies_by_cqi: dict[int, tuple[int, int, str]] = {}
    labels_by_pt: dict[tuple[int, int], list[tuple[int, str]]] = labels_out if labels_out is not None else {}

    def put_marker(x: Any, y: Any, prio: int, sym: str, label: str) -> None:
        if isinstance(x, bool) or isinstance(y, bool):
            return
        if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
            return
        pt = (int(round(x)), int(round(y)))
        if tmap is not None and (pt[0] < 0 or pt[1] < 0 or pt[0] >= tmap.width or pt[1] >= tmap.height):
            return
        bucket = labels_by_pt.setdefault(pt, [])
        if all(existing_lbl != label for _, existing_lbl in bucket):
            bucket.append((prio, label))
        cur = markers.get(pt)
        if cur is None or prio > cur[0]:
            markers[pt] = (prio, sym, label)

    def _city_label(sym: str, reg: dict[str, Any]) -> str:
        rx, ry = reg.get("x"), reg.get("y")
        coord = f"@({int(round(rx))},{int(round(ry))})" if isinstance(rx, (int, float)) and isinstance(ry, (int, float)) else ""
        rkey = str(reg.get("key") or "")
        rname = str(reg.get("name") or rkey or "city")
        if rkey and rname != rkey:
            return f"{sym}={rname}({rkey}){coord}"
        return f"{sym}={rname}{coord}"

    def _foreign_army_label(sym: str, arm: dict[str, Any], fallback_fk: str) -> str:
        ax, ay = arm.get("x"), arm.get("y")
        coord = f"@({int(round(ax))},{int(round(ry := ay))})" if isinstance(ax, (int, float)) and isinstance(ay, (int, float)) else ""
        aname = str(arm.get("name") or arm.get("general") or arm.get("forename") or fallback_fk)
        meta: list[str] = []
        if arm.get("cqi") is not None:
            meta.append(f"cqi:{arm['cqi']}")
        uc = arm.get("unit_count") if arm.get("unit_count") is not None else arm.get("u")
        if isinstance(uc, int) and not isinstance(uc, bool):
            meta.append(f"{uc}u")
        if arm.get("is_navy"):
            meta.append("navy")
        elif arm.get("is_at_sea"):
            meta.append("sea")
        tag = f"({','.join(meta)})" if meta else ""
        return f"{sym}={aname}{tag}{coord}"

    def assign_own_armies(armies: list[dict[str, Any]]) -> None:
        single = len(armies) == 1
        idx = 1
        for army in armies:
            cqi = army.get("cqi")
            x, y = army.get("x"), army.get("y")
            if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
                continue
            ix, iy = int(round(x)), int(round(y))
            if tmap is not None and (ix < 0 or iy < 0 or ix >= tmap.width or iy >= tmap.height):
                continue
            sym = "S" if single else (str(idx) if idx <= 9 else "S")
            idx += 1
            name = str(army.get("name") or army.get("general") or army.get("forename") or f"army#{cqi}")
            meta: list[str] = []
            if isinstance(cqi, int):
                meta.append(f"cqi:{cqi}")
            uc = army.get("unit_count")
            if isinstance(uc, int) and not isinstance(uc, bool):
                meta.append(f"{uc}u")
            if army.get("is_navy"):
                meta.append("navy")
            elif army.get("is_at_sea"):
                meta.append("sea")
            tag = f"({','.join(meta)})" if meta else ""
            if isinstance(cqi, int):
                own_armies_by_cqi[cqi] = (ix, iy, sym)
            put_marker(ix, iy, 50, sym, f"{sym}={name}{tag}@({ix},{iy})")

    if "our_faction" in state_or_briefing:
        our = state_or_briefing.get("our_faction") or {}
        wars = set(our.get("at_war_with") or [])
        allies = set(our.get("allied_with") or []) | set(our.get("defensive_allies_with") or []) | set(our.get("military_allies_with") or [])
        for reg in our.get("regions") or []:
            put_marker(reg.get("x"), reg.get("y"), 20, "H", _city_label("H", reg))
        assign_own_armies(list(our.get("armies") or []))
        for fac in state_or_briefing.get("notable_factions") or []:
            fk = str(fac.get("key") or "")
            is_enemy = fk in wars or bool(fac.get("at_war")) or fac.get("relation") == "at_war" or "rebel" in fk.lower()
            is_ally = fk in allies
            r_prio, r_sym = (18, "X") if is_enemy else (14, "c")
            a_prio, a_sym = (40, "E") if is_enemy else ((34, "A") if is_ally else (30, "N"))
            for reg in fac.get("nearby_regions") or []:
                put_marker(reg.get("x"), reg.get("y"), r_prio, r_sym, _city_label(r_sym, reg))
            for arm in fac.get("nearby_armies") or []:
                ax, ay = arm.get("x"), arm.get("y")
                if isinstance(ax, (int, float)) and isinstance(ay, (int, float)):
                    put_marker(ax, ay, a_prio, a_sym, _foreign_army_label(a_sym, arm, fk))
        return markers, own_armies_by_cqi

    factions = state_or_briefing.get("factions") or []
    own_fac = next((f for f in factions if f.get("key") == faction_key), None) or {}
    wars = set(own_fac.get("at_war_with") or [])
    allies = set(own_fac.get("allied_with") or [])
    for reg in state_or_briefing.get("regions") or []:
        owner = str(reg.get("owner") or "")
        if owner == faction_key:
            put_marker(reg.get("x"), reg.get("y"), 20, "H", _city_label("H", reg))
        elif owner in wars or "rebel" in owner.lower():
            put_marker(reg.get("x"), reg.get("y"), 18, "X", _city_label("X", reg))
        elif owner:
            put_marker(reg.get("x"), reg.get("y"), 14, "c", _city_label("c", reg))
    own_mobile = [
        ch
        for ch in (own_fac.get("characters") or [])
        if isinstance(ch, dict) and ch.get("force_cqi") is not None
    ]
    assign_own_armies(own_mobile)
    own_spot_pts: list[tuple[int, int]] = [
        pt for pt, bucket in labels_by_pt.items() if any(p in (20, 50) for p, _ in bucket)
    ]
    for fac in factions:
        fk = str(fac.get("key") or "")
        if fk == faction_key:
            continue
        is_enemy = fk in wars or "rebel" in fk.lower()
        is_ally = fk in allies
        a_prio, a_sym = (40, "E") if is_enemy else ((34, "A") if is_ally else (30, "N"))
        for ch in fac.get("characters") or []:
            if not isinstance(ch, dict) or ch.get("force_cqi") is None:
                continue
            cx, cy = ch.get("x"), ch.get("y")
            if isinstance(cx, (int, float)) and isinstance(cy, (int, float)):
                if ch.get("is_ambushing") or ch.get("is_hidden"):
                    if not own_spot_pts or min(
                        ((float(cx) - sx) ** 2 + (float(cy) - sy) ** 2) ** 0.5
                        for sx, sy in own_spot_pts
                    ) > 6.0:
                        continue
                put_marker(cx, cy, a_prio, a_sym, _foreign_army_label(a_sym, ch, fk))
    return markers, own_armies_by_cqi


def _format_grid_with_rulers(
    rows: list[tuple[int, str]],
    x_coords: list[int],
    *,
    tick_step: int,
) -> list[str]:
    """Attach aligned top X-axis ticks and left Y-axis coordinates around a char grid."""
    ncols = len(x_coords)
    label_chars = [" "] * (ncols + 6)
    tick_chars = [" "] * ncols
    for col, wx in enumerate(x_coords):
        if col == 0 or col == ncols - 1 or (col % tick_step == 0):
            tick_chars[col] = "|"
            s = str(wx)
            if col + len(s) <= len(label_chars):
                # Avoid colliding into the preceding label on narrow right edges
                prev_clear = col == 0 or label_chars[col - 1] == " "
                if prev_clear and all(label_chars[col + j] == " " for j in range(len(s))):
                    for j, ch in enumerate(s):
                        label_chars[col + j] = ch

    pad = " " * 7
    out = [
        f"{pad}{''.join(label_chars).rstrip()}",
        f"{pad}{''.join(tick_chars).rstrip()}",
    ]
    for wy, line in rows:
        out.append(f"{wy:>4} | {line} |")
    return out


def _render_patch_block(
    tmap: TerrainMap,
    markers: dict[tuple[int, int], tuple[int, str, str]],
    *,
    x0: int,
    x1: int,
    y0: int,
    y1: int,
    title: str,
    cold_y_threshold: float | None = None,
    labels_by_pt: dict[tuple[int, int], list[tuple[int, str]]] | None = None,
) -> str:
    """Render a 1:1 (step=1) local tactical terrain grid with coordinate rulers."""
    cx0 = max(0, min(tmap.width - 1, x0))
    cx1 = max(cx0, min(tmap.width - 1, x1))
    cy0 = max(0, min(tmap.height - 1, y0))
    cy1 = max(cy0, min(tmap.height - 1, y1))

    x_coords = list(range(cx0, cx1 + 1))
    rows: list[tuple[int, str]] = []
    shown_labels: list[tuple[int, str]] = []
    seen_pts: set[tuple[int, int]] = set()

    # North (+y) at top down to South (-y) at bottom.
    for y in range(cy1, cy0 - 1, -1):
        in_winter_band = cold_y_threshold is not None and y > cold_y_threshold
        chars: list[str] = []
        for x in x_coords:
            mk = markers.get((x, y))
            if mk is not None:
                chars.append(mk[1])
                if (x, y) not in seen_pts:
                    seen_pts.add((x, y))
                    if labels_by_pt is not None and (x, y) in labels_by_pt:
                        shown_labels.extend(labels_by_pt[(x, y)])
                    else:
                        shown_labels.append((mk[0], mk[2]))
            else:
                base_sym = tmap.classify(x, y)
                if base_sym in (".", "F") and (
                    in_winter_band
                    or (tmap.tile_raw(x, y) & 0x1F) in _ATTRITION_CGTS
                    or (cold_y_threshold is not None and (tmap.tile_raw(x, y) & 0x1F) == CGT_TUNDRA)
                ):
                    chars.append("!")
                else:
                    chars.append(base_sym)
        rows.append((y, "".join(chars)))

    lines = [f"{title} [1:1 tile, x={cx0}..{cx1}, y={cy0}..{cy1}]:"]
    lines.extend(_format_grid_with_rulers(rows, x_coords, tick_step=5))
    if shown_labels:
        # Ensure own/enemy cities (H=/X=) are never truncated behind neutral N= passersby in dense patches.
        arm_lbls = sorted([it for it in shown_labels if it[0] >= 30], key=lambda item: (-item[0], item[1]))
        city_lbls = sorted([it for it in shown_labels if it[0] < 30], key=lambda item: (-item[0], item[1]))
        combined = [lbl for _, lbl in arm_lbls[:12]] + [lbl for _, lbl in city_lbls[:12]]
        lines.append("Markers: " + "; ".join(combined))
    return "\n".join(lines)


def _touches_sea_tile(tmap: TerrainMap, x: int, y: int) -> bool:
    for dy in (-1, 0, 1):
        ny = y + dy
        if ny < 0 or ny >= tmap.height:
            continue
        for dx in (-1, 0, 1):
            nx = x + dx
            if nx < 0 or nx >= tmap.width:
                continue
            nraw = tmap.tile_raw(nx, ny)
            if (nraw & BIT_IS_SEA) or ((nraw & 0x1F) in _SEA_CGTS):
                return True
    return False


def _aggregate_cell_clean(
    tmap: TerrainMap,
    markers: dict[tuple[int, int], tuple[int, str, str]],
    *,
    gx0: int,
    gx1: int,
    gy0: int,
    gy1: int,
    labels_by_pt: dict[tuple[int, int], list[tuple[int, str]]] | None = None,
) -> tuple[str, list[tuple[int, str]]]:
    """Aggregate a cell for STRATEGIC THEATER using ONLY markers, sea ('~'), sea-straits ('B'), and land ('.')."""
    best_mk: tuple[int, str, str] | None = None
    block_notes: list[tuple[int, str]] = []
    total = 0
    sea_cnt = 0
    strait_bridge = False

    for y in range(gy0, gy1 + 1):
        for x in range(gx0, gx1 + 1):
            mk = markers.get((x, y))
            if mk is not None:
                if labels_by_pt is not None and (x, y) in labels_by_pt:
                    block_notes.extend(labels_by_pt[(x, y)])
                else:
                    block_notes.append((mk[0], mk[2]))
                if best_mk is None or mk[0] > best_mk[0]:
                    best_mk = mk
            total += 1
            raw = tmap.tile_raw(x, y)
            if (raw & BIT_IS_LANDBRIDGE) and _touches_sea_tile(tmap, x, y):
                strait_bridge = True
            elif (raw & BIT_IS_SEA) or ((raw & 0x1F) in _SEA_CGTS):
                sea_cnt += 1

    if best_mk is not None:
        return best_mk[1], block_notes
    if strait_bridge:
        return "B", block_notes
    if total > 0 and sea_cnt * 2 > total:
        return "~", block_notes
    return ".", block_notes


def _compute_overview_bbox(
    tmap: TerrainMap,
    markers: dict[tuple[int, int], tuple[int, str, str]],
    labels_by_pt: dict[tuple[int, int], list[tuple[int, str]]] | None = None,
) -> tuple[int, int, int, int] | None:
    """Frame STRATEGIC THEATER around own cities/armies + nearby fronts, ignoring >85-tile distant outliers."""
    in_bounds = [
        pt for pt in markers
        if 0 <= pt[0] < tmap.width and 0 <= pt[1] < tmap.height
    ]
    if not in_bounds:
        return None
    if labels_by_pt is not None:
        own_pts = [pt for pt in in_bounds if any(p in (20, 50) for p, _ in labels_by_pt.get(pt, ()))]
    else:
        own_pts = [pt for pt in in_bounds if markers[pt][0] in (20, 50)]
    if own_pts:
        own_set = set(own_pts)
        kept_pts = list(own_pts)
        for pt in in_bounds:
            if pt in own_set:
                continue
            if min(math.hypot(pt[0] - ox, pt[1] - oy) for ox, oy in own_pts) <= 85.0:
                kept_pts.append(pt)
    else:
        kept_pts = in_bounds

    xs = [pt[0] for pt in kept_pts]
    ys = [pt[1] for pt in kept_pts]
    pad_x, pad_y = 14, 10
    bx0 = max(0, min(xs) - pad_x)
    by0 = max(0, min(ys) - pad_y)
    bx1 = min(tmap.width - 1, max(xs) + pad_x)
    by1 = min(tmap.height - 1, max(ys) + pad_y)
    if bx0 > bx1 or by0 > by1:
        return None
    return (bx0, by0, bx1, by1)


def _render_overview_block(
    tmap: TerrainMap,
    markers: dict[tuple[int, int], tuple[int, str, str]],
    *,
    bbox: tuple[int, int, int, int],
    max_cols: int = 56,
    max_rows: int = 20,
    cold_y_threshold: float | None = None,
    labels_by_pt: dict[tuple[int, int], list[tuple[int, str]]] | None = None,
) -> str:
    """Render a clean land ('.') / sea ('~') strategic theater map with full city & army key+coord lists."""
    _ = cold_y_threshold  # overview deliberately omits '!', 'F', and '#' terrain noise
    bx0, by0, bx1, by1 = bbox
    bx0 = max(0, bx0)
    by0 = max(0, by0)
    bx1 = min(tmap.width - 1, bx1)
    by1 = min(tmap.height - 1, by1)
    if bx0 > bx1 or by0 > by1:
        return ""
    span_x = max(1, bx1 - bx0 + 1)
    span_y = max(1, by1 - by0 + 1)

    step_x = max(1, (span_x + max_cols - 1) // max_cols)
    step_y = max(1, (span_y + max_rows - 1) // max_rows)
    # Keep cell aspect ratio balanced so North-South vs East-West isn't heavily squished.
    if step_y > step_x * 1.5 and max_rows < 24:
        step_y = max(1, (span_y + 23) // 24)
    elif step_x > step_y * 1.6:
        step_y = min(max(step_y, int(round(step_x * 0.75))), max(1, span_y))

    x_starts = list(range(bx0, bx1 + 1, step_x))
    y_starts = list(range(by0, by1 + 1, step_y))
    if not x_starts or not y_starts:
        return ""
    x_centers = [(xs + min(bx1, xs + step_x - 1)) // 2 for xs in x_starts]

    rows: list[tuple[int, str]] = []
    overview_notes: list[tuple[int, str]] = []
    seen_notes: set[str] = set()
    for ys in reversed(y_starts):
        ye = min(by1, ys + step_y - 1)
        ymid = (ys + ye) // 2
        chars: list[str] = []
        for xs in x_starts:
            xe = min(bx1, xs + step_x - 1)
            ch, notes = _aggregate_cell_clean(
                tmap,
                markers,
                gx0=xs,
                gx1=xe,
                gy0=ys,
                gy1=ye,
                labels_by_pt=labels_by_pt,
            )
            chars.append(ch)
            for prio, lbl in notes:
                if lbl not in seen_notes:
                    seen_notes.add(lbl)
                    overview_notes.append((prio, lbl))
        rows.append((ymid, "".join(chars)))

    tick_step = max(6, len(x_centers) // 6)
    lines = [
        f"STRATEGIC THEATER [sea='~', land='.', x={bx0}..{bx1}, y={by0}..{by1}, ~{step_x}x{step_y} tiles/cell]:"
    ]
    lines.extend(_format_grid_with_rulers(rows, x_centers, tick_step=tick_step))
    if overview_notes:
        army_notes = [it for it in overview_notes if it[0] >= 30]
        city_notes = [it for it in overview_notes if it[0] < 30]
        army_notes.sort(key=lambda item: (-item[0], item[1]))
        city_notes.sort(key=lambda item: (-item[0], item[1]))
        if army_notes:
            lines.append("Theater armies: " + "; ".join(lbl for _, lbl in army_notes[:12]))
        if city_notes:
            lines.append("Theater cities: " + "; ".join(lbl for _, lbl in city_notes[:16]))
    return "\n".join(lines)


def _clamp_expand(c0: int, c1: int, want0: int, want1: int, limit: int) -> tuple[int, int]:
    """Expand interval ``[c0, c1]`` toward ``[want0, want1]`` without shrinking or exceeding ``limit``."""
    n0, n1 = min(c0, want0), max(c1, want1)
    if n1 - n0 + 1 <= limit:
        return n0, n1
    budget = max(0, limit - (c1 - c0 + 1))
    add_low = min(c0 - n0, budget // 2)
    add_high = min(n1 - c1, budget - add_low)
    rem = budget - add_low - add_high
    if rem > 0 and (c0 - n0) > add_low:
        add_low = min(c0 - n0, add_low + rem)
    return c0 - add_low, c1 + add_high


def _select_tactical_patches(
    state_or_briefing: dict[str, Any],
    faction_key: str,
    tmap: TerrainMap,
    markers: dict[tuple[int, int], tuple[int, str, str]],
    own_armies_by_cqi: dict[int, tuple[int, int, str]],
    *,
    max_patches: int = 2,
    labels_by_pt: dict[tuple[int, int], list[tuple[int, str]]] | None = None,
) -> list[tuple[str, int, int, int, int]]:
    """Choose 1-2 larger, merged, target-framed 1:1 tactical windows only when local terrain is actionable."""
    if labels_by_pt is not None:
        enemy_pts = [
            pt for pt, bucket in labels_by_pt.items()
            if any(lbl.startswith(("E=", "X=")) for _, lbl in bucket)
        ]
    else:
        enemy_pts = [pt for pt, (_, sym, _) in markers.items() if sym in ("E", "X")]
    threatened_own_pts: list[tuple[int, int]] = []
    if "our_faction" in state_or_briefing:
        for oreg in (state_or_briefing.get("our_faction") or {}).get("regions") or []:
            if isinstance(oreg, dict) and (oreg.get("under_siege") or oreg.get("threatened") or oreg.get("rebel_army_present")):
                rx, ry = oreg.get("x"), oreg.get("y")
                if isinstance(rx, (int, float)) and isinstance(ry, (int, float)):
                    ix, iy = int(round(rx)), int(round(ry))
                    if 0 <= ix < tmap.width and 0 <= iy < tmap.height:
                        threatened_own_pts.append((ix, iy))

    def nearest_enemy_dist(px: int, py: int) -> float:
        if not enemy_pts:
            return 9999.0
        return min(math.hypot(px - ex, py - ey) for ex, ey in enemy_pts)

    our_armies = (
        (state_or_briefing.get("our_faction") or {}).get("armies")
        if "our_faction" in state_or_briefing
        else [
            ch
            for f in (state_or_briefing.get("factions") or [])
            if f.get("key") == faction_key
            for ch in (f.get("characters") or [])
            if isinstance(ch, dict) and ch.get("force_cqi") is not None
        ]
    ) or []

    half_w, half_h = 18, 11
    max_w, max_h = 58, 38
    # (score, ax, ay, core_x0, core_y0, core_x1, core_y1, bx0, by0, bx1, by1, title)
    candidates: list[tuple[float, int, int, int, int, int, int, int, int, int, int, str]] = []

    for arm in our_armies:
        cqi = arm.get("cqi")
        if cqi not in own_armies_by_cqi:
            continue
        ax, ay, sym = own_armies_by_cqi[cqi]
        stance = str(arm.get("stance") or "DEFAULT")
        can_move = arm.get("can_move", True)
        is_besieging = bool(arm.get("is_besieging"))
        in_settlement = bool(arm.get("in_settlement"))
        is_at_sea = bool(arm.get("is_at_sea") or arm.get("is_navy"))
        # Skip genuinely exhausted armies in DEFAULT/MARCH that have 0 MP left and are not besieging.
        if can_move is False and stance in ("DEFAULT", "MARCH") and not is_besieging:
            continue
        dist_e = nearest_enemy_dist(ax, ay)
        # Skip calm garrisoned armies far from any enemy (>38 tiles) when local 1:1 terrain isn't needed.
        if in_settlement and not is_besieging and not is_at_sea and dist_e > 38.0 and (ax, ay) not in threatened_own_pts:
            continue

        score = 0.0
        if can_move:
            score += 40.0
        elif stance not in ("DEFAULT", "MARCH"):
            score += 25.0  # can exit MUSTER/SET_CAMP/AMBUSH/RAIDING to move
        if is_besieging:
            score += 50.0
        if not in_settlement:
            score += 20.0
        score += max(0.0, 120.0 - dist_e)

        # Essential core around the army + nearby tactical targets/threats within 26 tiles,
        # plus wider solo comfort padding (half_w x half_h) clamped to map bounds upfront.
        w_max, h_max = tmap.width - 1, tmap.height - 1
        cx0, cx1 = max(0, ax - 8), min(w_max, ax + 8)
        cy0, cy1 = max(0, ay - 6), min(h_max, ay + 6)
        bx0, bx1 = max(0, ax - half_w), min(w_max, ax + half_w)
        by0, by1 = max(0, ay - half_h), min(h_max, ay + half_h)
        nearby_targets = sorted(
            [
                (math.hypot(ax - px, ay - py), px, py)
                for px, py in [*enemy_pts, *threatened_own_pts]
                if math.hypot(ax - px, ay - py) <= 26.0
            ],
            key=lambda it: it[0],
        )
        for _d, tx, ty in nearby_targets[:4]:
            tx0, tx1 = max(0, tx - 4), min(w_max, tx + 4)
            ty0, ty1 = max(0, ty - 3), min(h_max, ty + 3)
            ncx0, ncx1 = min(cx0, tx0), max(cx1, tx1)
            ncy0, ncy1 = min(cy0, ty0), max(cy1, ty1)
            if (ncx1 - ncx0 + 1) <= max_w and (ncy1 - ncy0 + 1) <= max_h:
                cx0, cx1, cy0, cy1 = ncx0, ncx1, ncy0, ncy1
            bx0, bx1 = _clamp_expand(cx0, cx1, min(bx0, tx0), max(bx1, tx1), max_w)
            by0, by1 = _clamp_expand(cy0, cy1, min(by0, ty0), max(by1, ty1), max_h)

        name = str(arm.get("name") or arm.get("general") or arm.get("forename") or f"army#{cqi}")
        candidates.append((score, ax, ay, cx0, cy0, cx1, cy1, bx0, by0, bx1, by1, f"TACTICAL PATCH ({sym}={name})"))

    if not candidates and threatened_own_pts:
        # Fallback to threatened/besieged own city if no actionable mobile army qualified.
        tx, ty = threatened_own_pts[0]
        w_max, h_max = tmap.width - 1, tmap.height - 1
        mk = markers.get((tx, ty))
        lbl = mk[2].split("@", 1)[0] if mk else "H=city"
        candidates.append(
            (
                15.0,
                tx,
                ty,
                max(0, tx - 8),
                max(0, ty - 6),
                min(w_max, tx + 8),
                min(h_max, ty + 6),
                max(0, tx - half_w),
                max(0, ty - half_h),
                min(w_max, tx + half_w),
                min(h_max, ty + half_h),
                f"TACTICAL PATCH ({lbl})",
            )
        )

    if not candidates:
        return []

    candidates.sort(key=lambda item: (-item[0], item[11]))
    # Merge nearby armies/fronts into one larger unified 1:1 patch whenever their essential cores fit
    # within max_w x max_h, using remaining padding budget without wasting columns on empty far edges.
    # Each cluster stores (core_x0, core_y0, core_x1, core_y1, pad_x0, pad_y0, pad_x1, pad_y1, title).
    clusters: list[tuple[int, int, int, int, int, int, int, int, str]] = []
    for _, ax, ay, cx0, cy0, cx1, cy1, bx0, by0, bx1, by1, title in candidates:
        short_tag = title.split("(", 1)[-1].rstrip(")")
        merged = False
        for idx, (ux0, uy0, ux1, uy1, px0, py0, px1, py1, ctitle) in enumerate(clusters):
            mcx0, mcx1 = min(ux0, cx0), max(ux1, cx1)
            mcy0, mcy1 = min(uy0, cy0), max(uy1, cy1)
            merged_title = f"{ctitle[:-1]} + {short_tag})" if ctitle.endswith(")") else f"{ctitle} + {short_tag}"
            if (mcx1 - mcx0 + 1) <= max_w and (mcy1 - mcy0 + 1) <= max_h:
                npx0, npx1 = _clamp_expand(mcx0, mcx1, min(px0, bx0), max(px1, bx1), max_w)
                npy0, npy1 = _clamp_expand(mcy0, mcy1, min(py0, by0), max(py1, by1), max_h)
                clusters[idx] = (mcx0, mcy0, mcx1, mcy1, npx0, npy0, npx1, npy1, merged_title)
                merged = True
                break
            if (px0 + 3) <= ax <= (px1 - 3) and (py0 + 2) <= ay <= (py1 - 2):
                npx0, npx1 = _clamp_expand(px0, px1, bx0, bx1, max_w)
                npy0, npy1 = _clamp_expand(py0, py1, by0, by1, max_h)
                clusters[idx] = (ux0, uy0, ux1, uy1, npx0, npy0, npx1, npy1, merged_title)
                merged = True
                break
        if not merged and len(clusters) < max_patches:
            clusters.append((cx0, cy0, cx1, cy1, bx0, by0, bx1, by1, title))

    out: list[tuple[str, int, int, int, int]] = []
    for _ux0, _uy0, _ux1, _uy1, x0, y0, x1, y1, title in clusters:
        cx0 = max(0, x0)
        cx1 = min(tmap.width - 1, x1)
        cy0 = max(0, y0)
        cy1 = min(tmap.height - 1, y1)
        if cx0 <= cx1 and cy0 <= cy1:
            out.append((title, cx0, cy0, cx1, cy1))
    return out


def render_briefing_maps(
    tmap: TerrainMap,
    state_or_briefing: dict[str, Any],
    faction_key: str,
    *,
    max_patches: int = 2,
) -> str:
    """Render clean land/sea strategic theater + larger merged 1:1 tactical patch(es) when needed."""
    from . import config as _cfg

    mode = str(getattr(_cfg, "TERRAIN_MAP_MODE", "standard") or "standard").strip().lower()
    if mode == "off" or tmap.width <= 0 or tmap.height <= 0:
        return ""
    labels_by_pt: dict[tuple[int, int], list[tuple[int, str]]] = {}
    markers, own_armies_by_cqi = _entity_overlays(
        state_or_briefing, faction_key, tmap=tmap, labels_out=labels_by_pt
    )
    if not markers:
        return ""

    bbox = _compute_overview_bbox(tmap, markers, labels_by_pt=labels_by_pt)
    if bbox is None:
        return ""
    patches = _select_tactical_patches(
        state_or_briefing,
        faction_key,
        tmap,
        markers,
        own_armies_by_cqi,
        max_patches=max_patches,
        labels_by_pt=labels_by_pt,
    )

    cold_y_threshold = winter_cold_y_threshold(state_or_briefing, terrain_map=tmap)
    sections: list[str] = []
    span_x = bbox[2] - bbox[0] + 1
    span_y = bbox[3] - bbox[1] + 1
    in_bbox_pts = [
        pt for pt in markers
        if bbox[0] <= pt[0] <= bbox[2] and bbox[1] <= pt[1] <= bbox[3]
    ] or list(markers.keys())
    single_patch_covers_all = (
        len(patches) == 1
        and patches[0][1] <= min(pt[0] for pt in in_bbox_pts)
        and patches[0][3] >= max(pt[0] for pt in in_bbox_pts)
        and patches[0][2] <= min(pt[1] for pt in in_bbox_pts)
        and patches[0][4] >= max(pt[1] for pt in in_bbox_pts)
    )
    if mode != "tactical_only" and (span_x > 46 or span_y > 24 or not patches) and not single_patch_covers_all:
        ov = _render_overview_block(
            tmap,
            markers,
            bbox=bbox,
            cold_y_threshold=cold_y_threshold,
            labels_by_pt=labels_by_pt,
        )
        if ov:
            sections.append(ov)

    for title, x0, y0, x1, y1 in patches:
        sections.append(
            _render_patch_block(
                tmap,
                markers,
                x0=x0,
                x1=x1,
                y0=y0,
                y1=y1,
                title=title,
                cold_y_threshold=cold_y_threshold,
                labels_by_pt=labels_by_pt,
            )
        )

    if not sections:
        return ""
    return _append_terrain_legend(sections)


def _append_terrain_legend(sections: list[str]) -> str:
    has_attrition_tiles = any(
        "!" in line.split("|", 2)[1]
        for sec in sections
        for line in sec.splitlines()
        if "|" in line and len(line.split("|", 2)) >= 2
    )
    sections.append(TERRAIN_LEGEND_TEXT + (TERRAIN_ATTRITION_LEGEND if has_attrition_tiles else ""))
    return "\n\n".join(sections)


def render_stuck_move_patch(
    tmap: TerrainMap,
    briefing: dict[str, Any],
    faction_key: str,
    stuck_cqis: set[int],
) -> str:
    """Render compact 1:1 reroute patch(es) centered on stuck_move armies."""
    if not stuck_cqis or tmap.width <= 0 or tmap.height <= 0:
        return ""
    labels_by_pt: dict[tuple[int, int], list[tuple[int, str]]] = {}
    markers, own_armies_by_cqi = _entity_overlays(
        briefing, faction_key, tmap=tmap, labels_out=labels_by_pt
    )
    cold_y_threshold = winter_cold_y_threshold(briefing, terrain_map=tmap)
    blocks: list[str] = []
    for cqi in sorted(stuck_cqis)[:2]:
        pos = own_armies_by_cqi.get(cqi)
        if not pos:
            continue
        ax, ay, sym = pos
        blocks.append(
            _render_patch_block(
                tmap,
                markers,
                x0=ax - 13,
                x1=ax + 13,
                y0=ay - 6,
                y1=ay + 6,
                title=f"REROUTE PATCH ({sym}/cqi={cqi})",
                cold_y_threshold=cold_y_threshold,
                labels_by_pt=labels_by_pt,
            )
        )
    if not blocks:
        return ""
    return _append_terrain_legend(blocks)


def collect_astar_obstacles(
    state_or_briefing: dict[str, Any],
    faction_key: str,
) -> tuple[set[tuple[int, int]], set[tuple[int, int]]]:
    """Collect hard-blocked tiles (stacks/foreign cities) and ZoC buffer tiles for land A*."""
    hard_blocked: set[tuple[int, int]] = set()
    zoc_tiles: set[tuple[int, int]] = set()
    if "our_faction" not in state_or_briefing:
        return hard_blocked, zoc_tiles

    our = state_or_briefing.get("our_faction") or {}
    wars = set(our.get("at_war_with") or [])
    allied_factions = (
        set(our.get("allied_with") or [])
        | set(our.get("defensive_allies_with") or [])
        | set(our.get("military_allies_with") or [])
        | set(our.get("vassals") or [])
        | set(our.get("vassal_of") or [])
    )
    for own_arm in our.get("armies") or []:
        if own_arm.get("is_navy") or own_arm.get("is_at_sea"):
            continue
        ax, ay = own_arm.get("x"), own_arm.get("y")
        if isinstance(ax, (int, float)) and isinstance(ay, (int, float)):
            hard_blocked.add((int(round(float(ax))), int(round(float(ay)))))

    for fac in state_or_briefing.get("notable_factions") or []:
        if not isinstance(fac, dict):
            continue
        fk = str(fac.get("key") or "")
        is_hostile = fk in wars or bool(fac.get("at_war")) or fac.get("relation") == "at_war" or "rebel" in fk.lower()
        t_us = set(fac.get("treaties_with_us") or [])
        is_ally = (
            fk in allied_factions
            or fac.get("relation") == "allied"
            or bool(t_us & {"alliance", "defensive_alliance", "military_alliance", "target_is_our_vassal", "we_are_vassal_of", "military_access"})
        )
        for reg in fac.get("nearby_regions") or []:
            rx, ry = reg.get("x"), reg.get("y")
            if isinstance(rx, (int, float)) and isinstance(ry, (int, float)):
                ix, iy = int(round(float(rx))), int(round(float(ry)))
                hard_blocked.add((ix, iy))
                if is_hostile:
                    for dx in range(-2, 3):
                        for dy in range(-2, 3):
                            if dx * dx + dy * dy <= 4:
                                zoc_tiles.add((ix + dx, iy + dy))
        for arm in fac.get("nearby_armies") or []:
            if arm.get("is_navy") or arm.get("is_at_sea"):
                continue
            ax, ay = arm.get("x"), arm.get("y")
            if isinstance(ax, (int, float)) and isinstance(ay, (int, float)):
                ix, iy = int(round(float(ax))), int(round(float(ay)))
                hard_blocked.add((ix, iy))
                if is_hostile:
                    for dx in range(-2, 3):
                        for dy in range(-2, 3):
                            if dx * dx + dy * dy <= 4:
                                zoc_tiles.add((ix + dx, iy + dy))
                elif not is_ally:
                    for dx in range(-1, 2):
                        for dy in range(-1, 2):
                            zoc_tiles.add((ix + dx, iy + dy))
    return hard_blocked, zoc_tiles


def _is_walkable_land(
    tmap: TerrainMap,
    x: int,
    y: int,
    blocked: set[tuple[int, int]] | frozenset[tuple[int, int]],
    allowed: set[tuple[int, int]] | frozenset[tuple[int, int]] = frozenset(),
) -> bool:
    if x < 0 or y < 0 or x >= tmap.width or y >= tmap.height:
        return False
    pt = (x, y)
    if pt in allowed:
        return True
    if pt in blocked:
        return False
    raw = tmap.tile_raw(x, y)
    if raw & BIT_IS_LANDBRIDGE:
        return True
    if raw & BIT_CM6_NONZERO:
        return False
    return tmap.is_land_passable(x, y) and not tmap.is_water(x, y)


def snap_passable_tile(
    tmap: TerrainMap,
    target: tuple[int, int],
    *,
    blocked: set[tuple[int, int]] | frozenset[tuple[int, int]] = frozenset(),
    zoc: set[tuple[int, int]] | frozenset[tuple[int, int]] = frozenset(),
    prefer_from: tuple[int, int] | None = None,
    max_radius: int = 6,
) -> tuple[int, int]:
    """Return `target` if valid open land, else nearest walkable non-blocked tile."""
    tx = max(0, min(tmap.width - 1, int(target[0])))
    ty = max(0, min(tmap.height - 1, int(target[1])))
    if _is_walkable_land(tmap, tx, ty, blocked):
        return (tx, ty)

    candidates: list[tuple[tuple[int, float, float, int, int], tuple[int, int]]] = []
    for r in range(1, max_radius + 1):
        for dx in range(-r, r + 1):
            for dy in range(-r, r + 1):
                if max(abs(dx), abs(dy)) != r:
                    continue
                nx, ny = tx + dx, ty + dy
                if not _is_walkable_land(tmap, nx, ny, blocked):
                    continue
                d_goal = math.hypot(dx, dy)
                d_pref = math.hypot(nx - prefer_from[0], ny - prefer_from[1]) if prefer_from else 0.0
                score = (1 if (nx, ny) in zoc else 0, d_goal, d_pref, ny, nx)
                candidates.append((score, (nx, ny)))
        if candidates:
            candidates.sort(key=lambda item: item[0])
            return candidates[0][1]
    return (tx, ty)


def _segment_clear(
    tmap: TerrainMap,
    a: tuple[int, int],
    b: tuple[int, int],
    blocked: set[tuple[int, int]] | frozenset[tuple[int, int]],
    zoc: set[tuple[int, int]] | frozenset[tuple[int, int]],
    allowed: set[tuple[int, int]] | frozenset[tuple[int, int]],
) -> bool:
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    steps = max(abs(dx), abs(dy), 1) * 2
    prev = a
    for i in range(1, steps + 1):
        cx = int(round(a[0] + (dx * i) / steps))
        cy = int(round(a[1] + (dy * i) / steps))
        pt = (cx, cy)
        if pt != prev:
            if not _is_walkable_land(tmap, cx, cy, blocked, allowed):
                return False
            if pt not in allowed and pt in zoc:
                return False
            if cx != prev[0] and cy != prev[1]:
                if not (
                    _is_walkable_land(tmap, cx, prev[1], blocked, allowed)
                    and _is_walkable_land(tmap, prev[0], cy, blocked, allowed)
                ):
                    return False
            prev = pt
    return True


def nearest_boarding_tile(
    tmap: TerrainMap,
    start_xy: tuple[int, int],
    near_xy: tuple[int, int],
    max_radius: int = 10,
) -> tuple[int, int] | None:
    """Open-sea tile closest to `near_xy` that touches land the army at `start_xy` can walk to (None if none)."""
    if not (0 <= start_xy[0] < tmap.width and 0 <= start_xy[1] < tmap.height):
        return None
    start = snap_passable_tile(tmap, start_xy, max_radius=1)
    nx, ny = near_xy
    for radius in range(0, max_radius + 1):
        ring = [
            (nx + dx, ny + dy)
            for dx in range(-radius, radius + 1)
            for dy in range(-radius, radius + 1)
            if max(abs(dx), abs(dy)) == radius
        ]
        ring.sort(key=lambda p: (math.hypot(p[0] - nx, p[1] - ny), math.hypot(p[0] - start[0], p[1] - start[1])))
        for wx, wy in ring:
            if not (0 <= wx < tmap.width and 0 <= wy < tmap.height) or not tmap.is_open_sea(wx, wy):
                continue
            if any(
                tmap.is_land_passable(lx, ly) and not tmap.is_water(lx, ly)
                and find_land_path(tmap, start, (lx, ly), margin=12, max_expansions=800) is not None
                for lx in range(wx - 1, wx + 2)
                for ly in range(wy - 1, wy + 2)
                if (lx, ly) != (wx, wy)
            ):
                return (wx, wy)
    return None


def check_cross_sea_embark(
    tmap: TerrainMap,
    start_xy: tuple[int, int],
    target_xy: tuple[int, int],
) -> tuple[bool, tuple[int, int] | None]:
    """Check for a genuine sea crossing and find a nearby reachable shore, if any."""
    sx, sy = start_xy
    tx, ty = target_xy
    if not all(0 <= x < tmap.width and 0 <= y < tmap.height for x, y in (start_xy, target_xy)):
        return False, None
    if math.hypot(tx - sx, ty - sy) <= 3.5:
        return False, None

    steps = max(abs(tx - sx), abs(ty - sy)) * 2
    if not any(
        tmap.is_open_sea(round(sx + (tx - sx) * i / steps), round(sy + (ty - sy) * i / steps))
        for i in range(1, steps)
    ):
        return False, None
    start = snap_passable_tile(tmap, start_xy, max_radius=1)
    target = snap_passable_tile(tmap, target_xy, max_radius=1)
    if find_land_path(tmap, start, target) is not None:
        return False, None

    best_water = None
    best_score = None
    for radius in range(1, 9):
        for dx in range(-radius, radius + 1):
            for dy in range(-radius, radius + 1):
                if max(abs(dx), abs(dy)) != radius:
                    continue
                wx, wy = start[0] + dx, start[1] + dy
                if not tmap.is_open_sea(wx, wy):
                    continue
                reachable_shore = any(
                    tmap.is_land_passable(lx, ly)
                    and not tmap.is_water(lx, ly)
                    and find_land_path(tmap, start, (lx, ly), margin=12, max_expansions=500) is not None
                    for lx in range(wx - 1, wx + 2)
                    for ly in range(wy - 1, wy + 2)
                    if (lx, ly) != (wx, wy)
                )
                if not reachable_shore:
                    continue
                score = (
                    not bool(tmap.tile_raw(wx, wy) & BIT_IS_SEA),
                    math.hypot(wx - tx, wy - ty),
                    math.hypot(wx - sx, wy - sy),
                    wy,
                    wx,
                )
                if best_score is None or score < best_score:
                    best_score = score
                    best_water = (wx, wy)
        if best_score is not None and not best_score[0] and radius >= 2:
            break
    return True, best_water


@lru_cache(maxsize=2)
def _landmass_labels(width: int, height: int, tile_bytes: bytes) -> array.array:
    """Number every connected piece of walkable land (0 = not walkable).

    Takes about half a second on a full map. Keyed by map content, because the map file is
    loaded again every turn.
    """
    tiles = array.array("H")
    tiles.frombytes(tile_bytes)
    kinds = sorted(set(tiles))
    one_of_each = TerrainMap(width=len(kinds), height=1, tiles=array.array("H", kinds))
    walkable_kinds = {raw for i, raw in enumerate(kinds) if _is_walkable_land(one_of_each, i, 0, frozenset())}
    walkable = bytearray(raw in walkable_kinds for raw in tiles)
    size = width * height
    labels = array.array("I", bytes(array.array("I").itemsize * size))
    count = 0
    for first in range(size):
        if not walkable[first]:
            continue
        count += 1
        walkable[first] = 0  # cleared once labelled
        labels[first] = count
        stack = [first]
        while stack:
            i = stack.pop()
            x = i % width
            # Four neighbours are enough: A* only steps diagonally when both side tiles are walkable.
            for j in (i - 1 if x else -1, i + 1 if x < width - 1 else -1, i - width, i + width):
                if 0 <= j < size and walkable[j]:
                    walkable[j] = 0
                    labels[j] = count
                    stack.append(j)
    return labels


def _on_separate_landmasses(tmap: TerrainMap, start: tuple[int, int], goal: tuple[int, int]) -> bool:
    """True only when no land path can exist between two points, whatever stands in the way."""
    if max(abs(start[0] - goal[0]), abs(start[1] - goal[1])) <= 2:
        return False
    labels = tmap._landmass_labels_cached
    if labels is None:
        labels = tmap._landmass_labels_cached = _landmass_labels(
            tmap.width, tmap.height, array.array("H", tmap.tiles).tobytes()
        )

    def nearby(point: tuple[int, int]) -> set[int]:
        # A* may start or end on a tile that is not walkable itself (port, coast), so look around it.
        x, y = point
        cells = ((x, y), (x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1))
        return {labels[b * tmap.width + a] for a, b in cells if 0 <= a < tmap.width and 0 <= b < tmap.height} - {0}

    return not nearby(start) & nearby(goal)


def find_land_path(
    tmap: TerrainMap,
    start: tuple[int, int],
    goal: tuple[int, int],
    *,
    blocked: set[tuple[int, int]] | frozenset[tuple[int, int]] = frozenset(),
    zoc: set[tuple[int, int]] | frozenset[tuple[int, int]] = frozenset(),
    margin: int = 35,
    max_expansions: int = 20000,
) -> list[tuple[int, int]] | None:
    """Compute a walkable 8-neighbor land A* path avoiding mountains, water, and ZoC."""
    if tmap.width <= 0 or tmap.height <= 0:
        return None
    sx = max(0, min(tmap.width - 1, int(start[0])))
    sy = max(0, min(tmap.height - 1, int(start[1])))
    gx = max(0, min(tmap.width - 1, int(goal[0])))
    gy = max(0, min(tmap.height - 1, int(goal[1])))
    s_pt, g_pt = (sx, sy), (gx, gy)
    if s_pt == g_pt:
        return [s_pt]

    allowed = {s_pt, g_pt}
    if _segment_clear(tmap, s_pt, g_pt, blocked, zoc, allowed):
        return [s_pt, g_pt]
    if _on_separate_landmasses(tmap, s_pt, g_pt):
        return None

    path, hit_limit = _run_land_astar(
        tmap,
        s_pt,
        g_pt,
        blocked=blocked,
        zoc=zoc,
        allowed=allowed,
        margin=margin,
        max_expansions=max_expansions,
    )
    if path is None and hit_limit and margin < 80:
        path, _ = _run_land_astar(
            tmap,
            s_pt,
            g_pt,
            blocked=blocked,
            zoc=zoc,
            allowed=allowed,
            margin=max(margin, 80),
            max_expansions=max(max_expansions, 45000),
        )
    return path


def _run_land_astar(
    tmap: TerrainMap,
    s_pt: tuple[int, int],
    g_pt: tuple[int, int],
    *,
    blocked: set[tuple[int, int]] | frozenset[tuple[int, int]],
    zoc: set[tuple[int, int]] | frozenset[tuple[int, int]],
    allowed: set[tuple[int, int]],
    margin: int,
    max_expansions: int,
) -> tuple[list[tuple[int, int]] | None, bool]:
    sx, sy = s_pt
    gx, gy = g_pt
    min_x = max(0, min(sx, gx) - margin)
    max_x = min(tmap.width - 1, max(sx, gx) + margin)
    min_y = max(0, min(sy, gy) - margin)
    max_y = min(tmap.height - 1, max(sy, gy) + margin)

    neighbors = (
        (1, 0, 1.0),
        (-1, 0, 1.0),
        (0, 1, 1.0),
        (0, -1, 1.0),
        (1, 1, 1.4142),
        (1, -1, 1.4142),
        (-1, 1, 1.4142),
        (-1, -1, 1.4142),
    )

    heap: list[tuple[float, float, tuple[int, int]]] = [(math.hypot(gx - sx, gy - sy), 0.0, s_pt)]
    g_score: dict[tuple[int, int], float] = {s_pt: 0.0}
    came_from: dict[tuple[int, int], tuple[int, int]] = {}
    expansions = 0
    hit_box_edge = False

    while heap and expansions < max_expansions:
        _f, cur_g, cur = heapq.heappop(heap)
        if cur == g_pt:
            path = [cur]
            while cur in came_from:
                cur = came_from[cur]
                path.append(cur)
            path.reverse()
            return path, False
        if cur_g > g_score.get(cur, float("inf")) + 1e-6:
            continue
        expansions += 1
        cx, cy = cur
        for dx, dy, base_cost in neighbors:
            nx, ny = cx + dx, cy + dy
            if nx < min_x or nx > max_x or ny < min_y or ny > max_y:
                if 0 <= nx < tmap.width and 0 <= ny < tmap.height:
                    hit_box_edge = True
                continue
            nxt = (nx, ny)
            if not _is_walkable_land(tmap, nx, ny, blocked, allowed):
                continue
            if dx != 0 and dy != 0:
                if not (
                    _is_walkable_land(tmap, cx + dx, cy, blocked, allowed)
                    and _is_walkable_land(tmap, cx, cy + dy, blocked, allowed)
                ):
                    continue
            step_cost = base_cost + (25.0 if (nxt not in allowed and nxt in zoc) else 0.0)
            tentative_g = cur_g + step_cost
            if tentative_g < g_score.get(nxt, float("inf")):
                came_from[nxt] = cur
                g_score[nxt] = tentative_g
                heapq.heappush(heap, (tentative_g + math.hypot(gx - nx, gy - ny), tentative_g, nxt))
    return None, (hit_box_edge or expansions >= max_expansions)


def smooth_waypoints(
    tmap: TerrainMap,
    path: list[tuple[int, int]],
    *,
    blocked: set[tuple[int, int]] | frozenset[tuple[int, int]] = frozenset(),
    zoc: set[tuple[int, int]] | frozenset[tuple[int, int]] = frozenset(),
) -> list[tuple[int, int]]:
    """Collapse a dense grid path into minimal obstacle-free corner waypoints."""
    if len(path) <= 1:
        return []
    allowed = {path[0], path[-1]}
    waypoints: list[tuple[int, int]] = []
    i = 0
    while i < len(path) - 1:
        furthest = i + 1
        for j in range(len(path) - 1, i, -1):
            if _segment_clear(tmap, path[i], path[j], blocked, zoc, allowed):
                furthest = j
                break
        waypoints.append(path[furthest])
        i = furthest
    return waypoints


ROUTE_DETOUR_RATIO = 2.0
ROUTE_DETOUR_MIN_EXTRA_TILES = 10.0


def is_cached_route_detour(
    path: list[tuple[int, int]], start: tuple[int, int], goal: tuple[int, int],
) -> bool:
    """True when the cached path is far longer than the straight line.

    The cache misses some river crossings the engine uses (e.g. the Guadiana near Badajoz:
    16 tiles straight, 105 by cached path), and sending the first corner of such a path
    marches the army away from its goal. Callers treat this like "no cached path" and let
    the engine route the raw destination.
    """
    straight = math.dist(start, goal)
    length = sum(math.dist(a, b) for a, b in zip(path, path[1:]))
    return length > ROUTE_DETOUR_RATIO * straight and length - straight >= ROUTE_DETOUR_MIN_EXTRA_TILES


def snap_outside_hostile_ring(
    tmap: TerrainMap,
    briefing: dict[str, Any],
    faction_key: str,
    start: tuple[int, int],
    destination: tuple[int, int],
    hostile_cities: list[tuple[str, tuple[int, int]]],
    ring: tuple[float, float],
) -> tuple[tuple[int, int], str] | None:
    """Move a field destination the game would refuse (too close to an at-war city) out to the staging ring.

    Returns `(tile, region_key)` or None when nothing should change: the destination is outside
    every ring, sits on the city tile itself, or the army already stands closer than the ring (it was
    allowed there, e.g. after a battle). An army standing on the ring band gets its own tile back, so
    the caller can refuse the move instead of bouncing it along the ring.
    """
    low, high = ring
    inside = sorted(
        (math.dist(destination, xy), key, xy) for key, xy in hostile_cities
        if 0 < math.dist(destination, xy) < low
    )
    if not inside:
        return None
    _, city_key, center = inside[0]
    start_dist = math.dist(start, center)
    if start_dist < low:
        return None
    if start_dist <= high:
        return start, city_key
    blocked, zoc = collect_astar_obstacles(briefing, faction_key)
    city_tiles = {xy for _, xy in hostile_cities}
    span = math.ceil(high)
    candidates = [
        (center[0] + dx, center[1] + dy)
        for dx in range(-span, span + 1) for dy in range(-span, span + 1)
        if low * low <= dx * dx + dy * dy <= high * high
    ]
    free = [
        p for p in candidates
        if p not in zoc and p not in city_tiles and p != start and _is_walkable_land(tmap, p[0], p[1], blocked)
    ]
    if not free:
        return None
    best = min(
        free,
        key=lambda p: (exposed_move_tile(tmap, briefing, p), math.dist(p, destination), math.dist(p, start), p),
    )
    return best, city_key


def route_move_waypoints(
    tmap: TerrainMap,
    briefing: dict[str, Any],
    faction_key: str,
    start: tuple[int, int],
    goal: tuple[int, int],
) -> list[tuple[int, int]] | None:
    """Return 1-2 obstacle-free A* corner waypoints for a land march, or None if unreachable by land."""
    if tmap.width <= 0 or tmap.height <= 0:
        return None
    blocked, zoc = collect_astar_obstacles(briefing, faction_key)
    snapped_goal = snap_passable_tile(tmap, goal, blocked=blocked, zoc=zoc, prefer_from=start)
    if snapped_goal != goal and snapped_goal == start:
        return None
    if not _is_walkable_land(tmap, *snapped_goal, blocked):
        return None
    path = find_land_path(tmap, start, snapped_goal, blocked=blocked, zoc=zoc)
    if path is None or is_cached_route_detour(path, start, snapped_goal):
        return None
    wps = smooth_waypoints(tmap, path, blocked=blocked, zoc=zoc)
    if not wps:
        return [snapped_goal]
    # A corner 1-3 tiles away wastes the first engine order; the engine paths around it to the next one.
    if len(wps) >= 2 and math.hypot(wps[0][0] - start[0], wps[0][1] - start[1]) < 4.0:
        wps = wps[1:]
    if len(wps) >= 2 and math.hypot(wps[0][0] - start[0], wps[0][1] - start[1]) < 16.0:
        if math.hypot(wps[1][0] - start[0], wps[1][1] - start[1]) <= 36.0:
            return wps[:2]
    return wps[:1]

def nearby_land_move(
    tmap: TerrainMap,
    briefing: dict[str, Any],
    faction_key: str,
    start: tuple[int, int],
    destination: tuple[int, int],
    *,
    avoid: set[tuple[int, int]],
) -> tuple[int, int] | None:
    """Pick an alternate land tile near a failed destination using the cached map."""
    if not (0 <= destination[0] < tmap.width and 0 <= destination[1] < tmap.height):
        return None
    blocked, zoc = collect_astar_obstacles(briefing, faction_key)
    # A nearby fallback is a field move. Settlement entry is a separate intent.
    city_tiles = {
        (int(region["x"]), int(region["y"]))
        for region in (briefing.get("our_faction") or {}).get("regions") or []
        if isinstance(region.get("x"), (int, float)) and isinstance(region.get("y"), (int, float))
    }
    excluded = blocked | zoc | city_tiles | avoid | {start, destination}
    x, y = destination
    candidates = sorted(
        (
            (x + dx, y + dy)
            for dx in range(-6, 7)
            for dy in range(-6, 7)
            if dx * dx + dy * dy <= 36
            and _is_walkable_land(tmap, x + dx, y + dy, excluded)
        ),
        key=lambda pos: (math.dist(pos, destination), math.dist(pos, start), pos),
    )
    for candidate in candidates[:8]:
        if find_land_path(tmap, start, candidate, blocked=blocked, zoc=zoc, max_expansions=2500):
            return candidate

    # If the destination sits deep inside a barrier, make local progress on the army's side.
    sx, sy = start
    original_distance = math.dist(start, destination)
    approaches = (
        (sx + dx, sy + dy)
        for dx in range(-8, 9)
        for dy in range(-8, 9)
        if dx * dx + dy * dy <= 64
        and _is_walkable_land(tmap, sx + dx, sy + dy, excluded)
        and math.dist((sx + dx, sy + dy), destination) + 1 <= original_distance
    )
    for approach in sorted(approaches, key=lambda pos: (math.dist(pos, destination), math.dist(pos, start), pos)):
        if _segment_clear(tmap, start, approach, blocked, zoc, {start}):
            return approach
    return None
