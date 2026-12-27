"""Command generator, live-test preset selector, and result waiter for state_writer."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

_HERE_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_HERE_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_HERE_REPO_ROOT))
import app_paths  # noqa: E402

REPO_ROOT = app_paths.data_root()
STATE_WRITER_ROOT = app_paths.state_writer_dir()
DEFAULT_STATE_PATH = app_paths.state_reader_dir() / "state.json"
DEFAULT_COMMAND_PATH = STATE_WRITER_ROOT / "command.json"
DEFAULT_RESULT_PATH = STATE_WRITER_ROOT / "result.json"

VALID_TURN_PHASES = (
    "immediate",
    "FactionTurnStart",
    "FactionBeginTurnPhaseNormal",
    "CharacterTurnStart",
    "CharacterTurnEnd",
    "FactionAboutToEndTurn",
    "FactionTurnEnd",
)

SUPPORTED_ACTIONS = (
    "move_to",
    "attack",
    "leave_garrison",
    "join_garrison",
    "enable_movement_for_character",
    "disable_movement_for_character",
    "enable_movement_for_faction",
    "disable_movement_for_faction",
    "construct_building",
    "repair_building",
    "instantly_dismantle_building",
    "recruit_unit",
    "force_change_cai_faction_personality",
    "force_character_force_into_stance",
    "replenish_action_points",
    "zero_action_points",
    "force_declare_war",
    "force_make_peace",
    "faction_offers_peace_to_other_faction",
    "force_make_trade_agreement",
    "force_make_vassal",
    "force_break_non_aggression_pact",
    "force_break_alliance",
    "force_break_defensive_alliance",
    "force_break_military_alliance",
    "force_diplomacy",
    "probe_negotiation",
    "query_treaty",
    "propose_deal",
    "enable_diplomacy_hook",
    "disable_diplomacy_hook",
    "pop_incoming_offers",
    "unlock_technology",
    "set_saved_value",
    "get_saved_value",
    "probe_slot",
    "probe_character_recruit",
    "probe_siege",
    "build_siege_equipment",
    "maintain_siege",
    "initiate_siege_assault",
    "probe_force_management",
    "probe_terrain_map",
    "disband_unit",
    "disband_army",
    "merge_units",
    "transfer_units",
    "raise_army",
    "appoint_general",
    "inspect",
    "probe_character_api",
    "dump_state",
    "save_experiment_checkpoint",
    "end_turn",
    "disable_end_turn",
    "force_end_turn",
    "respond_diplomacy",
    "respond_dilemma",
    "respond_battle",
    "clear_pending",
    "reveal_shroud",
    "set_camera",
    "select_strategic_filter",
    "version",
)


def make_command_id(prefix: str = "cmd") -> str:
    return f"{prefix}-{int(time.time())}-{uuid.uuid4().hex[:8]}"


def build_command(
    actions: list[dict[str, Any]],
    *,
    command_id: str | None = None,
    turn_phase: str = "FactionTurnStart",
    faction_key: str | None = None,
    target_faction_key: str | None = None,
    character_cqi: int | None = None,
    region_key: str | None = None,
    slot_index: int | None = None,
    slot_name: str | None = None,
    min_turn: int | None = None,
    lite_snap: bool = False,
    skip_before: bool = False,
    prepare_briefing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if turn_phase not in VALID_TURN_PHASES:
        raise ValueError(
            f"Unsupported turn_phase {turn_phase!r}; expected one of {VALID_TURN_PHASES}"
        )
    if not actions:
        raise ValueError("actions must contain at least one action object")
    for idx, act in enumerate(actions):
        atype = act.get("type")
        if atype == "save_experiment_checkpoint" and (turn_phase != "immediate" or len(actions) != 1):
            raise ValueError("experiment checkpoint must be a standalone immediate action")
        if atype not in SUPPORTED_ACTIONS:
            raise ValueError(
                f"Action #{idx} has unsupported type {atype!r}; expected one of {SUPPORTED_ACTIONS}"
            )

    first = actions[0]
    cmd: dict[str, Any] = {
        "command_id": command_id or make_command_id(first["type"]),
        "turn_phase": turn_phase,
        "actions": actions,
    }
    inferred_faction = faction_key if faction_key is not None else first.get("faction_key")
    inferred_target = (
        target_faction_key
        if target_faction_key is not None
        else first.get("target_faction_key")
    )
    inferred_cqi = (
        character_cqi if character_cqi is not None else first.get("character_cqi")
    )
    inferred_region = region_key if region_key is not None else first.get("region_key")
    inferred_slot_idx = (
        slot_index if slot_index is not None else first.get("slot_index")
    )
    inferred_slot_name = (
        slot_name if slot_name is not None else first.get("slot_name")
    )

    if inferred_faction:
        cmd["faction_key"] = inferred_faction
    if inferred_target:
        cmd["target_faction_key"] = inferred_target
    if inferred_cqi is not None:
        cmd["character_cqi"] = inferred_cqi
    if inferred_region:
        cmd["region_key"] = inferred_region
    if inferred_slot_idx is not None:
        cmd["slot_index"] = inferred_slot_idx
    if inferred_slot_name:
        cmd["slot_name"] = inferred_slot_name
    if min_turn is not None:
        cmd["min_turn"] = min_turn
    if lite_snap:
        cmd["lite_snap"] = True
    if skip_before:
        cmd["skip_before"] = True
    if prepare_briefing:
        cmd["prepare_briefing"] = prepare_briefing
    return cmd


def load_state(state_path: Path = DEFAULT_STATE_PATH) -> dict[str, Any]:
    if not state_path.is_file():
        raise FileNotFoundError(f"State dump not found: {state_path}")
    return json.loads(state_path.read_text(encoding="utf-8"))


def _iter_ai_factions(
    state: dict[str, Any], faction_key: str | None = None
) -> list[dict[str, Any]]:
    factions = [f for f in state.get("factions", []) if not f.get("is_human")]
    if faction_key:
        factions = [f for f in factions if f.get("key") == faction_key]
        if not factions:
            raise ValueError(f"AI faction not found in state: {faction_key!r}")
    return factions


def _find_field_generals(
    faction: dict[str, Any], max_units: int = 20
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    force_by_cqi = {fo["force_cqi"]: fo for fo in faction.get("forces", [])}
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for ch in faction.get("characters", []):
        if not ch.get("is_general") or ch.get("is_colonel"):
            continue
        fcqi = ch.get("force_cqi")
        if not fcqi or fcqi not in force_by_cqi:
            continue
        fo = force_by_cqi[fcqi]
        if not fo.get("is_army") or fo.get("is_navy") or fo.get("is_garrison"):
            continue
        if len(fo.get("units", [])) > max_units:
            continue
        pairs.append((ch, fo))
    return pairs


def preset_move(
    state: dict[str, Any],
    *,
    faction_key: str | None = None,
    turn_phase: str = "FactionTurnStart",
    queued: bool = False,
    dx: int = 1,
    dy: int = 0,
) -> dict[str, Any]:
    """Select an AI field general and issue an adjacent logical-tile move."""
    for fac in _iter_ai_factions(state, faction_key):
        pairs = _find_field_generals(fac)
        # Prefer undeployed/field armies not currently besieging if possible
        pairs.sort(key=lambda pair: (pair[0].get("is_besieging", False), -len(pair[1].get("units", []))))
        if pairs:
            ch, _fo = pairs[0]
            return build_command(
                [
                    {
                        "type": "move_to",
                        "faction_key": fac["key"],
                        "character_cqi": ch["cqi"],
                        "x": int(ch["x"]) + dx,
                        "y": int(ch["y"]) + dy,
                        "queued": queued,
                        "enable_movement": True,
                    }
                ],
                turn_phase=turn_phase,
            )
    raise ValueError("No eligible AI field general found for move preset")


def preset_attack(
    state: dict[str, Any],
    *,
    faction_key: str | None = None,
    turn_phase: str = "FactionTurnStart",
    queued: bool = False,
) -> dict[str, Any]:
    """Select an AI field general at war with an enemy and target closest enemy force."""
    fmap = {f["key"]: f for f in state.get("factions", [])}
    best: tuple[int, dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]] | None = None

    for fac in _iter_ai_factions(state, faction_key):
        enemies = [fmap[ek] for ek in fac.get("at_war_with", []) if ek in fmap]
        if not enemies:
            continue
        attackers = _find_field_generals(fac)
        if not attackers:
            continue
        enemy_chars = [
            (ef, ec)
            for ef in enemies
            for ec, _efo in _find_field_generals(ef)
        ]
        for ch, _fo in attackers:
            for ef, ech in enemy_chars:
                dist2 = (int(ch["x"]) - int(ech["x"])) ** 2 + (int(ch["y"]) - int(ech["y"])) ** 2
                if best is None or dist2 < best[0]:
                    best = (dist2, fac, ch, ef, ech)

    if best is None:
        raise ValueError("No AI faction with active war and eligible field forces found for attack preset")

    _dist2, fac, ch, ef, ech = best
    return build_command(
        [
            {
                "type": "attack",
                "faction_key": fac["key"],
                "character_cqi": ch["cqi"],
                "target_character_cqi": ech["cqi"],
                "target_faction_key": ef["key"],
                "queued": queued,
                "enable_movement": True,
            }
        ],
        turn_phase=turn_phase,
    )


_FOREIGN_SUBCULTURE_TOKENS = ("_irish_", "_norse_", "_slavic_", "_nomad_", "_steppe_")


def _region_prefixes(reg: dict[str, Any]) -> set[str]:
    """Collect culture key prefixes (e.g. 'mk_bld_ibekingdoms') already present in a region."""
    prefixes: set[str] = set()
    for slot in reg.get("slots", []):
        bkey = slot.get("building", {}).get("key", "") if slot.get("has_building") else ""
        parts = bkey.split("_")
        if len(parts) >= 3:
            prefixes.add("_".join(parts[:3]) + "_")
    return prefixes


def _pick_upgrade_for_region(
    reg: dict[str, Any],
    treasury: int,
    db_buildings: dict[str, dict[str, Any]],
    by_chain: dict[str, list[tuple[str, dict[str, Any]]]],
) -> tuple[tuple[int, int, int, int, str], int, dict[str, Any], str] | None:
    """Return best affordable upgrade in an already-unlocked occupied slot of a region."""
    slots = reg.get("slots", [])
    primary_key = slots[0].get("building", {}).get("key") if slots and slots[0].get("has_building") else None
    primary_lvl = max(1, int(db_buildings.get(primary_key or "", {}).get("level", 1)))
    prefixes = _region_prefixes(reg)

    best: tuple[tuple[int, int, int, int, str], int, dict[str, Any], str] | None = None
    for idx, slot in enumerate(slots):
        if not slot.get("has_building"):
            continue
        cur = slot.get("building", {})
        cur_info = db_buildings.get(cur.get("key") or "")
        cur_chain = cur.get("chain")
        if not cur_info or not cur_chain:
            continue
        cur_lvl = int(cur_info.get("level", 0))
        is_primary = 1 if slot.get("type") == "primary" else 0
        for next_key, next_info in by_chain.get(cur_chain, []):
            next_lvl = int(next_info.get("level", 0))
            cost = int(next_info.get("create_cost", 0))
            if next_lvl != cur_lvl + 1 or cost <= 0 or cost > treasury:
                continue
            if not is_primary and next_lvl > primary_lvl:
                continue
            foreign_pen = 1 if any(tok in next_key for tok in _FOREIGN_SUBCULTURE_TOKENS) else 0
            prefix_pen = 0 if any(next_key.startswith(p) for p in prefixes) else 1
            score = (is_primary, foreign_pen, prefix_pen, cost, next_key)
            if best is None or score < best[0]:
                best = (score, idx, slot, next_key)
    return best


def _pick_empty_slot_for_region(
    reg: dict[str, Any],
    treasury: int,
    db_buildings: dict[str, dict[str, Any]],
    by_chain: dict[str, list[tuple[str, dict[str, Any]]]],
    faction_secondary_chains: list[str],
    non_secondary_chains: set[str] | None = None,
) -> tuple[tuple[int, int, int, str], int, dict[str, Any], str] | None:
    """Return best non-duplicate, non-resource base building for an empty secondary slot."""
    slots = reg.get("slots", [])
    primary_key = slots[0].get("building", {}).get("key") if slots and slots[0].get("has_building") else None
    primary_lvl = int(db_buildings.get(primary_key or "", {}).get("level", 1))
    reg_chains = {
        slot.get("building", {}).get("chain")
        for slot in slots
        if slot.get("has_building") and slot.get("building", {}).get("chain")
    }
    blocked_chains = set(non_secondary_chains or ())
    empty_slots = [(idx, s) for idx, s in enumerate(slots) if s.get("type") == "secondary" and not s.get("has_building")]
    if not empty_slots:
        return None

    prefixes = _region_prefixes(reg)
    culture_prefixes = {p for p in prefixes if not p.startswith(("att_bld_all_", "att_bld_religion_"))}
    ordered_chains: list[tuple[int, str]] = [(0, c) for c in faction_secondary_chains]
    seen_chains = set(faction_secondary_chains)
    for chain in sorted(by_chain):
        if chain not in seen_chains:
            ordered_chains.append((1, chain))

    candidates: list[tuple[tuple[int, int, int, int, str], str]] = []
    for chain_tier, chain in ordered_chains:
        if chain in reg_chains or chain in blocked_chains or chain.startswith("att_bch_resources_"):
            continue
        entries = by_chain.get(chain, [])
        if not entries:
            continue
        min_lvl = entries[0][1].get("level", 0)
        for bkey, binfo in entries:
            cost = int(binfo.get("create_cost", 0))
            if binfo.get("level", 0) != min_lvl or cost <= 0 or cost > treasury:
                continue
            if chain_tier > 0 and not any(bkey.startswith(p) for p in culture_prefixes):
                continue
            foreign_pen = 1 if any(tok in bkey for tok in _FOREIGN_SUBCULTURE_TOKENS) else 0
            prefix_pen = 0 if any(bkey.startswith(p) for p in prefixes) else 1
            candidates.append(((chain_tier, foreign_pen, prefix_pen, cost, bkey), bkey))
    if not candidates:
        return None
    candidates.sort()
    _, bkey = candidates[0]
    idx, slot = empty_slots[0]
    high_slot_pen = 1 if (primary_lvl <= 1 and idx >= 4) else 0
    cost = int(db_buildings[bkey].get("create_cost", 0))
    return ((high_slot_pen, idx, cost, bkey), idx, slot, bkey)


def preset_build(
    state: dict[str, Any],
    *,
    faction_key: str | None = None,
    turn_phase: str = "FactionTurnStart",
) -> dict[str, Any]:
    """Select an eligible AI building upgrade (unlocked slot) or non-duplicate empty secondary slot."""
    db_buildings: dict[str, dict[str, Any]] = state.get("db_buildings", {})
    by_chain: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for bkey, binfo in db_buildings.items():
        by_chain.setdefault(binfo.get("chain", ""), []).append((bkey, binfo))
    for chain_items in by_chain.values():
        chain_items.sort(key=lambda kv: (kv[1].get("level", 0), kv[1].get("create_cost", 0), kv[0]))

    regions = state.get("regions", [])
    regions_by_key = {r["key"]: r for r in regions}
    non_secondary_chains = {
        slot.get("building", {}).get("chain")
        for r in regions
        for slot in r.get("slots", [])
        if slot.get("type") != "secondary" and slot.get("has_building") and slot.get("building", {}).get("chain")
    }

    for fac in _iter_ai_factions(state, faction_key):
        treasury = int(fac.get("treasury", 0))
        fac_regions = [regions_by_key[rk] for rk in fac.get("regions", []) if rk in regions_by_key]

        # Collect secondary chains already seen in this faction's regions so base buildings match culture.
        faction_secondary_chains: list[str] = []
        for reg in fac_regions:
            for slot in reg.get("slots", []):
                if slot.get("type") == "secondary" and slot.get("has_building"):
                    chain = slot.get("building", {}).get("chain")
                    if chain and chain not in faction_secondary_chains:
                        faction_secondary_chains.append(chain)

        # Pass 1 prefers affordable upgrades in already-unlocked slots; Pass 2 falls back to non-duplicate empty slots.
        pickers = (
            lambda r: _pick_upgrade_for_region(r, treasury, db_buildings, by_chain),
            lambda r: _pick_empty_slot_for_region(
                r, treasury, db_buildings, by_chain, faction_secondary_chains, non_secondary_chains
            ),
        )
        for pick_fn in pickers:
            best_pick: tuple[Any, dict[str, Any], int, dict[str, Any], str] | None = None
            for reg in fac_regions:
                picked = pick_fn(reg)
                if picked and (best_pick is None or picked[0] < best_pick[0]):
                    best_pick = (picked[0], reg, picked[1], picked[2], picked[3])
            if best_pick is not None:
                _, reg, idx, slot, bkey = best_pick
                return build_command(
                    [
                        {
                            "type": "construct_building",
                            "faction_key": fac["key"],
                            "region_key": reg["key"],
                            "slot_index": idx,
                            "slot_name": slot["name"],
                            "building_key": bkey,
                        }
                    ],
                    turn_phase=turn_phase,
                )

    raise ValueError("No eligible affordable building slot/upgrade found for build preset")


def preset_recruit(
    state: dict[str, Any],
    *,
    faction_key: str | None = None,
    turn_phase: str = "FactionTurnStart",
) -> dict[str, Any]:
    """Select an AI non-full field army and an affordable unit key present in that faction."""
    db_units: dict[str, dict[str, Any]] = state.get("db_units", {})

    candidates: list[tuple[tuple[int, int, int], dict[str, Any], dict[str, Any], str]] = []
    for fac in _iter_ai_factions(state, faction_key):
        treasury = int(fac.get("treasury", 0))
        owned_regions = set(fac.get("regions", []))
        # Prefer unit keys already fielded by this faction (excluding commander/mercenary units)
        unit_pool: list[tuple[int, str]] = []
        seen_units: set[str] = set()
        for fo in fac.get("forces", []):
            for u in fo.get("units", []):
                ukey = u.get("key", "")
                if not ukey or ukey in seen_units:
                    continue
                if u.get("class") == "com" or "_merc_" in ukey:
                    continue
                uinfo = db_units.get(ukey)
                if not uinfo:
                    continue
                cost = int(uinfo.get("recruitment_cost", 0))
                if cost <= treasury:
                    seen_units.add(ukey)
                    unit_pool.append((cost, ukey))
        unit_pool.sort()
        if not unit_pool:
            continue

        armies = _find_field_generals(fac, max_units=19)
        for ch, fo in armies:
            if ch.get("is_besieging") or ch.get("is_blockading"):
                continue
            cost, ukey = unit_pool[0]
            in_own_region = 0 if ch.get("region") in owned_regions else 1
            score = (in_own_region, len(fo.get("units", [])), cost)
            candidates.append((score, fac, ch, ukey))

    if not candidates:
        raise ValueError("No eligible AI non-full army and affordable unit found for recruit preset")

    candidates.sort(key=lambda item: item[0])
    _, fac, ch, ukey = candidates[0]
    return build_command(
        [
            {
                "type": "recruit_unit",
                "faction_key": fac["key"],
                "character_cqi": ch["cqi"],
                "unit_key": ukey,
                "force_muster_stance": True,
            }
        ],
        turn_phase=turn_phase,
    )


def preset_probe_slot(
    state: dict[str, Any],
    *,
    faction_key: str | None = None,
    turn_phase: str = "immediate",
) -> dict[str, Any]:
    cmd = preset_build(state, faction_key=faction_key, turn_phase=turn_phase)
    act = cmd["actions"][0]
    act["type"] = "probe_slot"
    cmd["command_id"] = make_command_id("probe_slot")
    return cmd


def preset_probe_recruit(
    state: dict[str, Any],
    *,
    faction_key: str | None = None,
    turn_phase: str = "immediate",
) -> dict[str, Any]:
    cmd = preset_recruit(state, faction_key=faction_key, turn_phase=turn_phase)
    act = cmd["actions"][0]
    act["type"] = "probe_character_recruit"
    cmd["command_id"] = make_command_id("probe_recruit")
    return cmd


def _sanitize_id_filename(command_id: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9._-]", "_", command_id)
    if clean in ("", ".", ".."):
        return "cmd"
    return clean


DEFAULT_RESULTS_DIR = STATE_WRITER_ROOT / "results"
STALE_RESULT_AGE_S = 600.0


def prune_stale_results(
    results_dir: Path = DEFAULT_RESULTS_DIR, *, max_age_s: float = STALE_RESULT_AGE_S
) -> int:
    """Delete per-command result files older than `max_age_s`; return how many were removed.

    Also removes a stale `command.json` older than `max_age_s` (and protects the result
    matching a fresh `command.json`) so a subsequent campaign load/Attach can never replay
    an orphaned command bundle after its result receipt was pruned.
    """
    cutoff = time.time() - max_age_s
    protected_stem: str | None = None
    cmd_path = results_dir.parent / "command.json"
    if cmd_path.is_file():
        try:
            st = cmd_path.stat()
            if st.st_mtime < cutoff:
                cmd_path.unlink(missing_ok=True)
            else:
                raw_cmd = json.loads(cmd_path.read_text(encoding="utf-8"))
                cid = raw_cmd.get("command_id") if isinstance(raw_cmd, dict) else None
                if isinstance(cid, str) and cid:
                    protected_stem = _sanitize_id_filename(cid)
        except (OSError, ValueError):
            pass
    if not results_dir.is_dir():
        return 0
    removed = 0
    for path in results_dir.glob("*.json"):
        if protected_stem and path.stem == protected_stem:
            continue
        try:
            if path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
        except OSError:
            continue
    return removed


_CMD_WRITE_LOCK = threading.RLock()
_SERIAL_WRITE_ENABLED = False
_REQUIRE_COMMAND_ACK = False
_SERIAL_ACK_TIMEOUT_S = 12.0
_LAST_SERIAL_CMD: list[tuple[str, Path, float]] = []


def enable_serialized_writes(
    enabled: bool = True, *, ack_timeout_s: float = 12.0, require_ack: bool | None = None,
) -> None:
    """Toggle waiting for the previous command's acknowledgement before overwriting command.json."""
    global _SERIAL_WRITE_ENABLED, _SERIAL_ACK_TIMEOUT_S, _REQUIRE_COMMAND_ACK
    with _CMD_WRITE_LOCK:
        _SERIAL_WRITE_ENABLED = bool(enabled)
        _SERIAL_ACK_TIMEOUT_S = max(0.5, float(ack_timeout_s))
        if require_ack is not None:
            _REQUIRE_COMMAND_ACK = require_ack
        if not enabled:
            _LAST_SERIAL_CMD.clear()
            _REQUIRE_COMMAND_ACK = False


def build_command_bundle(
    commands: list[dict[str, Any]],
    *,
    command_id: str | None = None,
    lite_snap: bool = True,
) -> dict[str, Any]:
    """Bundle multiple immediate/queued commands into one atomic command.json dispatch."""
    return {
        "command_id": command_id or make_command_id("bundle"),
        "lite_snap": bool(lite_snap),
        "commands": commands,
    }


def serialized_writes_config() -> tuple[bool, float]:
    """Return `(enabled, ack_timeout_s)` for serialized command.json writes."""
    with _CMD_WRITE_LOCK:
        return _SERIAL_WRITE_ENABLED, _SERIAL_ACK_TIMEOUT_S


def _is_command_consumed_on_disk(command_path: Path, cmd_id: str) -> bool:
    if not cmd_id:
        return True
    per_cmd = command_path.parent / "results" / f"{_sanitize_id_filename(cmd_id)}.json"
    if per_cmd.is_file():
        return True
    res_file = command_path.parent / "result.json"
    try:
        if res_file.is_file() and json.loads(res_file.read_text(encoding="utf-8")).get("command_id") == cmd_id:
            return True
    except (OSError, json.JSONDecodeError):
        pass
    return False


def is_command_pending_on_disk(
    command_path: Path = DEFAULT_COMMAND_PATH, *, max_age_s: float | None = 12.0,
) -> str | None:
    """Return command_id if a fresh command.json is still awaiting state_writer consumption."""
    try:
        st = command_path.stat()
    except OSError:
        return None
    if max_age_s is not None and (time.time() - st.st_mtime) >= max_age_s:
        return None
    try:
        parsed = json.loads(command_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    disk_cid = str(parsed.get("command_id") or "")
    if not disk_cid or _is_command_consumed_on_disk(command_path, disk_cid):
        return None
    return disk_cid


def wait_for_command_slot(
    command_path: Path = DEFAULT_COMMAND_PATH,
    timeout_s: float = 10.0,
    *,
    next_command_id: str = "",
) -> None:
    """Wait until any active unconsumed command in `command_path` is picked up by state_writer."""
    disk_cid = is_command_pending_on_disk(command_path)
    if not disk_cid or (next_command_id and disk_cid == next_command_id):
        return
    deadline = time.monotonic() + max(0.1, float(timeout_s))
    while time.monotonic() < deadline:
        if _is_command_consumed_on_disk(command_path, disk_cid):
            return
        cur_disk = is_command_pending_on_disk(command_path)
        if not cur_disk or (next_command_id and cur_disk == next_command_id):
            return
        disk_cid = cur_disk
        time.sleep(0.015)


def _wait_prev_command_consumed(
    command_path: Path,
    timeout_s: float,
    *,
    next_command_id: str = "",
) -> None:
    deadline = time.monotonic() + timeout_s
    if _LAST_SERIAL_CMD:
        prev_id, prev_path, prev_ts = _LAST_SERIAL_CMD[-1]
        if prev_id and prev_path == command_path and (time.monotonic() - prev_ts) < 15.0 and prev_id != next_command_id:
            while time.monotonic() < deadline:
                if _is_command_consumed_on_disk(command_path, prev_id):
                    break
                time.sleep(0.015)
    rem = deadline - time.monotonic()
    if rem > 0.0:
        wait_for_command_slot(command_path, rem, next_command_id=next_command_id)


def drop_prepared_from_last_result(result_path: Path, *, max_bytes: int = 8192) -> bool:
    """Take the prepared briefing out of result.json before the next command.

    Attila's Lua decodes result.json before every command. With a 60-80 KB briefing in it (`watch_prep`,
    `watch_click_prep`) that froze the game for 1.4-2.8 s. The full receipt stays in results/<command_id>.json.
    Everything else and the file time stay, because end_turn.py reads both.
    """
    try:
        before = result_path.stat()
        if before.st_size <= max_bytes:
            return False
        data = json.loads(result_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.pop("prepared", None) is None:
            return False
        if not (result_path.parent / "results" / f"{_sanitize_id_filename(str(data.get('command_id') or ''))}.json").is_file():
            return False
    except (OSError, ValueError):
        return False
    tmp_path = result_path.with_name(f"{result_path.name}.{os.getpid()}.{threading.get_ident()}.compact.tmp")
    try:
        tmp_path.write_text(json.dumps(data) + "\n", encoding="utf-8")
        os.utime(tmp_path, ns=(before.st_atime_ns, before.st_mtime_ns))
        if result_path.stat().st_mtime_ns != before.st_mtime_ns:
            return False  # the game wrote a newer result meanwhile
        os.replace(tmp_path, result_path)
        return True
    except OSError:
        return False  # only a slower pickup
    finally:
        tmp_path.unlink(missing_ok=True)


def write_command(cmd: dict[str, Any], command_path: Path = DEFAULT_COMMAND_PATH, *, before_publish=None) -> Path:
    with _CMD_WRITE_LOCK:
        if _SERIAL_WRITE_ENABLED and _REQUIRE_COMMAND_ACK:
            deadline = time.monotonic() + _SERIAL_ACK_TIMEOUT_S
            while (pending := is_command_pending_on_disk(command_path, max_age_s=None)) and pending != cmd.get("command_id"):
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Command {pending!r} is still awaiting acknowledgement.")
                time.sleep(0.015)
        elif _SERIAL_WRITE_ENABLED:
            _wait_prev_command_consumed(
                command_path,
                _SERIAL_ACK_TIMEOUT_S,
                next_command_id=str(cmd.get("command_id") or ""),
            )
        command_path.parent.mkdir(parents=True, exist_ok=True)
        (command_path.parent / "results").mkdir(parents=True, exist_ok=True)
        drop_prepared_from_last_result(command_path.parent / "result.json")
        tmp_path = command_path.with_name(f"{command_path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp_path.write_text(json.dumps(cmd, indent=2) + "\n", encoding="utf-8")
        try:
            for attempt in range(10):
                if before_publish is not None:
                    before_publish()
                try:
                    os.replace(tmp_path, command_path)
                    break
                except PermissionError:
                    if attempt == 9:
                        raise
                    time.sleep(0.05)
        finally:
            tmp_path.unlink(missing_ok=True)
        if _SERIAL_WRITE_ENABLED:
            _LAST_SERIAL_CMD[:] = [(str(cmd.get("command_id") or ""), command_path, time.monotonic())]
        return command_path


class NativeBridgeError(RuntimeError):
    """The bridge replied and reported that its native compatibility check failed."""


def require_version_result(result: dict[str, Any], probe: str) -> None:
    """Report a writer version failure without dumping the campaign snapshot."""
    if result.get("status") == "executed":
        return
    version = next((action for action in result.get("actions") or [] if action.get("type") == "version"), {})
    detail = str(version.get("message") or result.get("error") or result.get("status") or "unknown result")
    if detail.startswith(("native check failed", "native unavailable")):
        advice = ""
        if "prologue mismatch at CAI_RespondToNeg" in detail:
            advice = " Exit Attila to desktop and relaunch before attaching again."
        raise NativeBridgeError(f"{probe} failed: {detail}.{advice}")
    raise RuntimeError(f"{probe} failed: {detail}")


def compact_last_result(
    command_id: str, result_path: Path = DEFAULT_RESULT_PATH, *, max_bytes: int = 16384,
) -> bool:
    """Shrink a large result.json left by an already-consumed command to a small stub.

    state_writer decodes result.json before running every new command. Live on 2 Dec 2026, decoding
    the ~128 KB probe_negotiation result took 4.1-5.0 s in Attila's Lua and froze the next pickup.
    The full receipt stays in results/<command_id>.json, which wait_for_result reads first.
    """
    try:
        if result_path.stat().st_size <= max_bytes:
            return False
        data = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict) or data.get("command_id") != command_id:
        return False
    stub = json.dumps({"command_id": command_id, "status": data.get("status"), "compacted": True}) + "\n"
    tmp_path = result_path.with_name(f"{result_path.name}.{os.getpid()}.{threading.get_ident()}.compact.tmp")
    tmp_path.write_text(stub, encoding="utf-8")
    try:
        for attempt in range(10):
            try:
                os.replace(tmp_path, result_path)
                return True
            except PermissionError:
                if attempt == 9:
                    return False
                time.sleep(0.05)
    finally:
        tmp_path.unlink(missing_ok=True)
    return False


def wait_for_result(
    command_id: str,
    result_path: Path = DEFAULT_RESULT_PATH,
    timeout_s: float = 30.0,
    poll_interval_s: float = 0.03,
    accept_queued: bool = False,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    last_queued: dict[str, Any] | None = None
    per_cmd_path = result_path.parent / "results" / f"{_sanitize_id_filename(command_id)}.json"
    candidates = (per_cmd_path, result_path)
    while time.monotonic() <= deadline:
        for cand in candidates:
            try:
                raw = cand.read_text(encoding="utf-8")
                res = json.loads(raw)
            except (FileNotFoundError, json.JSONDecodeError, UnicodeDecodeError, OSError):
                continue

            if res.get("command_id") == command_id:
                if res.get("status") == "queued" and not accept_queued:
                    last_queued = res
                else:
                    return res
        time.sleep(poll_interval_s)

    raise TimeoutError(
        f"Timed out after {timeout_s:.1f}s waiting for result of {command_id!r}"
        + (f" (last status: queued)" if last_queued else "")
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE_PATH, help="Path to state_reader/state.json")
    parser.add_argument("--output", type=Path, default=DEFAULT_COMMAND_PATH, help="Path to command.json")
    parser.add_argument("--result", type=Path, default=DEFAULT_RESULT_PATH, help="Path to result.json")
    parser.add_argument(
        "--test",
        choices=("move", "attack", "build", "recruit", "probe-slot", "probe-recruit", "end-turn", "version"),
        help="Auto-pick valid live test target from state.json",
    )
    parser.add_argument("--action-json", type=str, help="Explicit JSON action object or list")
    parser.add_argument("--command-file", type=Path, help="Existing JSON command file to validate and submit")
    parser.add_argument("--faction", type=str, help="Filter/specify faction key")
    parser.add_argument("--turn-phase", choices=VALID_TURN_PHASES, help="Override turn_phase")
    parser.add_argument("--queued", action="store_true", help="Pass queued=true to move_to / attack")
    parser.add_argument("--min-turn", type=int, help="Minimum turn number before executing pending command")
    parser.add_argument("--dry-run", action="store_true", help="Print command JSON without writing command.json")
    parser.add_argument("--wait", action="store_true", help="Wait for matching command_id in result.json")
    parser.add_argument("--accept-queued", action="store_true", help="Return immediately if mod marks status='queued'")
    parser.add_argument("--timeout", type=float, default=30.0, help="Seconds to wait when --wait is set")
    args = parser.parse_args()

    cmd: dict[str, Any]
    if args.command_file:
        raw = json.loads(args.command_file.read_text(encoding="utf-8"))
        cmd = build_command(
            raw["actions"] if "actions" in raw else [raw["action"]],
            command_id=raw.get("command_id"),
            turn_phase=args.turn_phase or raw.get("turn_phase", "immediate"),
            faction_key=args.faction or raw.get("faction_key"),
            target_faction_key=raw.get("target_faction_key"),
            character_cqi=raw.get("character_cqi"),
            region_key=raw.get("region_key"),
            slot_index=raw.get("slot_index"),
            slot_name=raw.get("slot_name"),
            min_turn=args.min_turn if args.min_turn is not None else raw.get("min_turn"),
        )
    elif args.action_json:
        parsed = json.loads(args.action_json)
        actions = parsed if isinstance(parsed, list) else [parsed]
        cmd = build_command(
            actions,
            turn_phase=args.turn_phase or "immediate",
            faction_key=args.faction,
            min_turn=args.min_turn,
        )
    elif args.test == "version":
        cmd = build_command(
            [{"type": "version"}],
            turn_phase=args.turn_phase or "immediate",
        )
    elif args.test == "end-turn":
        cmd = build_command(
            [{"type": "end_turn"}],
            turn_phase=args.turn_phase or "immediate",
        )
    elif args.test:
        state = load_state(args.state)
        phase = args.turn_phase
        if args.test == "move":
            cmd = preset_move(state, faction_key=args.faction, turn_phase=phase or "FactionTurnStart", queued=args.queued)
        elif args.test == "attack":
            cmd = preset_attack(state, faction_key=args.faction, turn_phase=phase or "FactionTurnStart", queued=args.queued)
        elif args.test == "build":
            cmd = preset_build(state, faction_key=args.faction, turn_phase=phase or "FactionTurnStart")
        elif args.test == "recruit":
            cmd = preset_recruit(state, faction_key=args.faction, turn_phase=phase or "FactionTurnStart")
        elif args.test == "probe-slot":
            cmd = preset_probe_slot(state, faction_key=args.faction, turn_phase=phase or "immediate")
        elif args.test == "probe-recruit":
            cmd = preset_probe_recruit(state, faction_key=args.faction, turn_phase=phase or "immediate")
        else:
            raise AssertionError(f"Unhandled preset: {args.test}")
        if args.min_turn is not None:
            cmd["min_turn"] = args.min_turn
    else:
        parser.error("Specify one of --test, --action-json, or --command-file")

    if args.dry_run:
        print(json.dumps(cmd, indent=2))
        return 0

    out_path = write_command(cmd, args.output)
    print(f"Wrote {cmd['command_id']} -> {out_path}")
    print(json.dumps(cmd, indent=2))

    if args.wait:
        res = wait_for_result(
            cmd["command_id"],
            args.result,
            timeout_s=args.timeout,
            accept_queued=args.accept_queued,
        )
        print("Result:")
        print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
