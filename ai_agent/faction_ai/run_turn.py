"""Single-faction AI turn runner (dry-run by default; --execute queues orders in Attila)."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import contextlib
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from . import config, diplomatic_chat, rolling_session
from .briefing import build_briefing, hand_construction_to_native_ai
from .unfinished_orders import REPLACING_ORDERS, refused_entries, show_unfinished_orders, unfinished_orders
from .combat import acknowledged_characters, observe_attacks, reconcile_delayed_attacks
from .executor import (
    NATIVE_CONSTRUCTION_REJECT_REASON,
    acting_cqis,
    build_state_writer_batches,
    deal_signature,
    recruit_cost,
    split_later_orders,
    submit_batches,
    validate_orders,
)
from .movement import MOVEMENT_ACTIONS, move_readback, read_move_positions, recovery_order
from .faction_lore import get_faction_description, inject_faction_lore
from .imperial import (
    build_hybrid_briefing,
    resolve_emperor_ai,
    resolve_imperial_mode,
    run_council_step,
)
from .memory import (
    accept_strategic_plan,
    active_busy_slots,
    anonymize_order_receipt,
    apply_memory_update,
    apply_ready_strategic_plan,
    bind_strategic_plan,
    detect_strategic_shock,
    load_memory,
    reconcile_pending_human_deals,
    record_turn_observations,
    save_memory,
    should_run_strategic_review,
    snapshot_from_briefing,
    note_armies_lost_since,
    note_unplayed_turns,
    sync_memory_for_turn,
    update_strategic_plan_changes,
)
from .planner import (
    _prepare_briefing_for_prompt,
    TurnSession,
    build_court_followup_prompt,
    build_followup_prompt,
    build_turn_prompt,
    build_turn_system_prompt,
    build_turn_user_prompt,
    compact_chat_briefing,
    prompt_facts,
    plan_court_reply,
    plan_strategic_review,
)
from .terrain_map import TerrainMap, exposed_move_tile, load_or_probe_terrain_map, nearby_land_move, render_stuck_move_patch, route_move_waypoints
from .telemetry import TurnTiming, observed_turn_state
from . import front_checks, settle, two_part_turn
from .change_filter import army_changes, urgent_changes
from .plan_ahead import (
    apply_review, build_review_prompt, changed_holdings, diff_view, idle_armies, is_drift, leave_muster_first,
    project_turn_start,
)
from .split_turn import (
    build_preparation_prompt,
    build_tactical_split_briefing,
    choose_early_deals,
    matches_held_turn,
    shortlist_buildings,
)
from .directed_movement import (
    GOAL_ORDERS, current_goals, next_goal_leg, outer_staging_retry, resolve_orders, support_staged, validated_goals,
)

from ..proc_utils import take_call_info
from ..usage_limits import is_usage_limit

import app_paths

FACTION_AI_DIR = Path(__file__).resolve().parent
REPO_ROOT = app_paths.bundle_root()
DEFAULT_STATE_FILE = app_paths.state_reader_dir() / "state.json"
DEFAULT_PROMPT_FILE = config.default_prompt_path()


def default_memory_path(faction_key: str) -> Path:
    return app_paths.faction_memory_dir() / f"{faction_key}.json"


def _resolve_ai_override(
    base: config.AISettings,
    *,
    model_override: str | None = None,
    thinking_override: str | None = None,
    only_when_matching: config.AISettings | None = None,
) -> config.AISettings:
    """Resolve model/thinking overrides while keeping agy effort suffixes aligned."""
    thinking = (
        thinking_override
        if thinking_override is not None and (only_when_matching is None or base.thinking == only_when_matching.thinking)
        else base.thinking
    )
    model = (
        model_override
        if model_override is not None and (only_when_matching is None or base.model == only_when_matching.model)
        else base.model
    )
    if base.agent == "agy" and isinstance(model, str) and thinking in ("low", "medium", "high"):
        for sfx in ("-low", "-medium", "-high"):
            if model.endswith(sfx):
                model = f"{model[:-len(sfx)]}-{thinking}"
                break
    return config.AISettings(base.agent, model, thinking)


STATE_REQUEST_REPEAT_S = 3.0  # an answer normally takes 0.1-0.2 s


class StateReadTimeout(RuntimeError):
    """Attila did not write a fresh state in time."""


def refresh_live_state(
    timeout: float = 15.0,
    *,
    focus_factions: list[str] | tuple[str, ...] | set[str] | None = None,
    full: bool = False,
) -> None:
    """Ask the running game to dump a fresh state_reader/state.json in-process (no subprocess spawn).

    Asks again every few seconds until an answer arrives; an answer to any of these requests is fresh.
    """
    reader_dir = app_paths.state_reader_dir()
    req_path = reader_dir / "request.txt"
    state_path = reader_dir / "state.json"
    options = ""
    if focus_factions:
        cleaned = ",".join(sorted({str(f).strip() for f in focus_factions if str(f).strip()}))
        if cleaned:
            options += f"|focus={cleaned}"
    if full:
        options += "|full=1"
    reader_dir.mkdir(parents=True, exist_ok=True)
    tmp_req = reader_dir / f"request.{os.getpid()}.{threading.get_ident()}.tmp"
    markers: list[str] = []

    def send_request() -> None:
        token = uuid.uuid4().hex  # Lua ignores a request it has already seen
        markers.extend((f'"request_id": "{token}"', f'"request_id":"{token}"'))
        spec = token + options
        tmp_req.write_text(spec, encoding="utf-8")
        for attempt in range(5):
            try:
                os.replace(tmp_req, req_path)
                break
            except PermissionError:
                if attempt == 4:
                    try:
                        tmp_req.unlink(missing_ok=True)
                    except OSError:
                        pass
                    req_path.write_text(spec, encoding="utf-8")
                else:
                    time.sleep(0.015 * (attempt + 1))

    last_sig: tuple[int, int] | None = None
    deadline = time.monotonic() + float(timeout)
    next_request = 0.0
    while time.monotonic() < deadline:
        if time.monotonic() >= next_request:
            send_request()
            next_request = time.monotonic() + STATE_REQUEST_REPEAT_S
        if state_path.is_file():
            try:
                st = state_path.stat()
                sig = (st.st_mtime_ns, st.st_size)
                if sig != last_sig:
                    with state_path.open("rb") as fh:
                        head = fh.read(512).decode("utf-8", errors="ignore")
                    if any(m in head for m in markers):
                        return
                    if "request_id" not in head:
                        full_text = state_path.read_text(encoding="utf-8", errors="ignore")
                        if any(m in full_text for m in markers):
                            return
                    last_sig = sig  # only after a successful read: Windows can lock the file for a moment
            except OSError:
                pass
        time.sleep(0.02)
    raise StateReadTimeout("state_reader timeout waiting for game. Make sure Attila is running with a loaded campaign.")


_ORIG_REFRESH_LIVE_STATE = refresh_live_state

MODEL_RETRY_DELAY_S = 3.0
_MODEL_ERRORS = (OSError, ValueError, RuntimeError, subprocess.SubprocessError)


class ModelUnavailableError(RuntimeError):
    """The AI app gave no usable plan (usage limit, or a second failure in a row). No order was sent."""


def _build_briefing_from_prepared(
    state: dict[str, Any],
    faction_key: str,
    *,
    player_faction_key: str | None,
    incoming_offers: list[dict[str, Any]] | None,
    prepared_briefing: dict[str, Any],
    locked_slots: dict[str, str] | None = None,
    busy_slots: set[str] | None = None,
    terrain_map: TerrainMap | None = None,
    imperial_mode_override: str | None = None,
    derived_cache: dict[str, Any] | None = None,
    include_leader_profile: bool = True,
    cached_trade: tuple[list[str], str] | None = None,
) -> dict[str, Any]:
    """Build a briefing from an in-memory state + Lua `prepared_briefing` payload without modifying shared `state`."""
    local_state = {**state, "factions": [dict(f) for f in (state.get("factions") or [])]}
    own_fac = next((f for f in local_state["factions"] if f.get("key") == faction_key), None)
    if cached_trade is not None and own_fac is not None:
        own_fac["verified_trade_partners"], own_fac["trade_eligibility_status"] = cached_trade
    tv = prepared_briefing.get("treaty")
    if isinstance(tv, dict) and own_fac is not None:
        for field in (
            "non_aggression_pacts_with",
            "defensive_allies_with",
            "military_allies_with",
            "military_access_with",
            "vassals",
            "vassal_of",
        ):
            if isinstance(tv.get(field), list):
                own_fac[field] = tv[field]
    wv = prepared_briefing.get("world_vassals")
    if isinstance(wv, dict):
        for f_item in local_state["factions"]:
            fk_item = f_item.get("key")
            entry_wv = wv.get(fk_item) if isinstance(fk_item, str) else None
            if isinstance(entry_wv, dict):
                if isinstance(entry_wv.get("vassals"), list) and not f_item.get("vassals"):
                    f_item["vassals"] = list(entry_wv["vassals"])
                if isinstance(entry_wv.get("vassal_of"), list) and not f_item.get("vassal_of"):
                    f_item["vassal_of"] = list(entry_wv["vassal_of"])
    fm_val = prepared_briefing.get("force_management")
    force_management = fm_val if isinstance(fm_val, dict) else None
    raw_rec = prepared_briefing.get("recruit_by_cqi")
    recruit_pools_by_cqi = (
        {int(k): v for k, v in raw_rec.items() if str(k).lstrip("-").isdigit() and isinstance(v, list)}
        if isinstance(raw_rec, dict)
        else {}
    )
    raw_sc = prepared_briefing.get("siege_by_cqi")
    siege_by_cqi = (
        {int(k): v for k, v in raw_sc.items() if str(k).lstrip("-").isdigit() and isinstance(v, dict)}
        if isinstance(raw_sc, dict)
        else {}
    )
    raw_sr = prepared_briefing.get("siege_by_region")
    siege_by_region = (
        {str(k): v for k, v in raw_sr.items() if isinstance(v, dict)}
        if isinstance(raw_sr, dict)
        else {}
    )
    raw_con = prepared_briefing.get("constructing_slots")
    eff_busy = set(busy_slots or ())
    if isinstance(raw_con, dict):
        eff_busy.update(str(k) for k, v in raw_con.items() if v)
    raw_ulock = prepared_briefing.get("unbuilt_locked_slots")
    unbuilt_locked = (
        {str(k) for k, v in raw_ulock.items() if v}
        if isinstance(raw_ulock, dict) and raw_ulock
        else None
    )
    raw_bs = prepared_briefing.get("buildable_by_slot")
    buildable_by_slot = (
        {
            str(k): ([str(x) for x in v if x] if isinstance(v, list) else [])
            for k, v in raw_bs.items()
            if isinstance(v, (list, dict))
        }
        if isinstance(raw_bs, dict) and raw_bs
        else None
    )
    raw_bm = prepared_briefing.get("buildable_meta")
    buildable_meta = raw_bm if isinstance(raw_bm, dict) else None
    raw_fin = prepared_briefing.get("finance")
    faction_finance = raw_fin if isinstance(raw_fin, dict) else None
    own_regs_stub = [{"key": rk} for rk in ((own_fac or {}).get("regions") or [])]
    mode_hint = resolve_imperial_mode(
        faction_key,
        {"our_faction": {"regions": own_regs_stub}},
        override_mode=imperial_mode_override,
    )
    return build_briefing(
        local_state,
        faction_key,
        player_faction_key=player_faction_key,
        locked_slots=locked_slots,
        busy_slots=eff_busy or None,
        unbuilt_locked_slots=unbuilt_locked,
        buildable_by_slot=buildable_by_slot,
        buildable_cost_by_slot=prepared_briefing.get("buildable_cost_by_slot"),
        buildable_meta=buildable_meta,
        faction_finance=faction_finance,
        incoming_offers=incoming_offers,
        recruit_pools_by_cqi=recruit_pools_by_cqi,
        siege_by_cqi=siege_by_cqi,
        siege_by_region=siege_by_region,
        force_management=force_management,
        terrain_map=terrain_map,
        include_map=(mode_hint == "full"),
        derived_cache=derived_cache,
        include_leader_profile=include_leader_profile,
    )


def _briefing_vassal_relationships(briefing: dict[str, Any]) -> dict[str, tuple[tuple[str, ...], ...]]:
    relationships = {}
    for faction in [briefing.get("our_faction"), *(briefing.get("notable_factions") or [])]:
        if isinstance(faction, dict) and faction.get("key"):
            ties = tuple(tuple(sorted(faction.get(key) or [])) for key in ("vassals", "vassal_of"))
            if any(ties):
                relationships[faction["key"]] = ties
    return relationships


def compute_turn_invalidation_fingerprint(
    briefing: dict[str, Any],
    *,
    incoming_offers: list[dict[str, Any]] | None = None,
    inbox_sig: tuple[Any, ...] | list[Any] | None = None,
    strategic_plan: Any = None,
) -> str:
    """Compute a deterministic state digest; any mismatch invalidates a speculative Step-1 plan."""
    import hashlib

    our = briefing.get("our_faction") or {}
    dip_fields = {
        k: sorted(str(x) for x in (our.get(k) or []))
        for k in (
            "at_war_with",
            "allied_with",
            "trading_with",
            "verified_trade_partners",
            "non_aggression_pacts_with",
            "defensive_allies_with",
            "military_allies_with",
            "military_access_with",
            "vassals",
            "vassal_of",
        )
    }
    regs = [
        {
            "key": r.get("key"),
            "po": r.get("public_order"),
            "siege": bool(r.get("under_siege")),
            "siege_detail": r.get("siege"),
            "sally_odds": r.get("sally_odds"),
            "thr": bool(r.get("threatened")),
            "reb": bool(r.get("rebel_army_present")),
            "builds": [
                (o.get("kind"), o.get("slot_index"), o.get("building_key"), o.get("cost"))
                for o in (r.get("build_options") or [])
            ],
            "repairs": [
                (o.get("slot_index"), o.get("building_key"), o.get("cost"))
                for o in (r.get("repair_options") or [])
            ],
        }
        for r in (our.get("regions") or [])
        if isinstance(r, dict)
    ]
    armies = [
        {
            "cqi": a.get("cqi"),
            "x": a.get("x"),
            "y": a.get("y"),
            "reg": a.get("region_key"),
            "uc": a.get("unit_count"),
            "men": a.get("men"),
            "str": a.get("avg_strength_pct"),
            "st": a.get("stance"),
            "mv": a.get("can_move"),
            "bes": a.get("is_besieging"),
            "sea": a.get("is_at_sea"),
            "rec": [(u.get("unit_key"), u.get("cost")) for u in (a.get("recruit_options") or [])],
            "siege": a.get("siege"),
            "sally_odds": a.get("sally_odds"),
        }
        for a in (our.get("armies") or [])
        if isinstance(a, dict)
    ]
    our_war_set = {str(x) for x in (our.get("at_war_with") or [])}
    notable = []
    for nf in (briefing.get("notable_factions") or []):
        if not isinstance(nf, dict):
            continue
        nf_key = nf.get("key")
        is_enemy = nf_key in our_war_set or nf.get("relation") == "at_war"
        notable.append(
            {
                "key": nf_key,
                "rel": nf.get("relation"),
                "tw": sorted(str(x) for x in (nf.get("treaties_with_us") or [])),
                "war": sorted(str(x) for x in (nf.get("at_war_with") or [])),
                "rc": nf.get("total_regions"),
                "armies": [
                    (
                        (na.get("cqi"), na.get("x"), na.get("y"), na.get("unit_count"), na.get("men"), na.get("stance"))
                        if (is_enemy or float(na.get("distance") or 0.0) <= 45.0)
                        else (na.get("cqi"), na.get("unit_count"))
                    )
                    for na in (nf.get("nearby_armies") or [])
                ],
                "regs": [
                    (nr.get("key"), nr.get("owner"), nr.get("under_siege"), nr.get("siege"),
                     nr.get("assault_odds"), nr.get("naval_assault_odds"))
                    for nr in (nf.get("nearby_regions") or [])
                ],
            }
        )
    fm = our.get("force_management") or {}
    payload = {
        "turn": briefing.get("turn"),
        "season": briefing.get("season"),
        "treasury": our.get("treasury"),
        "fm": (fm.get("army_count"), fm.get("army_cap"), fm.get("can_raise_army")),
        "dip": dip_fields,
        "regs": regs,
        "armies": armies,
        "notable": notable,
        "world_vassals": _briefing_vassal_relationships(briefing),
        "offers": list(incoming_offers if incoming_offers is not None else (briefing.get("incoming_offers") or [])),
        "inbox": list(inbox_sig or ()),
        "strat": strategic_plan,
        "chat": briefing.get("diplomatic_court_chat") or [],
        "player_chat": briefing.get("diplomatic_player_chat") or [],
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _enemy_tactical_snapshot(
    briefing: dict[str, Any], *, prospective_wars: set[str] | None = None,
) -> tuple[Any, ...]:
    """Summarize current and prospective combat threats for speculative plan checks."""
    our_war_set = {str(x) for x in ((briefing.get("our_faction") or {}).get("at_war_with") or [])}
    enemies: list[Any] = []
    close_neutrals: list[Any] = []
    for fac in briefing.get("notable_factions") or []:
        if not isinstance(fac, dict):
            continue
        fk = str(fac.get("key") or "")
        is_enemy = fk in our_war_set or fac.get("relation") == "at_war"
        if is_enemy or (prospective_wars and fk in prospective_wars):
            armies_sig = tuple(
                (
                    a.get("cqi"),
                    a.get("x"),
                    a.get("y"),
                    a.get("unit_count"),
                    a.get("men"),
                    a.get("avg_strength_pct"),
                    a.get("stance"),
                    bool(a.get("is_besieging")),
                    bool(a.get("is_at_sea")),
                    bool(a.get("is_navy")),
                    a.get("assault_odds"),
                )
                for a in (fac.get("nearby_armies") or [])
                if isinstance(a, dict)
            )
            regs_sig = tuple(
                (
                    r.get("key"),
                    bool(r.get("under_siege")),
                    r.get("siege"),
                    r.get("garrison_unit_count"),
                    r.get("assault_odds"),
                    r.get("naval_assault_odds"),
                )
                for r in (fac.get("nearby_regions") or [])
                if isinstance(r, dict)
            )
            enemies.append((fk, armies_sig, regs_sig))
        else:
            for a in fac.get("nearby_armies") or []:
                if not isinstance(a, dict):
                    continue
                dist = a.get("distance_to_us") if a.get("distance_to_us") is not None else a.get("distance")
                if dist is not None and float(dist) <= 22.0:
                    close_neutrals.append((fk, a.get("cqi"), a.get("x"), a.get("y"), a.get("unit_count"), a.get("stance")))
    return (tuple(enemies), tuple(close_neutrals))


def _project_speculative_turn_start_ap(briefing: dict[str, Any]) -> None:
    """Project deterministic Turn-N AP reset for idle DEFAULT armies before FactionTurnStart."""
    own = briefing.get("our_faction")
    if not isinstance(own, dict):
        return
    besieged_regions = {
        r.get("key") for r in (own.get("regions") or [])
        if isinstance(r, dict) and r.get("under_siege") and isinstance(r.get("key"), str)
    }
    for army in own.get("armies") or []:
        if not isinstance(army, dict):
            continue
        if army.get("stance") != "DEFAULT" or army.get("can_move") or army.get("is_besieging"):
            continue
        if army.get("in_settlement") and (army.get("region_key") or army.get("region")) in besieged_regions:
            continue
        army["movement_remaining_pct"] = 100
        army["can_move"] = True


def can_fast_validate_speculative_plan(
    spec_briefing: dict[str, Any],
    live_briefing: dict[str, Any],
    spec_plan: dict[str, Any],
    *,
    terrain_map: TerrainMap | None = None,
    spec_inbox_sig: Any = None,
    live_inbox_sig: Any = None,
    spec_strategic_plan: Any = None,
    live_strategic_plan: Any = None,
    treasury_drift_limit: int | None = None,
) -> tuple[bool, str]:
    """Verify strictly whether a speculative Step-1 plan stays 100% valid & strategically sound."""
    if not isinstance(spec_plan, dict):
        return False, "no_spec_plan"
    s_our = spec_briefing.get("our_faction") or {}
    l_our = live_briefing.get("our_faction") or {}
    if spec_briefing.get("turn") != live_briefing.get("turn"):
        return False, "turn_changed"
    if sorted(str(x) for x in (s_our.get("at_war_with") or [])) != sorted(str(x) for x in (l_our.get("at_war_with") or [])):
        return False, "war_changed"
    for dk in (
        "allied_with",
        "trading_with",
        "non_aggression_pacts_with",
        "defensive_allies_with",
        "military_allies_with",
        "military_access_with",
        "vassals",
        "vassal_of",
    ):
        if sorted(str(x) for x in (s_our.get(dk) or [])) != sorted(str(x) for x in (l_our.get(dk) or [])):
            return False, "treaties_changed"
    if (spec_briefing.get("incoming_offers") or []) != (live_briefing.get("incoming_offers") or []):
        return False, "offers_changed"
    if (spec_briefing.get("diplomatic_court_chat") or []) != (live_briefing.get("diplomatic_court_chat") or []):
        return False, "court_chat_changed"
    if (spec_briefing.get("diplomatic_player_chat") or []) != (live_briefing.get("diplomatic_player_chat") or []):
        return False, "player_chat_changed"
    if (spec_inbox_sig is not None or live_inbox_sig is not None) and spec_inbox_sig != live_inbox_sig:
        return False, "inbox_changed"
    if (spec_strategic_plan is not None or live_strategic_plan is not None) and spec_strategic_plan != live_strategic_plan:
        return False, "strategic_plan_changed"

    s_regs = {r.get("key"): r for r in (s_our.get("regions") or []) if isinstance(r, dict)}
    l_regs = {r.get("key"): r for r in (l_our.get("regions") or []) if isinstance(r, dict)}
    if set(s_regs) != set(l_regs):
        return False, "own_regions_changed"
    for rk, lr in l_regs.items():
        sr = s_regs[rk]
        for flag in ("under_siege", "threatened", "rebel_army_present"):
            if bool(lr.get(flag)) != bool(sr.get(flag)):
                return False, f"region_threat_changed:{rk}"

    s_arms = {a.get("cqi"): a for a in (s_our.get("armies") or []) if isinstance(a, dict)}
    l_arms = {a.get("cqi"): a for a in (l_our.get("armies") or []) if isinstance(a, dict)}
    if set(s_arms) != set(l_arms):
        return False, "own_armies_changed"
    for acqi, la in l_arms.items():
        sa = s_arms[acqi]
        for attr in ("x", "y", "can_move", "stance", "unit_count", "in_settlement", "is_at_sea", "is_besieging", "siege"):
            if la.get(attr) != sa.get(attr):
                return False, f"own_army_changed:{acqi}:{attr}"
        # Allow passive turn-start replenishment/healing; only invalidate on a >10% strength drop.
        s_men = sa.get("men")
        l_men = la.get("men")
        if s_men is not None and l_men is not None and float(s_men) > 0 and float(l_men) < float(s_men) * 0.90:
            return False, f"own_army_changed:{acqi}:men"
        s_pct = sa.get("avg_strength_pct")
        l_pct = la.get("avg_strength_pct")
        if s_pct is not None and l_pct is not None and float(l_pct) < float(s_pct) - 10.0:
            return False, f"own_army_changed:{acqi}:avg_strength_pct"

    raw_orders = spec_plan.get("orders")
    if not isinstance(raw_orders, list):
        return False, "missing_orders"
    prospective_wars = {
        o["target_faction_key"] for o in raw_orders
        if isinstance(o, dict) and o.get("type") == "declare_war" and isinstance(o.get("target_faction_key"), str)
    }
    relevant_vassal_factions = (
        {str(x) for x in (s_our.get("key"), l_our.get("key")) if x}
        | {str(x) for x in (s_our.get("at_war_with") or []) if x}
        | {str(x) for x in (l_our.get("at_war_with") or []) if x}
        | prospective_wars
    )

    def _relevant_vassals(briefing: dict[str, Any]) -> dict[str, tuple[tuple[str, ...], ...]]:
        rels = _briefing_vassal_relationships(briefing)
        return {
            fk: ties for fk, ties in rels.items()
            if fk in relevant_vassal_factions
            or any(peer in relevant_vassal_factions for group in ties for peer in group)
        }

    if _relevant_vassals(spec_briefing) != _relevant_vassals(live_briefing):
        return False, "vassal_relationships_changed"
    if _visible_enemy_sets(spec_briefing) != _visible_enemy_sets(live_briefing):
        return False, "enemy_visibility_changed"
    if _enemy_tactical_snapshot(spec_briefing, prospective_wars=prospective_wars) != _enemy_tactical_snapshot(
        live_briefing, prospective_wars=prospective_wars,
    ):
        return False, "enemy_state_changed"

    # Optional treasury drift guard (disabled by default; live order validation still catches unaffordable orders).
    if treasury_drift_limit is not None:
        spec_tr = int(s_our.get("treasury") or 0)
        live_tr = int(l_our.get("treasury") or 0)
        if abs(live_tr - spec_tr) >= treasury_drift_limit:
            return False, "treasury_drift"

    spec_valid, spec_rej = validate_orders(raw_orders, spec_briefing, terrain_map=terrain_map)
    live_valid, live_rej = validate_orders(raw_orders, live_briefing, terrain_map=terrain_map)
    if len(live_valid) != len(spec_valid) or len(live_rej) != len(spec_rej):
        return False, "order_validation_changed"

    def _sig(items: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
        return [
            (
                o.get("type"),
                o.get("cqi"),
                o.get("target_faction_key"),
                o.get("target_region_key"),
                o.get("region_key"),
                o.get("slot_index"),
                o.get("building_key"),
                o.get("unit_key"),
                tuple(o.get("actions") or []),
            )
            for o in items
        ]

    if _sig(live_valid) != _sig(spec_valid):
        return False, "validated_signature_changed"
    return True, "validated_hit"


def attach_chat_context(
    briefing: dict[str, Any],
    *,
    chat_dir: Path | None,
    faction_key: str,
    player_faction_key: str | None,
    turn_num: int,
    since_court_turn: int,
    include_court_chat: bool = True,
) -> tuple[dict[str, Any], list[tuple[Path, dict[str, Any]]], list[tuple[Any, ...]]]:
    """Attach unread inbox, court history, and player chat thread without mutating caller's dict."""
    if chat_dir is None:
        return briefing, [], []
    raw_inbox = diplomatic_chat.messages(chat_dir, faction_key, include_read=False)
    inbox = [
        (p, m)
        for p, m in raw_inbox
        if not (isinstance(m.get("turn"), int) and not isinstance(m.get("turn"), bool) and turn_num > 0 and m["turn"] > turn_num)
    ]
    inbox_sig = [
        (m.get("turn"), m.get("sender"), m.get("recipient"), m.get("text"))
        for _p, m in inbox
    ]
    out = dict(briefing)
    if include_court_chat:
        court_history = [
            m for m in diplomatic_chat.court_history(chat_dir, faction_key, int(since_court_turn or 0))
            if isinstance(m.get("turn"), int) and m["turn"] <= turn_num
        ]
        if court_history:
            out["diplomatic_court_chat"] = court_history
    if player_faction_key:
        chat_since_turn = max(1, turn_num - max(0, config.CHAT_HISTORY_TURNS - 1)) if turn_num > 0 else None
        player_chat = [
            msg
            for msg in diplomatic_chat.thread(
                chat_dir, faction_key, player_faction_key, since_turn=chat_since_turn, include_unread=False,
            )
            if msg.get("turn") is None
            or (isinstance(msg.get("turn"), int) and not isinstance(msg.get("turn"), bool) and msg["turn"] <= turn_num)
        ]
        if player_chat:
            out["diplomatic_player_chat"] = player_chat
    if inbox:
        out["diplomatic_inbox"] = [
            {"sender": message.get("sender"), "text": message["text"]}
            for _, message in inbox
        ]
    return out, inbox, inbox_sig


def build_invalidation_replan_prompt(
    spec_briefing: dict[str, Any],
    live_briefing: dict[str, Any],
) -> tuple[str | None, bool]:
    """Return `(warm_delta_prompt, major_reset)`. When major_reset is True, run full fresh Step 1."""
    s_our = spec_briefing.get("our_faction") or {}
    l_our = live_briefing.get("our_faction") or {}
    if spec_briefing.get("turn") != live_briefing.get("turn"):
        return None, True
    if sorted(str(x) for x in (s_our.get("at_war_with") or [])) != sorted(str(x) for x in (l_our.get("at_war_with") or [])):
        return None, True
    s_reg_keys = {r.get("key") for r in (s_our.get("regions") or []) if isinstance(r, dict)}
    l_reg_keys = {r.get("key") for r in (l_our.get("regions") or []) if isinstance(r, dict)}
    if s_reg_keys != l_reg_keys:
        return None, True
    s_arm_keys = {a.get("cqi") for a in (s_our.get("armies") or []) if isinstance(a, dict)}
    l_arm_keys = {a.get("cqi") for a in (l_our.get("armies") or []) if isinstance(a, dict)}
    if not s_arm_keys <= l_arm_keys:
        return None, True
    if any(r.get("under_siege") for r in (l_our.get("regions") or [])) != any(r.get("under_siege") for r in (s_our.get("regions") or [])):
        return None, True

    delta: dict[str, Any] = {}
    if l_our.get("treasury") != s_our.get("treasury"):
        delta["treasury"] = l_our.get("treasury")
    for dk in (
        "allied_with", "trading_with", "verified_trade_partners", "trade_eligibility_status", "non_aggression_pacts_with",
        "defensive_allies_with", "military_allies_with", "military_access_with", "vassals", "vassal_of",
    ):
        if l_our.get(dk) != s_our.get(dk):
            delta[dk] = l_our.get(dk)
    if l_our.get("force_management") != s_our.get("force_management"):
        delta["force_management"] = l_our.get("force_management")
    s_regs_by = {r.get("key"): r for r in (s_our.get("regions") or []) if isinstance(r, dict)}
    chg_regs = [r for r in (l_our.get("regions") or []) if isinstance(r, dict) and r != s_regs_by.get(r.get("key"))]
    if chg_regs:
        delta["changed_regions"] = chg_regs
    s_arms_by = {a.get("cqi"): a for a in (s_our.get("armies") or []) if isinstance(a, dict)}
    chg_arms = [a for a in (l_our.get("armies") or []) if isinstance(a, dict) and a != s_arms_by.get(a.get("cqi"))]
    if chg_arms:
        delta["changed_armies"] = chg_arms
    if (live_briefing.get("notable_factions") or []) != (spec_briefing.get("notable_factions") or []):
        delta["notable_factions"] = [
            ({k: v for k, v in fac.items() if k != "is_human_player"} if isinstance(fac, dict) else fac)
            for fac in (live_briefing.get("notable_factions") or [])
        ]
    if (live_briefing.get("incoming_offers") or []) != (spec_briefing.get("incoming_offers") or []):
        delta["incoming_offers"] = live_briefing.get("incoming_offers") or []
    live_chat = list(live_briefing.get("diplomatic_court_chat") or []) + list(live_briefing.get("diplomatic_player_chat") or [])
    spec_chat = list(spec_briefing.get("diplomatic_court_chat") or []) + list(spec_briefing.get("diplomatic_player_chat") or [])
    if live_chat != spec_chat:
        delta["diplomatic_court_chat"] = live_chat
    if (live_briefing.get("diplomatic_inbox") or []) != (spec_briefing.get("diplomatic_inbox") or []):
        delta["diplomatic_inbox"] = live_briefing.get("diplomatic_inbox") or []
    if (live_briefing.get("recent_events") or []) != (spec_briefing.get("recent_events") or []):
        delta["recent_events"] = live_briefing.get("recent_events") or []

    prompt = "\n".join([
        "=== PRE-TURN DRAFT INVALIDATED BEFORE YOUR TURN ===",
        "Your previous plan was drafted earlier on this turn before intervening events/native CAI finished.",
        "Discard outdated assumptions and output ONE fresh final JSON turn decision matching the schema using these live updates:",
        json.dumps(delta, ensure_ascii=True, separators=(",", ":")),
    ])
    return prompt, False


def _load_personality_text(
    prompt_file: Path,
    faction_key: str,
    *,
    include_faction_lore: bool = config.INCLUDE_FACTION_LORE,
    game_root: Path | None = None,
    campaign_folder: str | None = None,
) -> str:
    base = prompt_file.read_text(encoding="utf-8")
    if not include_faction_lore:
        return base
    try:
        kwargs: dict[str, Any] = {"campaign_folder": campaign_folder or "main_attila"}
        if game_root is not None:
            kwargs["game_root"] = game_root
        desc = get_faction_description(faction_key, **kwargs)
    except Exception:  # noqa: BLE001
        desc = None
    return inject_faction_lore(base, desc)


def _as_drafted(order: dict[str, Any], drafted: list[dict[str, Any]]) -> dict[str, Any]:
    """The drafted order behind a refused one: a movement goal is checked as the `move_army` it was translated to."""
    if order in drafted or order.get("type") != "move_army":
        return order
    return next((o for o in drafted if o.get("type") in GOAL_ORDERS and o.get("cqi") == order.get("cqi")), order)


def draft_review_prompt(
    draft: dict[str, Any],
    briefing: dict[str, Any],
    facts: dict[str, Any],
    *,
    terrain_map: TerrainMap | None,
    movement_goals: dict[str, Any] | None,
    native_construction: bool = False,
) -> str | None:
    """What the model has to know before its draft is sent, or None when nothing that matters changed.

    Draft orders that are no longer possible are listed for the model and taken out of the draft.
    """
    changes = {
        **changed_holdings(draft["briefing"], briefing),
        **diff_view(draft["prompt_facts"], facts, is_drift),
    }
    drafted = [o for o in draft["plan"].get("orders") or [] if isinstance(o, dict)]
    orders, _later = split_later_orders([dict(o) for o in drafted])  # orders after a move are checked when it is done
    invalid: list[dict[str, Any]] = []
    goal_cqis = None
    if movement_goals is not None:
        orders, invalid, goals = resolve_orders(
            orders, briefing, terrain_map, current_goals(movement_goals, briefing), resume=False,
        )
        goal_cqis = set(goals) or None
    _, rejected = validate_orders(
        orders, briefing, terrain_map=terrain_map, directed_goal_cqis=goal_cqis,
        native_construction=native_construction,
    )
    own = facts.get("our_faction") or {}
    problems = []
    for item in [*invalid, *rejected]:
        order = _as_drafted(item.get("order") or {}, drafted)
        # Show what is possible instead; ordinary option changes are not listed.
        options = [
            row.get(name) for rows, key, name, value in (
                (own.get("regions"), "key", "build_options", order.get("region_key") if order.get("slot_index") is not None else None),
                (own.get("armies"), "cqi", "recruit_options", order.get("cqi") if order.get("type") == "recruit_unit" else None),
            ) if value is not None for row in rows or [] if isinstance(row, dict) and row.get(key) == value
        ]
        problems.append({**item, "order": order, **({"possible_now": options[0]} if options and options[0] else {})})
    draft["plan"] = {**draft["plan"], "orders": _without(drafted, [p["order"] for p in problems])}
    idle = idle_armies(draft["plan"]["orders"], briefing)
    if not changes and not problems and not idle:
        return None
    return build_review_prompt(changes, problems, idle)


def _without(orders: list[dict[str, Any]], removed: list[Any]) -> list[dict[str, Any]]:
    """`orders` minus one copy per entry of `removed`: three equal recruit orders are three units."""
    left = list(removed)
    kept = []
    for order in orders:
        if order in left:
            left.remove(order)
        else:
            kept.append(order)
    return kept


def settle_early_draft(
    draft: dict[str, Any], briefing: dict[str, Any], facts: dict[str, Any], *,
    terrain_map: TerrainMap | None, movement_goals: dict[str, Any] | None, native_construction: bool = False,
    gold_is_estimate: bool = False, busy_slots: set[str] | None = None,
) -> dict[str, Any]:
    """plan_ahead "early": split a drafted turn into economy orders to send now and army orders to check.

    `gold_is_estimate`: the treasury still moves before the orders are given (live: 12,400 less to 14,900 more), so no
    army order is called too expensive and the prompt says that the gold is not final.
    `busy_slots`: where Attila already builds or repairs now; a repair drafted before that began is dropped.

    Returns the possible economy orders, buildings that wait for leftover gold, skipped orders, the army part of the
    draft without impossible orders, the gold left for armies, and the review prompt (None when nothing changed).
    """
    drafted = [dict(o) for o in draft["plan"].get("orders") or [] if isinstance(o, dict)]
    treasury = int((briefing.get("our_faction") or {}).get("treasury") or 0)
    economy = [
        o for o in two_part_turn.part_orders(drafted, economy=True)
        if o.get("type") != "repair_building" or f"{o.get('region_key')}:{o.get('slot_index')}" not in (busy_slots or ())
    ]
    _, rejected = validate_orders([dict(o) for o in economy], briefing, terrain_map=terrain_map,
                                  native_construction=native_construction)
    kept = _without(economy, [item.get("order") for item in rejected])
    waiting = [
        item["order"] for item in rejected if str(item.get("reason")).startswith("insufficient treasury")
        and item["order"].get("type") in ("construct_building", "repair_building")
    ] if int((briefing.get("our_faction") or {}).get("net_income") or 0) > 0 else []
    skipped = [item for item in rejected if item.get("order") not in waiting]
    gold = treasury - two_part_turn.spent_gold(kept, briefing)

    armies = leave_muster_first(two_part_turn.part_orders(drafted, economy=False), briefing)
    army_briefing = {**briefing, "our_faction": {**(briefing.get("our_faction") or {}), "treasury": gold}}
    orders, _later = split_later_orders([dict(o) for o in armies])  # orders after a move are checked when it is done
    invalid, goal_cqis = [], None
    if movement_goals is not None:
        orders, invalid, goals = resolve_orders(
            orders, army_briefing, terrain_map, current_goals(movement_goals, army_briefing), resume=False,
        )
        goal_cqis = set(goals) or None
    _, army_rejected = validate_orders(orders, army_briefing, terrain_map=terrain_map, directed_goal_cqis=goal_cqis,
                                       native_construction=native_construction)
    now = two_part_turn._military_view(facts, gold)
    options = {a.get("cqi"): a.get("recruit_options") for a in now["our_faction"].get("armies") or []}
    problems = []
    for item in [*invalid, *army_rejected]:
        if gold_is_estimate and any(mark in str(item.get("reason")) for mark in ("insufficient treasury", "no affordable")):
            continue
        order = _as_drafted(item.get("order") or {}, armies)
        possible = options.get(order.get("cqi")) if order.get("type") == "recruit_unit" and isinstance(order.get("cqi"), int) else None
        problems.append({**item, "order": order, **({"possible_now": possible} if possible else {})})
    impossible = [p.get("order") for p in problems]
    army_plan = {**draft["plan"], "orders": _without(armies, impossible), "diplomatic_messages": []}
    before = two_part_turn._military_view(draft["prompt_facts"], gold)
    changes = {**changed_holdings(draft["briefing"], briefing), **diff_view(before, now, is_drift)}
    left_out: list[str] = []
    if config.PLAN_AHEAD_SHORT_CHANGES:
        changes, left_out = army_changes(changes, before, now, draft["plan"])
    idle = idle_armies(army_plan["orders"], briefing)
    letters = two_part_turn.new_letters(draft["prompt_facts"], facts)
    prompt = two_part_turn.build_army_review_prompt(
        changes, invalid=problems, idle=idle, gold=gold, skipped=skipped, letters=letters, left_out=left_out,
        gold_is_estimate=gold_is_estimate,
    ) if changes or problems or idle or letters else None
    return {"economy": kept, "waiting": waiting, "skipped": skipped, "gold": gold, "army_plan": army_plan,
            "impossible": problems, "prompt": prompt}


def settle_economy_orders(
    plan: dict[str, Any], briefing: dict[str, Any], *, terrain_map: TerrainMap | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], int]:
    """Two-part turn: part 1 orders to send, buildings that wait for leftover gold, skipped ones, gold for armies."""
    orders = two_part_turn.part_orders(plan.get("orders"), economy=True)
    own = briefing.get("our_faction") or {}
    treasury = int(own.get("treasury") or 0)
    limited = {**briefing, "our_faction": {**own, "treasury": int(treasury * config.ECONOMY_GOLD_SHARE)}}
    _, rejected = validate_orders([dict(o) for o in orders], limited, terrain_map=terrain_map)
    kept = _without(orders, [item.get("order") for item in rejected])
    waiting = [
        item["order"] for item in rejected if str(item.get("reason")).startswith("insufficient treasury")
        and item["order"].get("type") in ("construct_building", "repair_building")
    ] if int(own.get("net_income") or 0) > 0 else []
    return kept, waiting, [item for item in rejected if item.get("order") not in waiting], treasury - two_part_turn.spent_gold(kept, briefing)


def _talk_before_turn(
    plan: dict[str, Any], *, faction_key: str, turn: int, chat_dir: Path, history: list[dict[str, Any]],
    state: dict[str, Any], profiles: dict[str, tuple[Path, Path]], settings: dict[str, config.AISettings],
    player_faction_key: str | None, timeout: float, include_leader_profile: bool,
    dropped: threading.Event | None = None,
) -> tuple[dict[str, list[str]], list[dict[str, Any]]]:
    """Send the letters of a draft to other LLM courts and get their answers while other factions still move.

    Returns the sent texts per court and all letters of this exchange, answers included.
    Raises when the draft is `dropped`: after a save reload or a late draft nothing may be written in its name.
    """
    def still_wanted() -> None:
        if dropped is not None and dropped.is_set():
            raise RuntimeError("the draft was dropped")

    sent: dict[str, list[str]] = {}
    known = len(history)
    for message in plan.get("diplomatic_messages") or []:
        recipient, text = (message.get("recipient"), message.get("text")) if isinstance(message, dict) else (None, None)
        if isinstance(recipient, str) and recipient in profiles and isinstance(text, str) and text.strip():
            sent.setdefault(recipient, []).append(text.strip())
    for recipient, texts in sent.items():  # one answer to all letters for the same court
        still_wanted()
        history = [*history, *(diplomatic_chat.send(chat_dir, faction_key, recipient, text, turn=turn, live=True) for text in texts)]
        try:
            reply, *_ = _court_reply(
                recipient, faction_key, profiles[recipient], state, history, player_faction_key=player_faction_key,
                ai_settings=settings[recipient], timeout=timeout, include_leader_profile=include_leader_profile,
            )
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            print(f"[run_turn] {recipient} did not answer {faction_key} before the turn: {exc}", file=sys.stderr)
            continue
        still_wanted()
        if reply:
            history = [*history, diplomatic_chat.send(chat_dir, recipient, faction_key, reply, turn=turn, live=True)]
    return sent, history[known:]


def _read_answers(
    session: TurnSession, plan: dict[str, Any], letters: list[dict[str, Any]], faction_key: str,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]] | None:
    """Let the drafting session read the answers to its letters at once and correct its draft.

    Returns the corrected plan, further letters it wrote and a log entry. None when nobody answered or the AI app
    failed: the answers then count as new letters at the turn start, as if nobody had read them.
    """
    answers = [m for m in letters if m.get("recipient") == faction_key]
    if not answers:
        return None
    prompt, started = two_part_turn.build_answers_prompt(answers), time.monotonic()
    try:
        review = session.plan_prompt(prompt)["plan"]
    except _MODEL_ERRORS as exc:
        print(f"[run_turn] {faction_key}: could not read the answers to its letters yet: {exc}", file=sys.stderr)
        return None
    log = {"prompt": prompt, "answer": review, "seconds": round(time.monotonic() - started, 2),
           "usage": getattr(session, "last_usage", None)}
    old, new = ([m for m in p.get("diplomatic_messages") or [] if isinstance(m, dict)] for p in (plan, review))
    new = [m for m in new if m not in old]
    return {**apply_review(plan, review), "diplomatic_messages": old + new}, new, log


def _draft_view(
    *,
    faction_key: str,
    memory_file: Path,
    state: dict[str, Any],
    prepared_peer: dict[str, Any],
    player_faction_key: str | None,
    terrain_map: TerrainMap | None,
    imperial_mode: str | None,
    chat_dir: Path | None,
    chat_recipients: set[str] | None,
    ready_strategic_plan: tuple[int, str, dict[str, Any]] | None,
    derived_cache: dict[str, Any] | None,
    include_faction_lore: bool,
    directed_movement: bool,
    native_construction: bool,
    native_spend_share: float | None,
    building_shortlist: bool = False,
    incoming_offers: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], Any]:
    """Memory, briefing, prompt view and inbox signature of a faction from a snapshot taken before its hold is ready."""
    memory = load_memory(memory_file, faction_key)
    turn_num_raw = int(state.get("turn") or 0)
    sync_memory_for_turn(memory, turn_num_raw)

    prev_snap = memory.get("_prev_snapshot") if isinstance(memory.get("_prev_snapshot"), dict) else {}
    prev_treasury = prev_snap.get("treasury")
    raw_own_fac = next((f for f in (state.get("factions") or []) if f.get("key") == faction_key), None)
    cached_trade = _last_trade_probe(memory, raw_own_fac) if isinstance(raw_own_fac, dict) else None
    briefing = _build_briefing_from_prepared(
        state,
        faction_key,
        player_faction_key=player_faction_key,
        incoming_offers=incoming_offers,
        prepared_briefing=prepared_peer,
        locked_slots=memory.get("locked_slots"),
        busy_slots=active_busy_slots(memory, turn_num_raw),
        terrain_map=terrain_map,
        imperial_mode_override=imperial_mode,
        derived_cache=derived_cache,
        include_leader_profile=include_faction_lore,
        cached_trade=cached_trade,
    )
    if native_spend_share is None:
        _project_speculative_turn_start_ap(briefing)
    else:
        project_turn_start(briefing, native_spend_share=native_spend_share)
    if isinstance(prev_treasury, (int, float)) and isinstance((briefing.get("our_faction") or {}).get("treasury"), (int, float)):
        briefing["our_faction"]["treasury_change_last_turn"] = int(briefing["our_faction"]["treasury"]) - int(prev_treasury)
    turn_num = int(briefing.get("turn") or 0)
    reconcile_delayed_attacks(memory, state, faction_key)
    memory = record_turn_observations(memory, briefing, turn=turn_num, state=state)
    show_unfinished_orders(memory, briefing)
    apply_ready_strategic_plan(memory, ready_strategic_plan, briefing)
    our_f = briefing.get("our_faction")
    if isinstance(our_f, dict) and not our_f.get("home_region") and memory.get("home_region"):
        our_f["home_region"] = memory["home_region"]
    # Fallback in case raw_own_fac lacked treaty fields populated only inside briefing.
    if isinstance(our_f, dict) and cached_trade is None:
        our_f.pop("verified_trade_partners", None)  # not asked yet; an empty list would say "nobody"

    briefing, _inbox, inbox_sig = attach_chat_context(
        briefing,
        chat_dir=chat_dir,
        faction_key=faction_key,
        player_faction_key=player_faction_key,
        turn_num=turn_num,
        since_court_turn=int(memory.get("last_turn") or 0),
        include_court_chat=bool(chat_recipients),
    )

    eff_mode = resolve_imperial_mode(faction_key, briefing, override_mode=imperial_mode)
    prompt_briefing = shortlist_buildings(briefing) if building_shortlist else briefing
    if eff_mode == "hybrid":
        prompt_briefing = build_hybrid_briefing(prompt_briefing, terrain_map=terrain_map)
    if native_construction:
        prompt_briefing = hand_construction_to_native_ai(prompt_briefing)
    if directed_movement:
        prompt_briefing = {**prompt_briefing, "directed_movement": True,
                           "ongoing_marches": list(current_goals(memory.get("_movement_goals") or {}, briefing).values())}
    return memory, briefing, prompt_briefing, inbox_sig


def check_early_draft(draft_future: Any, *, native_construction: bool, directed_movement: bool, **view: Any) -> dict[str, Any]:
    """plan_ahead "early": check the drafted army orders on the map at the faction's turn start (config.EARLY_ARMY_CHECK).

    Runs in the background while Attila goes through its own start of the turn. Reads only; nothing reaches the game.
    """
    draft = draft_future.result()
    terrain_map = view["terrain_map"]
    memory, briefing, prompt_briefing, _inbox_sig = _draft_view(
        native_construction=native_construction, directed_movement=directed_movement, **view,
    )
    facts = prompt_facts(memory, prompt_briefing)
    settled = settle_early_draft(
        draft, briefing, facts, terrain_map=terrain_map,
        movement_goals=current_goals(memory.get("_movement_goals") or {}, briefing) if directed_movement else None,
        native_construction=native_construction, gold_is_estimate=True,
    )
    started = time.monotonic()
    review: dict[str, Any] = {"keep_draft": True, "orders": []}
    usage, fronts = None, None
    if config.FRONT_AGENTS and settled["prompt"] is not None:
        try:
            fronts = check_fronts(draft, settled, facts, briefing, prompt_briefing)
            review, usage = fronts["review"], fronts["usage"]
        except Exception as exc:  # noqa: BLE001 - the drafting session can still check everything
            print(f"[run_turn] {draft['faction_key']}: front agents failed ({exc}); one check for all armies.", file=sys.stderr)
    if not draft["session"].is_alive:
        raise RuntimeError("the drafting session is closed")
    if fronts is None and settled["prompt"] is not None:
        review = draft["session"].plan_prompt(settled["prompt"])["plan"]
        usage = getattr(draft["session"], "last_usage", None)
    return {"review": review, "usage": usage, "seconds": time.monotonic() - started, "prompt": settled["prompt"],
            "impossible": settled["impossible"], "facts": facts, "briefing": briefing,
            "fronts": fronts["log"] if fronts else None, "note": fronts["note"] if fronts else "",
            "crew": fronts["crew"] if fronts else None, "spare": fronts["spare"] if fronts else []}


def check_fronts(
    draft: dict[str, Any], settled: dict[str, Any], facts: dict[str, Any], briefing: dict[str, Any], prompt_briefing: dict[str, Any],
) -> dict[str, Any]:
    """config.FRONT_AGENTS: one small model call per front that changed, all at the same time."""
    session, gold = draft["session"], settled["gold"]
    if two_part_turn.new_letters(draft["prompt_facts"], facts):
        raise ValueError("a new letter")  # rulers talk live: the drafting session reads it and checks its armies itself
    _facts, ascii_map = _prepare_briefing_for_prompt(prompt_briefing)
    todo, quiet = (front_checks.front_prompts(
        draft["plan"], two_part_turn._military_view(draft["prompt_facts"], gold), two_part_turn._military_view(facts, gold),
        orders=two_part_turn.part_orders(draft["plan"].get("orders"), economy=False), problems=settled["impossible"],
        holdings=changed_holdings(draft["briefing"], briefing), gold=gold, turn=briefing.get("turn"),
        memory=facts.get("your_memory") or {}, ascii_map=ascii_map, rules=facts.get("situational_rules") or [],
        quiet=without_news,
    ) for without_news in (False, True))
    if not todo and not quiet:
        raise ValueError("no army, so no front")
    if not session.is_alive:
        raise RuntimeError("the drafting session is closed")
    helpers = [h for h in session.helpers if h.is_alive]
    helpers += start_front_agents(session, len(todo) - len(helpers))
    session.helpers = helpers
    if not session.is_alive:  # closed while the helpers started: nobody else would close them
        session.close()
        raise RuntimeError("the drafting session is closed")
    replies, usage = ask_front_agents(list(zip(helpers, (prompt for _, prompt in todo))))
    review = front_checks.join_answers(draft["plan"], [(report, r["answer"]) for (report, _), r in zip(todo, replies)])
    # Who answers when something happens on a front later in the turn; `prompt` tells a session that was not asked yet.
    crew = [{"front": report["front"], "session": helper, "prompt": prompt} for helper, (report, prompt) in zip(helpers, todo)]
    crew += [{"front": report["front"], "session": None, "prompt": prompt} for report, prompt in quiet]
    log = [{"armies": [a.get("name") for a in report["armies"]], "reasons": report["reasons"], "prompt": prompt, **reply}
           for (report, prompt), reply in zip(todo, replies)]
    return {"review": review, "usage": usage, "log": log, "crew": crew, "spare": helpers[len(todo):],
            "note": front_checks.drafting_session_note(review, settled["impossible"], settled["skipped"])}


def ask_front_agents(asks: list[tuple[TurnSession, str]]) -> tuple[list[dict[str, Any]], dict[str, int] | None]:
    """All questions at the same time. Returns each answer with its time, and the tokens of all of them together."""
    def ask(item: tuple[TurnSession, str]) -> dict[str, Any]:
        agent, prompt = item
        text = prompt if agent.uses_custom_system_prompt or agent.has_context else f"{agent.system_prompt}\n\n{prompt}"
        started = time.monotonic()
        answer = agent.plan_prompt(text)["plan"]
        return {"answer": answer, "seconds": round(time.monotonic() - started, 2), "usage": agent.last_usage}

    with ThreadPoolExecutor(max_workers=max(1, len(asks)), thread_name_prefix="front") as pool:
        replies = list(pool.map(ask, asks))
    usage: dict[str, int] = {}
    for reply in replies:
        for name, value in (reply["usage"] or {}).items():
            if isinstance(value, (int, float)):
                usage[name] = usage.get(name, 0) + value
    return replies, usage or None


def front_followup(checked: dict[str, Any], delta: dict[str, Any], session: TurnSession, *, step: int, max_steps: int) -> dict[str, Any] | None:
    """config.FRONT_FOLLOWUPS: the agents of the fronts where something happened decide what to do next.

    An agent that corrected its front at turn start answers in the same conversation. None when no front is concerned.
    """
    crew = checked["crew"]
    parts = front_checks.split_followup(delta, [member["front"] for member in crew])
    if not parts:
        return None
    asks, log = [], []
    for index, part in parts:
        member = crew[index]
        first_message = ""
        if member["session"] is None or not member["session"].is_alive:
            checked["spare"] = [s for s in checked["spare"] if s.is_alive]
            if not checked["spare"]:
                checked["spare"] = start_front_agents(session, 1)
                session.helpers += checked["spare"]
            member["session"], first_message = checked["spare"].pop(), member["prompt"]
        prompt = front_checks.build_front_followup(part, step=step, max_steps=max_steps, first_message=first_message)
        asks.append((member["session"], prompt))
        log.append({"armies": sorted(member["front"]["cqis"]), "reasons": part["triggers"], "prompt": prompt})
    replies, usage = ask_front_agents(asks)
    answers = [({"front": crew[index]["front"]}, reply["answer"]) for (index, _), reply in zip(parts, replies)]
    joined = front_checks.join_answers({}, answers)
    notes = " ".join(str(reply["answer"].get("note") or "").strip() for reply in replies).strip()
    return {
        "plan": {"orders": joined["orders"], "thought_summary": notes,
                 **({"memory_update": {"turn_note": notes}} if notes else {})},
        "usage": usage, "log": [{**row, **reply} for row, reply in zip(log, replies)],
    }


def start_front_agents(session: TurnSession, count: int) -> list[TurnSession]:
    """Sessions with the short front rules. Starting the app costs time but no tokens."""
    timeout = min(session.timeout, config.provider_timeout(session.agent, config.FRONT_AGENT_TIMEOUT_S))
    agents = [TurnSession(
        agent=session.agent, model=session.model, thinking=session.thinking, timeout=timeout, steps_budget=1,
        system_prompt=front_checks.build_front_system_prompt(),
    ) for _ in range(max(0, count))]
    for agent in agents:
        agent.prestart()
    return agents


def settle_early_check(
    checked: dict[str, Any], settled: dict[str, Any], facts: dict[str, Any], briefing: dict[str, Any],
) -> dict[str, Any]:
    """Compare the map of an early army check with the map the orders are really given on.

    Returns the corrected army plan, everything that changed, and a short prompt when some of it matters for army orders.
    """
    review = {**checked["review"], "orders": two_part_turn.part_orders(checked["review"].get("orders"), economy=False)}
    told = [p.get("order") for p in checked["impossible"]]
    now_impossible = [p.get("order") for p in settled["impossible"]]
    # Orders the model was told are dropped stay dropped, also when they are possible after all.
    army_plan = {**settled["army_plan"], "orders": _without(settled["army_plan"]["orders"], _without(told, now_impossible))}
    # Orders the model corrected or cancelled in its check need no second look.
    fresh = [p for p in settled["impossible"] if p.get("order") not in told]
    still_wanted = apply_review({**army_plan, "orders": [p["order"] for p in fresh]}, review)["orders"]
    problems = [p for p in fresh if p["order"] in still_wanted and p["order"] not in review["orders"]]
    before = two_part_turn._military_view(checked["facts"], settled["gold"])
    now = two_part_turn._military_view(facts, settled["gold"])
    changes = {**changed_holdings(checked["briefing"], briefing), **diff_view(before, now, is_drift)}
    corrected = apply_review(army_plan, review)
    important, _left_out = army_changes(changes, before, now, corrected)
    important = urgent_changes(important)
    letters = two_part_turn.new_letters(checked["facts"], facts)
    prompt = (checked.get("note") or "") + two_part_turn.build_late_changes_prompt(
        important, invalid=problems, gold=settled["gold"], letters=letters,
    ) if important or problems or letters else None
    return {"army_plan": army_plan, "corrected": corrected, "changes": changes, "impossible": problems, "prompt": prompt}


def speculative_plan_step1(
    *,
    faction_key: str,
    ai_settings: config.AISettings,
    prompt_file: Path,
    memory_file: Path,
    state: dict[str, Any],
    prepared_peer: dict[str, Any],
    player_faction_key: str | None,
    terrain_map: TerrainMap | None,
    imperial_mode: str | None,
    timeout: float,
    steps_budget: int,
    session_timeout_s: float | None,
    debug_reasons: bool | None,
    chat_dir: Path | None = None,
    chat_recipients: set[str] | None = None,
    ready_strategic_plan: tuple[int, str, dict[str, Any]] | None = None,
    live_chat: bool = False,
    derived_cache: dict[str, Any] | None = None,
    include_faction_lore: bool = config.INCLUDE_FACTION_LORE,
    game_root: Path | None = None,
    building_shortlist: bool = False,
    directed_movement: bool = False,
    native_construction: bool = False,
    native_spend_share: float | None = None,
    economy_only: bool = False,
    court_profiles: dict[str, tuple[Path, Path]] | None = None,
    court_settings: dict[str, config.AISettings] | None = None,
    early_draft: bool = False,
    incoming_offers: list[dict[str, Any]] | None = None,
    dropped: threading.Event | None = None,
    rolling_prev_session: Any | None = None,
    faction_count: int = 1,
) -> dict[str, Any]:
    """Run read-only Step-1 planning in parallel for a queued peer faction on the current turn.

    `economy_only`: plan part 1 of a two-part turn (two_part_turn.py), including letters to `court_profiles`.
    `early_draft`: draft the whole turn; letters to `court_profiles` are sent and answered in the background.
    `incoming_offers`: offers that came during the faction's last turn, when it could only change its armies.
    `dropped`: set when nobody will use this draft any more, so that it stops writing letters.

    `native_spend_share` (plan_ahead.py): share of the treasury Attila's own AI usually spends before our hold.
    """
    personality = _load_personality_text(
        prompt_file,
        faction_key,
        include_faction_lore=include_faction_lore,
        game_root=game_root,
        campaign_folder=str(state.get("campaign_name") or "main_attila"),
    )
    memory, briefing, prompt_briefing, inbox_sig = _draft_view(
        faction_key=faction_key, memory_file=memory_file, state=state, prepared_peer=prepared_peer,
        player_faction_key=player_faction_key, terrain_map=terrain_map, imperial_mode=imperial_mode, chat_dir=chat_dir,
        chat_recipients=chat_recipients, ready_strategic_plan=ready_strategic_plan, derived_cache=derived_cache,
        include_faction_lore=include_faction_lore, directed_movement=directed_movement,
        native_construction=native_construction, native_spend_share=native_spend_share,
        building_shortlist=building_shortlist, incoming_offers=incoming_offers,
    )
    turn_num = int(briefing.get("turn") or 0)
    eff_ai = ai_settings
    if faction_key not in config.FACTION_AI and bool((briefing.get("our_faction") or {}).get("at_war_with")):
        eff_ai = _resolve_ai_override(
            ai_settings,
            model_override=config.WAR_MODEL,
            thinking_override=config.WAR_THINKING,
            only_when_matching=ai_settings,
        )

    recipients = set(chat_recipients or ())
    turn_system_prompt = build_turn_system_prompt(
        personality,
        debug_reasons=debug_reasons,
        directed_movement=directed_movement,
        split_tactical=bool(prompt_briefing.get("split_tactical_mode")),
        native_construction=native_construction,
    )
    part_one: two_part_turn.TurnFacts | None = None
    if economy_only:
        part_one = two_part_turn.turn_facts(memory, prompt_briefing, recipients)
        turn_system_prompt = two_part_turn.build_system_prompt(personality, max_steps=steps_budget)
        steps_budget += 1
    fp = compute_turn_invalidation_fingerprint(
        briefing,
        incoming_offers=None,
        inbox_sig=inbox_sig,
        strategic_plan=memory.get("strategic_plan"),
    )
    prev_roll = getattr(rolling_prev_session, "_rolling_state", None) if rolling_prev_session is not None else None
    reusing_rolling = (
        not economy_only
        and rolling_session.can_reuse(
            prev_roll,
            agent=eff_ai.agent,
            model=eff_ai.model,
            thinking=eff_ai.thinking,
            system_prompt=turn_system_prompt,
            turn_num=turn_num,
            faction_count=faction_count,
        )
    )
    if reusing_rolling:
        session = rolling_prev_session
        diff_briefing, rolling_stats = rolling_session.apply_rolling_diff(prompt_briefing, prev_roll)
    else:
        if rolling_prev_session is not None:
            try:
                rolling_prev_session.close()
            except Exception:  # noqa: BLE001
                pass
        session = TurnSession(
            **asdict(eff_ai),
            timeout=timeout,
            steps_budget=steps_budget,
            session_timeout_s=session_timeout_s,
            reuse_context=not (live_chat and eff_ai.agent == "agy" and session_timeout_s is None),
            system_prompt=turn_system_prompt,
            workdir_key=faction_key,
        )
        diff_briefing, rolling_stats = prompt_briefing, None

    def _build_draft_prompt(target_briefing: dict[str, Any], *, is_continuation: bool) -> str:
        text = (
            build_turn_user_prompt(
                memory,
                target_briefing,
                debug_reasons=debug_reasons,
                chat_recipients=recipients,
            )
            if (is_continuation or getattr(session, "uses_custom_system_prompt", False))
            else build_turn_prompt(
                personality,
                memory,
                target_briefing,
                debug_reasons=debug_reasons,
                chat_recipients=recipients,
            )
        )
        if is_continuation and prev_roll is not None:
            text = rolling_session.rolling_continuation_header(turn_num, prev_note=prev_roll.prev_note) + text
        if early_draft:
            text = f"{text}\n\n{two_part_turn.EARLY_DRAFT_NOTE}"
        return text

    initial_prompt = _build_draft_prompt(diff_briefing, is_continuation=reusing_rolling)
    if part_one is not None:
        treasury = int((briefing.get("our_faction") or {}).get("treasury") or 0)
        initial_prompt = two_part_turn.build_economy_prompt(
            part_one, gold=int(treasury * config.ECONOMY_GOLD_SHARE), gold_share=config.ECONOMY_GOLD_SHARE,
        )
        if not getattr(session, "uses_custom_system_prompt", False):
            initial_prompt = f"{turn_system_prompt}\n\n{initial_prompt}"
    t0 = time.monotonic()
    letters: dict[str, list[str]] = {}
    letters_read: list[dict[str, Any]] = []  # letters of this draft that its session knows, answers included
    answers_log: list[dict[str, Any]] = []
    try:
        try:
            parsed_out = session.plan_prompt(initial_prompt)
        except Exception:
            if not reusing_rolling:
                raise
            # Rolling session failed mid-window: cleanly fall back to a fresh session with the full prompt.
            session.close()
            reusing_rolling = False
            rolling_stats = None
            session = TurnSession(
                **asdict(eff_ai),
                timeout=timeout,
                steps_budget=steps_budget,
                session_timeout_s=session_timeout_s,
                reuse_context=not (live_chat and eff_ai.agent == "agy" and session_timeout_s is None),
                system_prompt=turn_system_prompt,
                workdir_key=faction_key,
            )
            initial_prompt = _build_draft_prompt(prompt_briefing, is_continuation=False)
            parsed_out = session.plan_prompt(initial_prompt)
        plan = parsed_out["plan"]
        elapsed = time.monotonic() - t0
        usage = getattr(session, "last_usage", None)
        if (part_one is not None or early_draft) and chat_dir is not None and court_profiles:
            unsent = plan
            for _round in range(config.MAX_COURT_ROUNDS):
                sent, exchange = _talk_before_turn(
                    unsent, faction_key=faction_key, turn=turn_num, chat_dir=chat_dir,
                    history=[*(briefing.get("diplomatic_court_chat") or []), *letters_read], state=state,
                    profiles=court_profiles, settings=court_settings or {}, player_faction_key=player_faction_key,
                    timeout=timeout, include_leader_profile=include_faction_lore, dropped=dropped,
                )
                for court, texts in sent.items():
                    letters.setdefault(court, []).extend(texts)
                read = _read_answers(session, plan, exchange, faction_key) if early_draft else None
                if read is None:
                    letters_read += [m for m in exchange if m.get("sender") == faction_key]
                    break
                plan, new_letters, log = read
                letters_read += exchange
                answers_log.append(log)
                unsent = {"diplomatic_messages": new_letters}
        if early_draft and config.EARLY_ARMY_CHECK and config.FRONT_AGENTS and session.uses_native_session:
            session.helpers = start_front_agents(session, front_checks.MAX_AGENTS)
    except Exception:
        session.close()
        raise
    return {
        "part_one": part_one,
        "system_prompt": turn_system_prompt,
        "letters": letters,
        "talk_seconds": round(time.monotonic() - t0 - elapsed, 2),
        "answers_read": answers_log,
        "faction_key": faction_key,
        "turn": turn_num,
        "fingerprint": fp,
        "inbox_sig": inbox_sig,
        "strategic_plan": memory.get("strategic_plan"),
        "briefing": briefing,
        "initial_prompt": initial_prompt,
        "shown": rolling_session.capture_snapshot(prompt_briefing),
        "prompt_facts": prompt_facts(memory, {
            **prompt_briefing, "diplomatic_court_chat": [*(prompt_briefing.get("diplomatic_court_chat") or []), *letters_read],
        } if letters_read else prompt_briefing),
        "plan": plan,
        "session": session,
        "seconds": elapsed,
        "usage": usage,
        "rolling_reused": reusing_rolling,
        "rolling_stats": rolling_stats,
    }


def plan_turn_preparation(
    *, faction_key: str, ai_settings: config.AISettings, prompt_file: Path, memory_file: Path,
    state: dict, prepared_peer: dict, timeout: float, native_construction: bool = False,
) -> dict:
    """Plan from the peer snapshot without publishing any writer command."""
    memory = load_memory(memory_file, faction_key)
    turn = int(state["turn"])
    sync_memory_for_turn(memory, turn)
    briefing = _build_briefing_from_prepared(
        state, faction_key, player_faction_key=state.get("player_faction"), incoming_offers=None,
        prepared_briefing=prepared_peer, locked_slots=memory.get("locked_slots"),
        busy_slots=active_busy_slots(memory, turn), include_leader_profile=False,
    )
    prompt = build_preparation_prompt(prompt_file.read_text(encoding="utf-8"), memory, briefing,
                                      native_construction=native_construction)
    started = time.monotonic()
    with TurnSession(**asdict(ai_settings), timeout=timeout, steps_budget=1) as session:
        plan = session.plan_prompt(prompt)["plan"]
        usage = session.last_usage
    return {"plan": plan, "prompt": prompt, "seconds": time.monotonic() - started, "usage": usage}


def _confirmed_writer_effect(action: dict[str, Any]) -> bool:
    before = action.get("before") or {}
    after = action.get("after") or {}
    action_type = action.get("type")
    if action_type == "instantly_dismantle_building":
        returned = action.get("return_value")
        before_key = (before.get("slot") or {}).get("building_key")
        after_key = (after.get("slot") or {}).get("building_key")
        downgraded = (
            bool(before_key and after_key and after_key != before_key)
            or (isinstance(returned, dict) and returned.get("downgraded") is True)
        )
        return (
            (after.get("slot") or {}).get("has_building") is False
            or (isinstance(returned, dict) and returned.get("has_building") is False)
            or downgraded
        )
    if action_type in ("force_declare_war", "force_make_peace"):
        return (after.get("faction") or {}).get("at_war_with_target") is (action_type == "force_declare_war")
    return False


def _extract_immediate_results(acks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for ack in acks:
        if ack.get("status") not in ("executed", "partial_error", "error"):
            continue
        for act in ack.get("actions") or []:
            confirmed = _confirmed_writer_effect(act)
            ok_val = True if (confirmed and act.get("type") == "instantly_dismantle_building") else act.get("ok")
            results.append(
                {
                    "type": act.get("type"),
                    "ok": ok_val,
                    "message": anonymize_order_receipt(act.get("message")),
                    **({"confirmed": True} if confirmed else {}),
                    "slot_name": (
                        (act.get("after") or {}).get("slot") or (act.get("before") or {}).get("slot") or {}
                    ).get("slot_name"),
                }
            )
    return results


def _order_receipt_summary(
    results: list[dict[str, Any]],
    rejected_orders: list[dict[str, Any]] = (),
    combat_updates: list[dict[str, Any]] = (),
) -> str:
    """Summarize observed results, dispatches, and orders stopped before dispatch."""
    summaries = []
    for action, label, success in (
        ("recruit_unit", "Recruitment", "queued"),
        ("construct_building", "Construction", "started"),
        ("repair_building", "Repairs", "started"),
    ):
        attempts = [result for result in results if result.get("type") == action]
        failures = [result for result in attempts if result.get("ok") is False]
        confirmed = sum(result.get("ok") is True for result in attempts)
        if not failures:
            if confirmed:
                summaries.append(f"{label} results — {confirmed} {success}.")
            continue
        skipped = sum(str(result.get("message") or "").startswith("Skipped ") for result in failures)
        counts = [f"{confirmed} {success}"]
        if skipped or action == "recruit_unit":
            counts.append(f"{skipped} skipped")
        counts.append(f"{len(failures) - skipped} rejected by Attila")
        failed_slots = list(dict.fromkeys(result["slot_name"] for result in failures if result.get("slot_name")))
        locations = f" (affected slots: {', '.join(failed_slots)})" if failed_slots else ""
        summaries.append(f"{label} results — {', '.join(counts)}{locations}.")
    if rejected_orders:
        labels = dict.fromkeys(
            str((item["order"] if isinstance(item.get("order"), dict) else {}).get("type") or "invalid order")
            for item in rejected_orders
        )
        summaries.append(f"Validation blocked {len(rejected_orders)} ({', '.join(list(labels)[:5])}).")

    other_failures = dict.fromkeys(
        str(result.get("type") or "unknown")
        for result in results
        if result.get("ok") is False and result.get("type") not in ("recruit_unit", "construct_building", "repair_building")
    )
    if other_failures:
        summaries.append(f"Writer reported failure for {', '.join(list(other_failures)[:5])}.")

    confirmed = dict.fromkeys(
        str(result["type"]) for result in results if result.get("ok") is True and result.get("confirmed") is True
    )
    if confirmed:
        summaries.append(f"Verified in writer state for {', '.join(confirmed)}.")

    dispatched = dict.fromkeys(
        str(result["type"]) for result in results
        if result.get("ok") is True and result.get("confirmed") is not True
        and result.get("type") in (
            "move_to", "attack", "force_declare_war", "force_make_peace",
            "faction_offers_peace_to_other_faction", "instantly_dismantle_building",
        )
    )
    if dispatched:
        summaries.append(f"Dispatch acknowledgments for {', '.join(dispatched)}. Check game state for outcomes.")

    for fact in combat_updates[-3:]:
        target = fact.get("target") or fact.get("target_region") or fact.get("target_cqi") or "target"
        if fact.get("captured"):
            summaries.append(f"Ownership confirmed at {target}.")
        if fact.get("battle_result") == "target_retreated":
            summaries.append(f"{target} retreated without a battle.")
        elif fact.get("battle_result") not in (None, "unconfirmed"):
            summaries.append(f"Battle at {target} recorded as {fact['battle_result']}.")
    return " ".join(summaries)


def _collect_build_outcomes(
    acks: list[dict[str, Any]],
    valid_orders: list[dict[str, Any]],
    own_reg_map: dict[str, dict[str, Any]],
    existing_busy_slots: set[str] | None = None,
    engine_buildables: dict[str, list[str]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, str], set[str]]:
    """Inspect construct_building acks for succeeded/failed builds, locked empty slots, and busy/prereq-rejected slots."""
    build_orders = [o for o in valid_orders if o.get("type") == "construct_building"]
    by_slot = {(o.get("region_key"), o.get("slot_index")): o for o in build_orders}

    succeeded: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    new_locked_slots: dict[str, str] = {}
    new_busy_slots: set[str] = set()
    build_idx = 0

    for ack in acks:
        if ack.get("status") not in ("executed", "partial_error", "error"):
            continue
        for act in ack.get("actions") or []:
            if act.get("type") != "construct_building":
                continue
            slot_after = (act.get("after") or {}).get("slot") or (act.get("before") or {}).get("slot") or {}
            reg_key = slot_after.get("region_key")
            sidx = slot_after.get("slot_index")
            slot_name = slot_after.get("slot_name")
            matched_order = by_slot.get((reg_key, sidx))
            if matched_order is None and build_idx < len(build_orders):
                matched_order = build_orders[build_idx]
            build_idx += 1

            entry = {
                "region_key": reg_key or (matched_order or {}).get("region_key"),
                "slot_index": sidx if sidx is not None else (matched_order or {}).get("slot_index"),
                "slot_name": slot_name or (matched_order or {}).get("slot_name"),
                "building_key": (matched_order or {}).get("building_key"),
                "cost": int((matched_order or {}).get("cost") or 0),
                "message": act.get("message"),
            }
            if act.get("ok") is True:
                succeeded.append(entry)
                eff_slot = entry["slot_name"] or (f"{entry['region_key']}:{entry['slot_index']}" if entry["region_key"] and entry["slot_index"] is not None else None)
                if eff_slot:
                    new_busy_slots.add(str(eff_slot))
                if entry["region_key"] and entry["building_key"]:
                    new_busy_slots.add(f"{entry['region_key']}:{entry['building_key']}")
            else:
                failed.append(entry)
                msg_low = str(act.get("message") or "").lower()
                eff_slot = entry["slot_name"] or (f"{entry['region_key']}:{entry['slot_index']}" if entry["region_key"] and entry["slot_index"] is not None else None)
                is_under_construction = "already under construction" in msg_low
                was_listed_by_engine = (
                    isinstance(engine_buildables, dict)
                    and entry["building_key"] in (engine_buildables.get(eff_slot) or [])
                )
                if eff_slot and is_under_construction:
                    new_busy_slots.add(str(eff_slot))
                elif (
                    slot_name and entry["region_key"] and slot_after.get("has_building") is False
                    and not was_listed_by_engine
                ):
                    reg_slots = (own_reg_map.get(entry["region_key"]) or {}).get("slots") or []
                    prim_bkey = next(
                        (sl.get("building_key") for sl in reg_slots if isinstance(sl, dict) and sl.get("slot_index") == 0),
                        reg_slots[0].get("building_key") if reg_slots else None,
                    )
                    if prim_bkey:
                        new_locked_slots[slot_name] = prim_bkey
                if (not is_under_construction) and entry["region_key"] and entry["building_key"]:
                    bkey = str(entry["building_key"])
                    # Scope failures to this specific region+building only; never escalate to a faction-wide ban.
                    new_busy_slots.add(f"{entry['region_key']}:{bkey}")

    return succeeded, failed, new_locked_slots, new_busy_slots


def _collect_deal_outcomes(
    acks: list[dict[str, Any]],
    valid_orders: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Extract per-deal outcome records from state_writer acks for declined_deals tracking."""
    deal_orders = [
        o for o in valid_orders
        if o.get("type") == "propose_deal" or (o.get("type") == "offer_peace" and not o.get("is_human_target"))
    ]
    outcomes: list[dict[str, Any]] = []
    idx = 0
    for ack in acks:
        if ack.get("status") not in ("executed", "partial_error", "error"):
            continue
        for act in ack.get("actions") or []:
            if act.get("type") != "propose_deal":
                continue
            rv = act.get("return_value") if isinstance(act.get("return_value"), dict) else {}
            matched = deal_orders[idx] if idx < len(deal_orders) else {}
            idx += 1
            tgt = rv.get("target_faction_key") or matched.get("target_faction_key")
            raw_acts = rv.get("actions")
            if isinstance(raw_acts, str):
                acts = [s.strip() for s in raw_acts.split(",") if s.strip()]
            elif matched.get("type") == "offer_peace":
                acts = ["peace"]
            else:
                acts = list(matched.get("actions") or [])
            msg = str(act.get("message") or "").lower()
            dispatched_to_human = act.get("ok") is True and (
                "dispatched_to_human" in msg or (bool(matched.get("is_human_target")) and "accepted=" not in msg)
            )
            unavailable_blocked = act.get("ok") is not True and "unavailable or blocked" in msg
            rejected_by_target = act.get("ok") is not True and "accepted=false" in msg
            outcomes.append(
                {
                    "target": tgt,
                    "actions": acts,
                    "offer_gold": int(rv.get("offer_gold") if rv.get("offer_gold") is not None else (matched.get("offer_gold") or 0)),
                    "demand_gold": int(rv.get("demand_gold") if rv.get("demand_gold") is not None else (matched.get("demand_gold") or 0)),
                    "accepted": act.get("ok") is True and "accepted=true" in msg,
                    "rejected_by_target": rejected_by_target,
                    "unavailable": unavailable_blocked,
                    "dispatched_to_human": dispatched_to_human,
                    **({"auto_fallback": True} if matched.get("auto_fallback") else {}),
                }
            )
    return outcomes


def _auto_peace_fallback_orders(
    step_deals: list[dict[str, Any]],
    step_acks: list[dict[str, Any]],
    step_valid: list[dict[str, Any]],
    briefing: dict[str, Any],
    memory: dict[str, Any],
    turn_num: int,
    already_tried: set[str],
) -> list[dict[str, Any]]:
    """Paid peace offers to send automatically after free peace offers were refused (no model call)."""
    gold = int(config.AUTO_PEACE_FALLBACK_GOLD or 0)
    if gold <= 0:
        return []
    treasury: int | None = None
    for ack in step_acks:
        t = ((ack.get("after") or {}).get("faction") or {}).get("treasury")
        if isinstance(t, int) and not isinstance(t, bool):
            treasury = t
    if treasury is None:
        t = (briefing.get("our_faction") or {}).get("treasury")
        treasury = int(t) if isinstance(t, (int, float)) else 0
    paid_targets = {
        str(o.get("target_faction_key"))
        for o in step_valid
        if o.get("type") == "propose_deal" and int(o.get("offer_gold") or 0) > 0
    }
    declined = memory.get("declined_deals") or {}
    orders: list[dict[str, Any]] = []
    for d in step_deals:
        tgt = str(d.get("target") or "")
        if (
            not tgt
            or not d.get("rejected_by_target")
            or [str(a) for a in (d.get("actions") or [])] != ["peace"]
            or int(d.get("offer_gold") or 0) or int(d.get("demand_gold") or 0)
            or tgt in already_tried or tgt in paid_targets
        ):
            continue
        recently_refused_paid = any(
            str(key).startswith(f"{tgt}:")
            and "peace" in str(key).split(":", 1)[1].split(",")
            and isinstance(rec, dict)
            and int(rec.get("max_gold") or 0) >= gold
            and turn_num - int(rec.get("last_turn") or 0) < int(config.AUTO_PEACE_FALLBACK_COOLDOWN_TURNS)
            for key, rec in declined.items()
        )  # any action order (peace,payments / payments,peace / peace with gold)
        if recently_refused_paid:
            continue
        if len(already_tried) >= int(config.AUTO_PEACE_FALLBACK_MAX_PER_TURN):
            break
        if treasury - gold < int(config.AUTO_PEACE_FALLBACK_RESERVE):
            break
        treasury -= gold
        already_tried.add(tgt)
        orders.append({
            "type": "propose_deal", "target_faction_key": tgt, "actions": ["peace", "payments"],
            "offer_gold": gold, "demand_gold": 0, "auto_fallback": True,
            "reason": f"automatic fallback after a free peace offer was refused ({gold} gold)",
        })
    return orders


def _followup_buildables(
    prepared_briefing: dict[str, Any] | None,
    executed_dismantles: list[tuple[str, int]] | None = None,
) -> dict[str, Any]:
    """Return the turn-start engine build lists that still hold for a same-turn follow-up step.

    Started, refused and busy slots are filtered separately through ``busy_slots``. A region with a
    dismantled slot is dropped: its probed list describes the old building, not the emptied slot.
    """
    if not isinstance(prepared_briefing, dict):
        return {}
    dismantled_regions = {str(region_key) for region_key, _ in (executed_dismantles or ())}
    kept: dict[str, Any] = {}
    for field in ("buildable_by_slot", "buildable_cost_by_slot", "unbuilt_locked_slots"):
        raw = prepared_briefing.get(field)
        if not isinstance(raw, dict):
            continue
        entries = {
            str(slot): value for slot, value in raw.items()
            if str(slot).rsplit(":", 1)[0] not in dismantled_regions
        }
        if entries:
            kept[field] = entries
    return kept


def _prepare_offline_retry_briefing(
    state: dict[str, Any],
    faction_key: str,
    *,
    player_faction_key: str | None,
    locked_slots: dict[str, str],
    busy_slots: set[str] | None = None,
    succeeded_builds: list[dict[str, Any]],
    failed_builds: list[dict[str, Any]],
    executed_repairs: list[tuple[str, int]],
    executed_dismantles: list[tuple[str, int]] | None = None,
    buildable_meta: dict[str, Any] | None = None,
    engine_buildables: dict[str, Any] | None = None,
    treasury_delta: int = 0,
    include_leader_profile: bool = True,
) -> dict[str, Any]:
    """Rebuild offline briefing with locked/failed/succeeded slots removed and updated treasury."""
    eff_state = state
    dismantled_set = set(executed_dismantles or ())
    if dismantled_set and isinstance(state.get("regions"), list):
        dismantled_rkeys = {rk for rk, _ in dismantled_set}
        new_regs = []
        for reg in state["regions"]:
            if isinstance(reg, dict) and reg.get("key") in dismantled_rkeys and isinstance(reg.get("slots"), list):
                rk = str(reg["key"])
                new_slots = []
                for idx_s, sl in enumerate(reg["slots"]):
                    if isinstance(sl, dict) and (rk, idx_s) in dismantled_set:
                        sl_copy = dict(sl)
                        sl_copy["has_building"] = False
                        sl_copy["building"] = None
                        new_slots.append(sl_copy)
                    else:
                        new_slots.append(sl)
                reg_copy = dict(reg)
                reg_copy["slots"] = new_slots
                new_regs.append(reg_copy)
            else:
                new_regs.append(reg)
        eff_state = {**state, "regions": new_regs}
    engine_buildables = engine_buildables or {}
    buildable_by_slot = {
        slot: [str(key) for key in keys if key] if isinstance(keys, list) else []
        for slot, keys in (engine_buildables.get("buildable_by_slot") or {}).items()
        if isinstance(keys, (list, dict))
    }
    unbuilt_locked = {slot for slot, locked in (engine_buildables.get("unbuilt_locked_slots") or {}).items() if locked}
    retry_briefing = build_briefing(
        eff_state,
        faction_key,
        player_faction_key=player_faction_key,
        locked_slots=locked_slots,
        busy_slots=busy_slots,
        unbuilt_locked_slots=unbuilt_locked or None,
        buildable_by_slot=buildable_by_slot or None,
        buildable_cost_by_slot=engine_buildables.get("buildable_cost_by_slot"),
        buildable_meta=buildable_meta,
        include_leader_profile=include_leader_profile,
    )
    spent = sum(int(b.get("cost") or 0) for b in succeeded_builds)
    our = retry_briefing.get("our_faction") or {}
    remaining_treasury = max(0, int(our.get("treasury") or 0) - spent + treasury_delta)
    our["treasury"] = remaining_treasury

    done_slots = {(b.get("region_key"), b.get("slot_index")) for b in succeeded_builds}
    failed_opts = {(b.get("region_key"), b.get("slot_index"), b.get("building_key")) for b in failed_builds}
    done_repairs = set(executed_repairs)

    for reg in our.get("regions") or []:
        rkey = reg.get("key")
        reg["build_options"] = [
            opt
            for opt in (reg.get("build_options") or [])
            if (rkey, opt.get("slot_index")) not in done_slots
            and (rkey, opt.get("slot_index"), opt.get("building_key")) not in failed_opts
            and int(opt.get("cost") or 0) <= remaining_treasury
        ]
        if reg.get("repair_options"):
            rem_repairs = [
                opt
                for opt in reg["repair_options"]
                if (rkey, opt.get("slot_index")) not in done_repairs
                and int(opt.get("estimated_cost") or 0) <= remaining_treasury
            ]
            if rem_repairs:
                reg["repair_options"] = rem_repairs
            else:
                reg.pop("repair_options", None)

    return retry_briefing


def _collect_repair_outcomes(
    acks: list[dict[str, Any]],
    valid_orders: list[dict[str, Any]],
) -> tuple[list[tuple[str, int]], list[dict[str, Any]]]:
    repair_orders = [o for o in valid_orders if o.get("type") == "repair_building"]
    succeeded: list[tuple[str, int]] = []
    failed: list[dict[str, Any]] = []
    idx = 0
    for ack in acks:
        if ack.get("status") not in ("executed", "partial_error", "error"):
            continue
        for act in ack.get("actions") or []:
            if act.get("type") != "repair_building":
                continue
            matched = repair_orders[idx] if idx < len(repair_orders) else {}
            idx += 1
            rkey = str(matched.get("region_key") or "")
            sidx = matched.get("slot_index")
            if act.get("ok") is True and rkey and isinstance(sidx, int):
                succeeded.append((rkey, sidx))
            else:
                failed.append(
                    {
                        "region_key": rkey,
                        "slot_index": sidx,
                        "building_key": matched.get("building_key"),
                        "message": act.get("message"),
                    }
                )
    return succeeded, failed


def _collect_dismantle_outcomes(
    acks: list[dict[str, Any]],
    valid_orders: list[dict[str, Any]],
) -> list[tuple[str, int]]:
    dismantle_orders = [o for o in valid_orders if o.get("type") == "dismantle_building"]
    succeeded: list[tuple[str, int]] = []
    idx = 0
    for ack in acks:
        if ack.get("status") not in ("executed", "partial_error", "error"):
            continue
        for act in ack.get("actions") or []:
            if act.get("type") != "instantly_dismantle_building":
                continue
            matched = dismantle_orders[idx] if idx < len(dismantle_orders) else {}
            idx += 1
            rkey = str(matched.get("region_key") or "")
            sidx = matched.get("slot_index")
            if _confirmed_writer_effect(act) and rkey and isinstance(sidx, int):
                succeeded.append((rkey, sidx))
    return succeeded


def _probe_trade_partners(
    state: dict[str, Any], own: dict[str, Any], timing: TurnTiming | None, step: int | None,
) -> tuple[list[str], str]:
    """Read outgoing trade eligibility via native read-only CanTrade (zero UI negotiation flash)."""
    from .executor import sw_write

    faction_key = own["key"]
    excluded = {*(own.get("at_war_with") or []), *(own.get("trading_with") or []), faction_key, "rebels"}
    candidates = sorted(
        f["key"] for f in state.get("factions") or []
        if f.get("key") and f["key"] not in excluded and f.get("regions")
    ) if own.get("regions") else []
    if not candidates:
        return [], "no_candidates"
    with (timing.measure("trade_eligibility_probe", step=step) if timing else contextlib.nullcontext({})) as span:
        span.update(candidates=len(candidates), candidate_factions=candidates, eligibility="unknown")
        if state.get("is_player_turn") is True:
            span["status"] = "outside_ai_turn"
            return [], "unknown"
        actions = [
            {
                "type": "query_treaty",
                "faction_key": faction_key,
                "target_faction_key": "all",
            }
        ]
        command = sw_write.build_command(actions, turn_phase="immediate", faction_key=faction_key,
                                         lite_snap=True, skip_before=True)
        span.update(command_id=command["command_id"], turn_phase=command["turn_phase"])
        try:
            sw_write.write_command(command)
            result = sw_write.wait_for_result(command["command_id"], timeout_s=10.0)
        except (OSError, RuntimeError, TimeoutError, ValueError) as exc:
            span.update(status="probe_failed", error=str(exc))
            return [], "unknown"
        span["result_compacted"] = sw_write.compact_last_result(command["command_id"])
        after = result.get("after") or {}
        span.update(observed_turn=after.get("turn_number"), observed_faction=after.get("active_faction"),
                    observed_phase=after.get("active_phase"))
        if (after.get("turn_number") != state.get("turn") or after.get("active_faction") != faction_key
                or after.get("is_player_turn") is True or (after.get("pending_battle") or {}).get("is_active") is True):
            span["status"] = "turn_context_changed"
            return [], "unknown"
        verified: list[str] = []
        checked: set[str] = set()
        candidate_set = set(candidates)
        for action in result.get("actions") or []:
            if not action.get("ok"):
                continue
            reply = action.get("return_value")
            if isinstance(reply, str):
                try:
                    reply = json.loads(reply)
                except Exception:
                    reply = None
            if not isinstance(reply, dict):
                continue
            if isinstance(reply.get("can_trade"), list):
                checked.update(candidate_set)
                for partner in reply["can_trade"]:
                    if isinstance(partner, str) and partner in candidate_set:
                        verified.append(partner)
                continue
            if isinstance(reply.get("checked"), list) and isinstance(reply.get("available"), list):
                for partner in reply["checked"]:
                    if isinstance(partner, str) and partner in candidate_set:
                        checked.add(partner)
                for partner in reply["available"]:
                    if isinstance(partner, str) and partner in candidate_set:
                        verified.append(partner)
                continue
            # Backward-compatible parser for legacy probe_negotiation receipts.
            index = action.get("index")
            raw = reply.get("raw")
            if not (isinstance(index, int) and 1 <= index <= len(candidates)
                    and isinstance(raw, str) and " temp=1 " in raw):
                continue  # temp=0 describes somebody's already-open negotiation.
            terms = re.findall(r"(?:\[|,)\d+:t0:s(-?\d+):a(\d+):b(\d+):d\d+", raw)
            # Match native FindNegAction: prefer the proposer side, then its first fallback.
            trade = next((term for term in terms if term[0] == "1"), terms[0] if terms else None)
            if trade is not None:
                partner = candidates[index - 1]
                checked.add(partner)
                if int(trade[1]) and not int(trade[2]):
                    verified.append(partner)
        verified = sorted(set(verified))
        unchecked = sorted(candidate_set - checked)
        status = "checked" if not unchecked else ("partial" if checked else "unknown")
        span.update(status="completed", checked=len(checked), available=len(verified), verified_factions=verified,
                    eligibility=status, unverified_factions=unchecked)
        return verified, status


_TRADE_PROBE_INPUTS = ("regions", "at_war_with", "trading_with", "trade_route_limit_reached")


def _trade_probe_inputs(own: dict[str, Any]) -> dict[str, Any]:
    regions = own.get("regions") or []
    # State and briefing differ in shape: the briefing omits empty lists and a false route limit.
    return {
        "regions": sorted(str(r.get("key") if isinstance(r, dict) else r) for r in regions),
        "at_war_with": sorted(str(x) for x in own.get("at_war_with") or []),
        "trading_with": sorted(str(x) for x in own.get("trading_with") or []),
        "trade_route_limit_reached": bool(own.get("trade_route_limit_reached")),
    }


def _cached_trade_probe(
    memory: dict[str, Any] | None, own: dict[str, Any], turn: Any,
) -> tuple[list[str], str] | None:
    """Reuse a recent completed trade probe while the faction's trade situation is unchanged.

    Each probe opens and closes a native negotiation with every candidate faction, which flashes
    the diplomacy screen on every LLM faction turn, so it runs at most every few turns.
    """
    cached = (memory or {}).get("_trade_probe")
    if not isinstance(cached, dict) or not isinstance(turn, int) or not isinstance(cached.get("turn"), int):
        return None
    if not 0 <= turn - cached["turn"] < config.TRADE_PROBE_INTERVAL_TURNS:
        return None
    if cached.get("status") != "checked" or cached.get("inputs") != _trade_probe_inputs(own):
        return None
    partners = cached.get("partners")
    return (list(partners), "checked") if isinstance(partners, list) else None


def _last_trade_probe(memory: dict[str, Any], own: dict[str, Any]) -> tuple[list[str], str] | None:
    """For drafts: the last completed probe without present partners and enemies, however much changed since.

    A draft cannot ask the game. Every accepted deal, war or new city invalidated the cache, and the draft then read an
    empty list as "nobody to trade with" (live 27 Dec 2026). What is not possible is dropped when the turn starts.
    """
    last = memory.get("_trade_probe")
    if not isinstance(last, dict) or last.get("status") != "checked" or not isinstance(last.get("partners"), list):
        return None
    gone = {*(own.get("at_war_with") or []), *(own.get("trading_with") or [])}
    return [p for p in last["partners"] if p not in gone], "checked"


def _store_trade_probe(
    memory: dict[str, Any] | None, own: dict[str, Any], turn: Any, partners: list[str], status: str,
) -> None:
    if memory is None or not isinstance(turn, int):
        return
    if status == "checked":
        memory["_trade_probe"] = {"turn": turn, "inputs": _trade_probe_inputs(own),
                                  "partners": list(partners), "status": status}
    else:
        memory.pop("_trade_probe", None)


def _load_and_probe_briefing(
    state_file: Path,
    faction_key: str,
    *,
    courts: Iterable[str] = (),
    player_faction_key: str | None,
    incoming_offers: list[dict[str, Any]] | None,
    refresh_state: bool,
    locked_slots: dict[str, str] | None = None,
    busy_slots: set[str] | None = None,
    memory: dict[str, Any] | None = None,
    terrain_map: TerrainMap | None = None,
    imperial_mode_override: str | None = None,
    prepared_briefing: dict[str, Any] | None = None,
    extra_buildable_meta: dict[str, Any] | None = None,
    derived_cache: dict[str, Any] | None = None,
    preloaded_state: dict[str, Any] | None = None,
    include_leader_profile: bool = True,
    timing: TurnTiming | None = None,
    timing_step: int | None = None,
    previous_trade_state: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], bool]:
    """Read state.json and optionally refresh live engine details."""
    timing = timing or TurnTiming()
    if refresh_state and isinstance(prepared_briefing, dict) and any(
        isinstance(army, dict)
        and (
            army.get("after_stance") != "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT"
            or (army.get("mp_after") or 0) < (army.get("start_mp") or 0)
        )
        for army in prepared_briefing.get("restored_cai_muster") or ()
    ):
        # A queued stance transition can still be pending when Lua dumps the briefing.
        prepared_briefing = {
            key: prepared_briefing[key]
            for key in ("constructing_slots", "unbuilt_locked_slots")
            if key in prepared_briefing
        }
    prep_req_id = prepared_briefing.get("state_request_id") if isinstance(prepared_briefing, dict) else None
    # The courts that may answer letters need their full data too (e.g. their trade partners).
    focus_list = tuple(filter(None, (faction_key, player_faction_key, *courts)))
    used_preloaded = False
    with timing.measure("state_read", step=timing_step):
        if preloaded_state is not None and (not refresh_state or prep_req_id):
            state = {**preloaded_state, "factions": [dict(f) for f in (preloaded_state.get("factions") or [])]}
            used_preloaded = True
        else:
            if refresh_state:
                used_prepared_state = False
                if prep_req_id and refresh_live_state is _ORIG_REFRESH_LIVE_STATE and state_file.is_file():
                    try:
                        with state_file.open("rb") as fh:
                            head = fh.read(512).decode("utf-8", errors="ignore")
                        if f'"request_id": "{prep_req_id}"' in head or f'"request_id":"{prep_req_id}"' in head:
                            used_prepared_state = True
                    except OSError:
                        pass
                if not used_prepared_state:
                    if refresh_live_state is _ORIG_REFRESH_LIVE_STATE:
                        refresh_live_state(focus_factions=focus_list)
                    else:
                        refresh_live_state()
            if not state_file.is_file():
                raise FileNotFoundError(f"State file not found: {state_file}")

            state = json.loads(state_file.read_text(encoding="utf-8"))
    if memory is not None:
        sync_memory_for_turn(memory, int(state.get("turn") or 0))
        locked_slots = memory.get("locked_slots")
        if busy_slots is None:
            busy_slots = active_busy_slots(memory, int(state.get("turn") or 0))
    eff_busy = set(busy_slots or ())
    raw_con = prepared_briefing.get("constructing_slots") if isinstance(prepared_briefing, dict) else None
    if isinstance(raw_con, dict):
        eff_busy.update(str(k) for k, v in raw_con.items() if v)
    raw_ulock = prepared_briefing.get("unbuilt_locked_slots") if isinstance(prepared_briefing, dict) else None
    unbuilt_locked = (
        {str(k) for k, v in raw_ulock.items() if v}
        if isinstance(raw_ulock, dict) and raw_ulock
        else None
    )
    raw_bs = prepared_briefing.get("buildable_by_slot") if isinstance(prepared_briefing, dict) else None
    buildable_by_slot = (
        {
            str(k): ([str(x) for x in v if x] if isinstance(v, list) else [])
            for k, v in raw_bs.items()
            if isinstance(v, (list, dict))
        }
        if isinstance(raw_bs, dict) and raw_bs
        else None
    )
    raw_bm = prepared_briefing.get("buildable_meta") if isinstance(prepared_briefing, dict) else None
    buildable_meta = raw_bm if isinstance(raw_bm, dict) else (extra_buildable_meta if isinstance(extra_buildable_meta, dict) else None)
    raw_fin = prepared_briefing.get("finance") if isinstance(prepared_briefing, dict) else None
    faction_finance = raw_fin if isinstance(raw_fin, dict) else None
    recruit_pools_by_cqi: dict[int, list[dict[str, Any]]] | None = None
    siege_by_cqi: dict[int, dict[str, Any]] | None = None
    siege_by_region: dict[str, dict[str, Any]] | None = None
    force_management: dict[str, Any] | None = None
    probe_ok = False
    probe_timed_out = False
    bundled_can_trade: list[str] | None = None
    own_fac = next((f for f in (state.get("factions") or []) if f.get("key") == faction_key), None)

    if refresh_state:
        unmocked_probes = (
            _probe_live_recruit_pools is _ORIG_PROBE_RECRUIT
            and _probe_live_sieges is _ORIG_PROBE_SIEGES
            and _probe_force_management is _ORIG_PROBE_FORCE_MGMT
        )
        with timing.measure("base_engine_probes", step=timing_step):
            if (
                unmocked_probes
                and isinstance(prepared_briefing, dict)
                and isinstance(prepared_briefing.get("treaty"), dict)
                and "force_management" in prepared_briefing
            ):
                probe_ok = True
                tv = prepared_briefing["treaty"]
                if own_fac is not None:
                    for field in (
                        "non_aggression_pacts_with",
                        "defensive_allies_with",
                        "military_allies_with",
                        "military_access_with",
                        "vassals",
                        "vassal_of",
                    ):
                        if isinstance(tv.get(field), list):
                            own_fac[field] = tv[field]
                    if isinstance(tv.get("can_trade"), list):
                        bundled_can_trade = [str(x) for x in tv["can_trade"] if isinstance(x, str)]
                wv = prepared_briefing.get("world_vassals")
                if isinstance(wv, dict):
                    for f_item in state.get("factions") or []:
                        fk_item = f_item.get("key") if isinstance(f_item, dict) else None
                        entry_wv = wv.get(fk_item) if isinstance(fk_item, str) else None
                        if isinstance(entry_wv, dict):
                            if isinstance(entry_wv.get("vassals"), list) and not f_item.get("vassals"):
                                f_item["vassals"] = list(entry_wv["vassals"])
                            if isinstance(entry_wv.get("vassal_of"), list) and not f_item.get("vassal_of"):
                                f_item["vassal_of"] = list(entry_wv["vassal_of"])
                fm_val = prepared_briefing.get("force_management")
                force_management = fm_val if isinstance(fm_val, dict) else None
                raw_rec = prepared_briefing.get("recruit_by_cqi")
                recruit_pools_by_cqi = (
                    {int(k): v for k, v in raw_rec.items() if str(k).lstrip("-").isdigit() and isinstance(v, list)}
                    if isinstance(raw_rec, dict)
                    else {}
                )
                raw_sc = prepared_briefing.get("siege_by_cqi")
                siege_by_cqi = (
                    {int(k): v for k, v in raw_sc.items() if str(k).lstrip("-").isdigit() and isinstance(v, dict)}
                    if isinstance(raw_sc, dict)
                    else {}
                )
                raw_sr = prepared_briefing.get("siege_by_region")
                siege_by_region = (
                    {str(k): v for k, v in raw_sr.items() if isinstance(v, dict)}
                    if isinstance(raw_sr, dict)
                    else {}
                )
            elif unmocked_probes:
                try:
                    from .briefing import _extract_mobile_armies
                    from .executor import sw_write

                    actions: list[dict[str, Any]] = [
                        {"type": "query_treaty", "faction_key": faction_key, "target_faction_key": "all"},
                        {"type": "probe_force_management", "faction_key": faction_key},
                    ]
                    tags: list[tuple[str, Any]] = [("treaty", None), ("force_mgmt", None)]
                    if own_fac:
                        own_regions = set(own_fac.get("regions") or [])
                        armies = _extract_mobile_armies(own_fac, {})
                        for a in armies:
                            cqi = a.get("cqi")
                            if not isinstance(cqi, int):
                                continue
                            if (
                                a.get("region_key") in own_regions
                                and (not a.get("is_at_sea") or a.get("in_port"))
                                and int(a.get("unit_count") or 0) < int(a.get("max_units") or 20)
                            ):
                                actions.append({"type": "probe_character_recruit", "faction_key": faction_key, "character_cqi": cqi})
                                tags.append(("recruit", cqi))
                            if a.get("is_besieging"):
                                actions.append({"type": "probe_siege", "faction_key": faction_key, "character_cqi": cqi})
                                tags.append(("siege_cqi", cqi))
                    for r in (state.get("regions") or []):
                        if r.get("key") and r.get("under_siege"):
                            rkey = str(r["key"])
                            actions.append({"type": "probe_siege", "region_key": rkey})
                            tags.append(("siege_region", rkey))

                    batch_cmd = sw_write.build_command(actions, turn_phase="immediate", faction_key=faction_key)
                    sw_write.write_command(batch_cmd)
                    batch_res = sw_write.wait_for_result(batch_cmd["command_id"], timeout_s=10.0)
                    probe_ok = True
                    recruit_pools_by_cqi = {}
                    siege_by_cqi = {}
                    siege_by_region = {}
                    for (kind, tgt), act in zip(tags, batch_res.get("actions") or []):
                        rv = act.get("return_value")
                        if not (act.get("ok") and isinstance(rv, dict)):
                            continue
                        if kind == "treaty" and own_fac is not None:
                            for field in (
                                "non_aggression_pacts_with",
                                "defensive_allies_with",
                                "military_allies_with",
                                "military_access_with",
                                "vassals",
                                "vassal_of",
                            ):
                                if isinstance(rv.get(field), list):
                                    own_fac[field] = rv[field]
                            if isinstance(rv.get("can_trade"), list):
                                bundled_can_trade = [str(x) for x in rv["can_trade"] if isinstance(x, str)]
                        elif kind == "force_mgmt":
                            force_management = rv
                        elif kind == "recruit" and isinstance(rv.get("pool"), list):
                            recruit_pools_by_cqi[int(tgt)] = rv["pool"]
                        elif kind == "siege_cqi" and rv.get("has_siege"):
                            siege_by_cqi[int(tgt)] = rv
                        elif kind == "siege_region" and rv.get("has_siege"):
                            siege_by_region[str(tgt)] = rv
                except TimeoutError:
                    probe_timed_out = True
                except Exception:  # noqa: BLE001
                    pass
            else:
                try:
                    from .executor import sw_write

                    qt_cmd = sw_write.build_command(
                        [{"type": "query_treaty", "faction_key": faction_key, "target_faction_key": "all"}],
                        turn_phase="immediate",
                        faction_key=faction_key,
                    )
                    sw_write.write_command(qt_cmd)
                    qt_res = sw_write.wait_for_result(qt_cmd["command_id"], timeout_s=10.0)
                    probe_ok = True
                    rv = ((qt_res.get("actions") or [{}])[0]).get("return_value")
                    if isinstance(rv, dict) and own_fac is not None:
                        for field in (
                            "non_aggression_pacts_with",
                            "defensive_allies_with",
                            "military_allies_with",
                            "military_access_with",
                            "vassals",
                            "vassal_of",
                        ):
                            if isinstance(rv.get(field), list):
                                own_fac[field] = rv[field]
                        if isinstance(rv.get("can_trade"), list):
                            bundled_can_trade = [str(x) for x in rv["can_trade"] if isinstance(x, str)]
                except TimeoutError:
                    probe_timed_out = True
                except Exception:  # noqa: BLE001
                    pass
                if not probe_timed_out:
                    try:
                        recruit_pools_by_cqi = _probe_live_recruit_pools(state, faction_key)
                        probe_ok = True
                    except Exception:  # noqa: BLE001
                        recruit_pools_by_cqi = None
                    try:
                        siege_by_cqi, siege_by_region = _probe_live_sieges(state, faction_key)
                    except Exception:  # noqa: BLE001
                        siege_by_cqi, siege_by_region = None, None
                    try:
                        force_management = _probe_force_management(faction_key)
                        probe_ok = True
                    except Exception:  # noqa: BLE001
                        force_management = None

    if refresh_state and probe_ok and unmocked_probes and own_fac is not None and not probe_timed_out:
        if bundled_can_trade is not None and state.get("is_player_turn") is not True:
            excluded = {*(own_fac.get("at_war_with") or []), *(own_fac.get("trading_with") or []), faction_key, "rebels"}
            candidates = sorted(
                f["key"] for f in state.get("factions") or []
                if f.get("key") and f["key"] not in excluded and f.get("regions")
            ) if own_fac.get("regions") else []
            if not candidates:
                partners, status = [], "no_candidates"
            else:
                cand_set = set(candidates)
                partners = sorted({p for p in bundled_can_trade if p in cand_set})
                status = "checked"
            own_fac["verified_trade_partners"] = partners
            own_fac["trade_eligibility_status"] = status
            _store_trade_probe(memory, own_fac, state.get("turn"), partners, status)
        else:
            previous_own = next(
                (f for f in (previous_trade_state or {}).get("factions") or [] if f.get("key") == faction_key), {},
            )
            trade_inputs = ("regions", "at_war_with", "trading_with", "trade_route_limit_reached")
            if (
                (previous_trade_state or {}).get("turn") == state.get("turn")
                and isinstance(previous_own.get("verified_trade_partners"), list)
                and "trade_eligibility_status" in previous_own
                and all(previous_own.get(key) == own_fac.get(key) for key in trade_inputs)
            ):
                own_fac["verified_trade_partners"] = previous_own["verified_trade_partners"]
                own_fac["trade_eligibility_status"] = previous_own["trade_eligibility_status"]
            elif (cached := _cached_trade_probe(memory, own_fac, state.get("turn"))) is not None:
                own_fac["verified_trade_partners"], own_fac["trade_eligibility_status"] = cached
            else:
                partners, status = _probe_trade_partners(state, own_fac, timing, timing_step)
                own_fac["verified_trade_partners"] = partners
                own_fac["trade_eligibility_status"] = status
                _store_trade_probe(memory, own_fac, state.get("turn"), partners, status)

    with timing.measure("briefing_build", step=timing_step):
        if terrain_map is None:
            terrain_map = load_or_probe_terrain_map(
                state,
                refresh_state=refresh_state and not probe_timed_out,
            )

        own_regs_stub = [{"key": rk} for rk in ((own_fac or {}).get("regions") or [])]
        mode_hint = resolve_imperial_mode(
            faction_key,
            {"our_faction": {"regions": own_regs_stub}},
            override_mode=imperial_mode_override,
        )
        briefing = build_briefing(
            state,
            faction_key,
            player_faction_key=player_faction_key,
            locked_slots=locked_slots,
            busy_slots=eff_busy or None,
            unbuilt_locked_slots=unbuilt_locked,
            buildable_by_slot=buildable_by_slot,
            buildable_cost_by_slot=(prepared_briefing or {}).get("buildable_cost_by_slot"),
            buildable_meta=buildable_meta,
            faction_finance=faction_finance,
            incoming_offers=incoming_offers,
            recruit_pools_by_cqi=recruit_pools_by_cqi,
            siege_by_cqi=siege_by_cqi,
            siege_by_region=siege_by_region,
            force_management=force_management,
            terrain_map=terrain_map,
            include_map=(mode_hint == "full"),
            derived_cache=derived_cache,
            include_leader_profile=include_leader_profile,
        )
    return state, briefing, probe_ok


def _probe_live_recruit_pools(state: dict[str, Any], faction_key: str) -> dict[int, list[dict[str, Any]]]:
    """Query state_writer for live settled/horde recruit pools per mobile army CQI."""
    own_fac = next((f for f in (state.get("factions") or []) if f.get("key") == faction_key), None)
    if not own_fac:
        return {}
    own_regions = set(own_fac.get("regions") or [])
    from .briefing import _extract_mobile_armies

    armies = _extract_mobile_armies(own_fac, {})
    cqis = [
        int(a["cqi"])
        for a in armies
        if isinstance(a.get("cqi"), int)
        and a.get("region_key") in own_regions
        and (not a.get("is_at_sea") or a.get("in_port"))
        and int(a.get("unit_count") or 0) < int(a.get("max_units") or 20)
    ]
    if not cqis:
        return {}

    from .executor import sw_write

    cmd = sw_write.build_command(
        [
            {"type": "probe_character_recruit", "faction_key": faction_key, "character_cqi": cqi}
            for cqi in cqis
        ],
        turn_phase="immediate",
        faction_key=faction_key,
    )
    sw_write.write_command(cmd)
    res = sw_write.wait_for_result(cmd["command_id"], timeout_s=10.0)
    pools: dict[int, list[dict[str, Any]]] = {}
    for cqi, act in zip(cqis, res.get("actions") or []):
        rv = act.get("return_value")
        if act.get("ok") and isinstance(rv, dict) and isinstance(rv.get("pool"), list):
            pools[cqi] = rv["pool"]
    return pools


def _probe_live_sieges(
    state: dict[str, Any],
    faction_key: str,
) -> tuple[dict[int, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Query live siege equipment/timers for besieging armies and besieged regions."""
    factions = state.get("factions") or []
    own_fac = next((f for f in factions if f.get("key") == faction_key), None)
    if not own_fac:
        return {}, {}
    from .briefing import _extract_mobile_armies

    armies = _extract_mobile_armies(own_fac, {})
    besieging_cqis = [
        int(a["cqi"])
        for a in armies
        if isinstance(a.get("cqi"), int) and a.get("is_besieging")
    ]
    besieged_regions = [
        str(r["key"])
        for r in (state.get("regions") or [])
        if r.get("key") and r.get("under_siege")
    ]
    actions: list[dict[str, Any]] = []
    specs: list[tuple[str, Any]] = []
    for cqi in besieging_cqis:
        actions.append({"type": "probe_siege", "faction_key": faction_key, "character_cqi": cqi})
        specs.append(("cqi", cqi))
    for rkey in besieged_regions:
        actions.append({"type": "probe_siege", "region_key": rkey})
        specs.append(("region", rkey))
    if not actions:
        return {}, {}

    from .executor import sw_write

    cmd = sw_write.build_command(actions, turn_phase="immediate", faction_key=faction_key)
    sw_write.write_command(cmd)
    res = sw_write.wait_for_result(cmd["command_id"], timeout_s=10.0)
    by_cqi: dict[int, dict[str, Any]] = {}
    by_region: dict[str, dict[str, Any]] = {}
    for (kind, target), act in zip(specs, res.get("actions") or []):
        rv = act.get("return_value")
        if act.get("ok") and isinstance(rv, dict) and rv.get("has_siege"):
            if kind == "cqi":
                by_cqi[int(target)] = rv
            else:
                by_region[str(target)] = rv
    return by_cqi, by_region


def _probe_force_management(faction_key: str) -> dict[str, Any] | None:
    """Query live army cap, bodyguard key, and general candidates via state_writer."""
    from .executor import sw_write

    cmd = sw_write.build_command(
        [{"type": "probe_force_management", "faction_key": faction_key}],
        turn_phase="immediate",
        faction_key=faction_key,
    )
    sw_write.write_command(cmd)
    res = sw_write.wait_for_result(cmd["command_id"], timeout_s=10.0)
    act = (res.get("actions") or [{}])[0]
    rv = act.get("return_value")
    if act.get("ok") and isinstance(rv, dict):
        return rv
    return None


_ORIG_PROBE_RECRUIT = _probe_live_recruit_pools
_ORIG_PROBE_SIEGES = _probe_live_sieges
_ORIG_PROBE_FORCE_MGMT = _probe_force_management


def _filter_followup_orders(
    raw_orders: list[Any],
    *,
    attempted_deals: set[tuple[str, tuple[str, ...], int, int]],
    attempted_moves: set[tuple[int, int, int]],
    done_city_slots: set[tuple[str, int, str]],
) -> tuple[list[Any], list[dict[str, Any]]]:
    """Suppress identical retrying of just-failed deals, stuck coords, or finished slots."""
    kept: list[Any] = []
    suppressed: list[dict[str, Any]] = []
    for order in raw_orders:
        if not isinstance(order, dict):
            kept.append(order)
            continue
        otype = order.get("type")
        if otype == "propose_deal":
            if deal_signature(order) in attempted_deals:
                suppressed.append({"order": order, "reason": "already executed identical propose_deal earlier this turn"})
                continue
        elif otype == "move_army":
            cqi, x, y = order.get("cqi"), order.get("x"), order.get("y")
            if (
                isinstance(cqi, int) and not isinstance(cqi, bool)
                and isinstance(x, (int, float)) and not isinstance(x, bool)
                and isinstance(y, (int, float)) and not isinstance(y, bool)
                and math.isfinite(float(x)) and math.isfinite(float(y))
            ):
                if (cqi, int(round(float(x))), int(round(float(y)))) in attempted_moves:
                    suppressed.append({"order": order, "reason": f"already attempted move to ({x}, {y}) for cqi {cqi} this turn"})
                    continue
        elif otype in ("construct_building", "repair_building", "dismantle_building"):
            rkey, sidx = order.get("region_key"), order.get("slot_index")
            if isinstance(rkey, str) and isinstance(sidx, int) and (rkey, sidx, str(otype)) in done_city_slots:
                suppressed.append({"order": order, "reason": f"already processed {otype} at {rkey}:{sidx} this turn"})
                continue
        kept.append(order)
    return kept, suppressed


def _count_recruits(acks: list[dict[str, Any]], queued: dict[int, int]) -> None:
    for ack in acks:
        for action in ack.get("actions") or []:
            if action.get("type") == "recruit_unit" and action.get("ok") is True:
                cqi = ((action.get("after") or {}).get("character") or {}).get("cqi")
                if isinstance(cqi, int):
                    queued[cqi] = queued.get(cqi, 0) + 1


def _hold_back_reason(cqi: int, combat_updates: list[dict[str, Any]], movement_outcomes: list[dict[str, Any]]) -> str | None:
    """Why the order after this army's move or attack should wait for the model: the first part did not happen."""
    for fact in combat_updates:
        if fact.get("army_cqi") == cqi and fact.get("battle_result") == "target_retreated":
            return "the target retreated without a battle"
        if fact.get("army_cqi") == cqi and fact.get("attacker_stance"):
            return "the attack did not start"
    for outcome in movement_outcomes:
        if outcome["cqi"] == cqi and (outcome["status"] in ("blocked", "writer_rejected", "merged_into_city_army") or (
                outcome["status"] == "settlement_not_entered" and outcome.get("movement_left_pct") != 0)):
            return "the army did not get there"
    return None


def _attacks_finished(attackers: set[int], combat_updates: list[dict[str, Any]], done_after: set[int]) -> bool:
    """Every attack ended as hoped and its army already carried out the order that was to follow."""
    facts = {fact.get("army_cqi"): fact for fact in combat_updates}
    return bool(attackers) and all(
        cqi in done_after and (facts.get(cqi) or {}).get("battle_result") != "defeat"
        and ((facts.get(cqi) or {}).get("captured") is True
             or ((facts.get(cqi) or {}).get("battle_result") == "victory" and "target_cqi" in facts[cqi]))
        for cqi in attackers
    )


def _show_later_orders(briefing: dict[str, Any], orders: list[dict[str, Any]]) -> None:
    """Enter orders sent after the last state read into the briefing, so no second read is needed."""
    own = briefing.get("our_faction") or {}
    armies = {a.get("cqi"): a for a in own.get("armies") or []}
    for order in orders:
        army = armies.get(order.get("cqi"))
        if army is None:
            continue
        if order["type"] == "recruit_unit":
            own["treasury"] = int(own.get("treasury") or 0) - int(order.get("cost") or 0)
            if order.get("instant"):
                continue
            stance = order.get("recruit_stance")
        else:
            stance = order.get("stance")
        army.update(stance=stance, can_move=False, movement_remaining_pct=0)
        army.pop("movement_estimated", None)


def _append_movement_log(
    memory_path: Path,
    faction_key: str,
    turn: int,
    step: int,
    briefing: dict[str, Any],
    orders: list[dict[str, Any]],
    rejected: list[dict[str, Any]],
    batches: list[dict[str, Any]],
) -> None:
    """Keep the model's move requests and the corresponding writer destinations for later diagnosis."""
    requests = [
        {"cqi": order.get("cqi"), "xy": [order.get("x"), order.get("y")],
         **({"type": order["type"]} if order["type"] in GOAL_ORDERS else {}),
         **{key: order[key] for key in ("target_region_key", "target_cqi", "staging_xy") if key in order}}
        for order in orders
        if isinstance(order, dict) and order.get("type") in (*GOAL_ORDERS, "move_army")
    ]
    if not requests:
        return
    cqis = {request["cqi"] for request in requests if isinstance(request["cqi"], int)}
    record = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "faction_key": faction_key,
        "turn": turn,
        "step": step,
        "starting_positions": [
            {"cqi": army["cqi"], "force_cqi": army.get("force_cqi"), "xy": [army.get("x"), army.get("y")],
             "is_at_sea": bool(army.get("is_at_sea")), "stance": army.get("stance"),
             "movement_remaining_pct": army.get("movement_remaining_pct")}
            for army in (briefing.get("our_faction") or {}).get("armies") or []
            if army.get("cqi") in cqis
        ],
        "requested_moves": requests,
        "rejected_moves": [
            {"cqi": order.get("cqi"), "xy": [order.get("x"), order.get("y")], "reason": result.get("reason")}
            for result in rejected
            if isinstance(order := result.get("order"), dict) and order.get("type") in (*GOAL_ORDERS, "move_army")
        ],
        "prepared_move_commands": [
            {"command_id": batch.get("command_id"), "turn_phase": batch.get("turn_phase"), "action_index": index,
             "cqi": action["character_cqi"], "xy": [action.get("x"), action.get("y")], "queued": action.get("queued", False),
             **({"target_region_key": action["region_key"], "action": "join_garrison"}
                if action["type"] == "join_garrison" else {})}
            for batch in batches
            for index, action in enumerate(batch.get("actions") or [], start=1)
            if action.get("type") in MOVEMENT_ACTIONS
        ],
    }
    _write_movement_log(memory_path, record)


def _write_movement_log(memory_path: Path, record: dict[str, Any]) -> None:
    path = memory_path.with_suffix(".movement.jsonl")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as log:
            log.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    except OSError as exc:
        print(f"[run_turn] Could not write movement log {path}: {exc}", file=sys.stderr)


def _visible_enemy_sets(
    briefing: dict[str, Any],
    *,
    extra_enemies: set[str] | None = None,
    max_distance: float | None = None,
) -> tuple[set[int], set[str]]:
    war_set = {str(x) for x in ((briefing.get("our_faction") or {}).get("at_war_with") or [])}
    if extra_enemies:
        war_set |= extra_enemies
    army_cqis: set[int] = set()
    reg_keys: set[str] = set()
    for fac in briefing.get("notable_factions") or []:
        fk = fac.get("key")
        if fk not in war_set and fac.get("relation") != "at_war":
            continue
        for a in fac.get("nearby_armies") or []:
            if isinstance(a.get("cqi"), int):
                dist = a.get("distance_to_us")
                if max_distance is None or not isinstance(dist, (int, float)) or dist <= max_distance:
                    army_cqis.add(a["cqi"])
        for r in fac.get("nearby_regions") or []:
            if r.get("key"):
                dist = r.get("distance_to_us")
                if max_distance is None or not isinstance(dist, (int, float)) or dist <= max_distance:
                    reg_keys.add(str(r["key"]))
    return army_cqis, reg_keys


_ROUTINE_ZERO_GOLD_DEALS = frozenset({"trade_agreement", "non_aggression_pact", "military_access"})


def _is_routine_zero_gold_deal_reject(d: dict[str, Any]) -> bool:
    acts = [str(a) for a in (d.get("actions") or []) if str(a)]
    return (
        bool(acts)
        and set(acts) <= _ROUTINE_ZERO_GOLD_DEALS
        and int(d.get("offer_gold") or 0) == 0
        and int(d.get("demand_gold") or 0) == 0
    )


def _raise_army_needs_followup(acks: list[dict[str, Any]], valid_orders: list[dict[str, Any]]) -> bool:
    """Return True if a raise_army succeeded without completed inline recruitment."""
    raise_orders = [o for o in valid_orders if o.get("type") == "raise_army"]
    r_idx = 0
    for ack in acks:
        for act in ack.get("actions") or []:
            if act.get("type") != "raise_army":
                continue
            matched = raise_orders[r_idx] if r_idx < len(raise_orders) else {}
            r_idx += 1
            if act.get("ok") is not True:
                continue
            rv = act.get("return_value")
            if isinstance(rv, dict):
                rec_list = rv.get("recruited")
                if isinstance(rec_list, list) and any(isinstance(x, dict) and x.get("ok") is True for x in rec_list):
                    continue
            elif matched.get("recruit_units"):
                continue
            return True
    return False


# Live probes (1 Dec 2026): ~37 open-ground tiles per turn at action_points_per_turn 3168.
TILE_AP_COST = 86.0
MIN_ESTIMATED_MOVE_PCT = 20


def _record_walked(
    outcomes: list[dict[str, Any]], briefing: dict[str, Any], walked: dict[int, float],
    per_turn: dict[int, float], exhausted: set[int],
) -> None:
    """Accumulate distance per army; an estimated-movement army that did not budge is out of movement."""
    estimated = {a.get("cqi") for a in (briefing.get("our_faction") or {}).get("armies") or [] if a.get("movement_estimated")}
    for o in outcomes:
        cqi, start, end = o.get("cqi"), o.get("from_xy"), o.get("to_xy")
        if isinstance(o.get("movement_per_turn"), (int, float)) and o["movement_per_turn"] > 0:
            per_turn[cqi] = float(o["movement_per_turn"])
        if start is None or end is None:
            continue
        if tuple(start) == tuple(end):
            if cqi in estimated and o.get("writer_acknowledged"):
                exhausted.add(cqi)
            continue
        walked[cqi] = walked.get(cqi, 0.0) + math.dist(start, end)


def _apply_movement_estimates(
    briefing: dict[str, Any], walked: dict[int, float], per_turn: dict[int, float], exhausted: set[int],
) -> None:
    """Replace the game's 'spent' reading for moved armies with an estimate from distance walked."""
    for army in (briefing.get("our_faction") or {}).get("armies") or []:
        cqi = army.get("cqi")
        if army.get("movement_estimated") and (cqi in walked or cqi in exhausted):
            # The briefing assumed a full turn because the game's reading was wrong; this army has moved since.
            army.update(movement_remaining_pct=0, can_move=False)
            army.pop("movement_estimated")
        if (cqi not in walked or cqi in exhausted or cqi not in per_turn or army.get("movement_remaining_pct")
                or army.get("stance") not in ("DEFAULT", "MARCH") or army.get("is_navy") or army.get("is_at_sea")
                or army.get("is_besieging")):
            continue
        left = round(100 * (1 - walked[cqi] / (per_turn[cqi] / TILE_AP_COST)))
        if left >= MIN_ESTIMATED_MOVE_PCT:
            army.update(movement_remaining_pct=left, can_move=True, movement_estimated=True)


_PROMPT_MOVEMENT_FIELDS = (
    "cqi", "status", "to_xy", "requested_xy", "target_region_key", "movement_left_pct", "retry_method",
    "units_before", "units_left",
)


def _prompt_movement_outcomes(outcomes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Model-facing movement results; internal readback fields stay in the movement log."""
    return [{k: v for k, v in o.items() if k in _PROMPT_MOVEMENT_FIELDS} for o in outcomes]


def _assess_step_and_build_delta(
    *,
    prev_briefing: dict[str, Any],
    next_briefing: dict[str, Any],
    step_valid: list[dict[str, Any]],
    step_rejected: list[dict[str, Any]],
    step_acks: list[dict[str, Any]],
    step_imm: list[dict[str, Any]],
    succeeded_builds: list[dict[str, Any]],
    failed_builds: list[dict[str, Any]],
    failed_repairs: list[dict[str, Any]],
    succeeded_dismantles: list[tuple[str, int]] | None = None,
    deal_outcomes: list[dict[str, Any]],
    retry_failed_builds: bool,
    live_refreshed: bool,
    combat_updates: list[dict[str, Any]] | None = None,
    movement_outcomes: list[dict[str, Any]] | None = None,
    attacks_finished: bool = False,
    recruits_queued: dict[int, int] | None = None,
) -> tuple[list[str], dict[str, Any]]:
    """Determine intra-turn follow-up triggers and build the compact Step delta JSON."""
    triggers: list[str] = []

    next_treasury = int((next_briefing.get("our_faction") or {}).get("treasury") or 0)
    dismantled_regions = {str(rk) for rk, _ in (succeeded_dismantles or ()) if rk}
    dismantled_has_opts = bool(dismantled_regions) and any(
        str(r.get("key") or "") in dismantled_regions
        and any(int(opt.get("cost") or 0) <= next_treasury for opt in (r.get("build_options") or []))
        for r in ((next_briefing.get("our_faction") or {}).get("regions") or [])
    )
    if dismantled_has_opts:
        triggers.append("build_or_repair_retry")
    elif retry_failed_builds and (failed_repairs or (failed_builds and not succeeded_builds)):
        has_opts = any(
            any(int(opt.get("cost") or 0) <= next_treasury for opt in (r.get("build_options") or []))
            or any(int(opt.get("estimated_cost") or 0) <= next_treasury for opt in (r.get("repair_options") or []))
            for r in ((next_briefing.get("our_faction") or {}).get("regions") or [])
        )
        if has_opts:
            triggers.append("build_or_repair_retry")

    dispatch_unavailable = any(
        a.get("type") == "propose_deal"
        and a.get("ok") is not True
        and "unavailable or blocked" in str(a.get("message") or "").lower()
        and "type=0 " not in str(a.get("message") or "").lower()
        and "type=12 " not in str(a.get("message") or "").lower()
        for a in step_imm
    )
    if (
        dispatch_unavailable
        or any(d.get("rejected_by_target") and not _is_routine_zero_gold_deal_reject(d) for d in deal_outcomes)
        or any(d.get("accepted") and int(d.get("demand_gold") or 0) > 0 for d in deal_outcomes)
    ):
        triggers.append("deal_followup")

    prev_armies = {a["cqi"]: a for a in ((prev_briefing.get("our_faction") or {}).get("armies") or []) if isinstance(a.get("cqi"), int)}
    next_armies = {a["cqi"]: a for a in ((next_briefing.get("our_faction") or {}).get("armies") or []) if isinstance(a.get("cqi"), int)}

    raised_ok = _raise_army_needs_followup(step_acks, step_valid)
    if raised_ok:
        min_rec_cost = min(
            (
                int(u["cost"])
                for a in next_armies.values()
                for u in (a.get("recruit_pool") or [])
                if isinstance(u, dict) and u.get("cost") is not None
            ),
            default=None,
        )
        can_use_new_army = any((cqi not in prev_armies) and a.get("can_move") for cqi, a in next_armies.items())
        can_afford_recruit = (next_treasury >= min_rec_cost) if min_rec_cost is not None else (next_treasury >= 250)
        if can_use_new_army or can_afford_recruit:
            triggers.append("army_raised")

    def _move_stuck(outcome: dict[str, Any]) -> bool:
        if outcome["status"] == "blocked" and prev_armies.get(outcome["cqi"], {}).get("movement_estimated"):
            return False  # estimated movement was not really there: out of movement, not stuck
        if outcome["status"] in ("blocked", "writer_rejected", "merged_into_city_army"):
            return True
        if outcome["status"] != "settlement_not_entered":
            return False
        # An army that spent all its movement short of the city simply continues next turn.
        left = outcome.get("movement_left_pct")
        return not isinstance(left, (int, float)) or left > 0

    stuck_cqis = {o["cqi"] for o in movement_outcomes or [] if _move_stuck(o)}
    if stuck_cqis:
        triggers.append("stuck_move")
    if live_refreshed:
        acted_cqis = {
            order.get("cqi")
            for order in step_valid
            if order.get("type") in ("move_army", "enter_settlement", "rally_with", "stage_near_settlement", "attack_army", "attack_settlement")
        }
        restored_cqis = {
            order.get("cqi")
            for order in step_valid
            if order.get("type") == "set_stance"
            and order.get("stance") in ("DEFAULT", "MARCH")
            and order.get("cqi") not in acted_cqis
            and not prev_armies.get(order.get("cqi"), {}).get("can_move")
            and next_armies.get(order.get("cqi"), {}).get("can_move")
        }
        if restored_cqis:
            triggers.append("movement_restored")
        executed_moves = any(
            act.get("type") in MOVEMENT_ACTIONS and act.get("ok") is True
            for ack in step_acks
            for act in (ack.get("actions") or [])
        )
        executed_attacks = any(
            act.get("type") in ("attack", "initiate_siege_assault")
            and act.get("ok") is True
            and "queued=true" not in str(act.get("message") or "").lower()
            for ack in step_acks
            for act in (ack.get("actions") or [])
        )
        read_back = {o["cqi"] for o in movement_outcomes or [] if o["to_xy"] is not None}
        if executed_moves:
            for order in step_valid:
                if order.get("type") != "move_army" or order.get("cqi") in read_back:
                    continue
                cqi = order.get("cqi")
                pa = prev_armies.get(cqi)
                na = next_armies.get(cqi)
                if not pa or not na:
                    continue
                if all(k in pa and k in na and pa[k] is not None and na[k] is not None for k in ("x", "y")):
                    dist = math.hypot(float(na["x"]) - float(pa["x"]), float(na["y"]) - float(pa["y"]))
                    if dist <= 1.0 and bool(na.get("can_move")) and float(na.get("movement_remaining_pct") or 0) >= 25.0:
                        stuck_cqis.add(cqi)
            if stuck_cqis and "stuck_move" not in triggers:
                triggers.append("stuck_move")

        if executed_attacks and not attacks_finished:
            triggers.append("post_combat_or_siege")

        extra_war = {str(o["target_faction_key"]) for o in step_valid if o.get("type") == "declare_war" and o.get("target_faction_key")}
        prev_ecqis, prev_eregs = _visible_enemy_sets(prev_briefing, extra_enemies=extra_war)
        new_vis_radius = max(float(config.THREAT_1TURN_RADIUS) + 8.0, 45.0)
        next_ecqis, next_eregs = _visible_enemy_sets(next_briefing, extra_enemies=extra_war, max_distance=new_vis_radius)
        new_ecqis = next_ecqis - prev_ecqis
        new_eregs = next_eregs - prev_eregs
        if (executed_moves or executed_attacks) and (new_ecqis or new_eregs):
            triggers.append("new_visible")
    else:
        restored_cqis = set()
        new_ecqis, new_eregs = set(), set()

    def _is_unfixable_rejection(r: dict[str, Any]) -> bool:
        reason = str(r.get("reason") or "").lower()
        if (
            "duplicate" in reason
            or "already " in reason
            or "can_trade=false" in reason
            or "trade_route_limit_reached" in reason
            or r.get("reason") == NATIVE_CONSTRUCTION_REJECT_REASON
        ):
            return True
        if "cannot move (stance=default, movement_remaining_pct=0)" in reason:
            return True
        if "not sent: this army's move or attack was refused" in reason:
            cqi = (r.get("order") or {}).get("cqi")
            if isinstance(cqi, int) and not next_armies.get(cqi, {}).get("can_move"):
                return True
        return False

    non_dup_rejected = [r for r in step_rejected if not _is_unfixable_rejection(r)]
    if non_dup_rejected:
        triggers.append("validation_rejected")

    if config.SKIP_DEAL_ONLY_FOLLOWUP and triggers == ["deal_followup"]:
        # Measured: 20 of 36 deal-only follow-up calls produced no orders. Refused free peace already gets an
        # automatic paid offer (AUTO_PEACE_FALLBACK_GOLD); every result reaches memory as declined_deals.
        triggers = []

    if not triggers:
        return [], {}

    changed_armies: list[dict[str, Any]] = []
    for cqi, na in next_armies.items():
        pa = prev_armies.get(cqi)
        if pa is None or pa != na or cqi in stuck_cqis:
            entry = dict(na)
            if cqi in stuck_cqis:
                entry["move_blocked"] = True
            if queued := (recruits_queued or {}).get(cqi, 0):
                entry["recruits_queued"] = queued
                if (queued >= config.MAX_RECRUITS_PER_ARMY_PER_TURN
                        or int(entry.get("unit_count") or 0) + queued >= int(entry.get("max_units") or 20)):
                    entry.pop("recruit_options", None)
            changed_armies.append(entry)

    touched_regions = {
        str(o.get("region_key"))
        for o in (failed_builds + succeeded_builds + failed_repairs)
        if o.get("region_key")
    } | dismantled_regions
    next_regs = {r["key"]: r for r in ((next_briefing.get("our_faction") or {}).get("regions") or []) if r.get("key")}
    updated_build_options = {
        rk: next_regs[rk].get("build_options") or []
        for rk in sorted(touched_regions)
        if rk in next_regs
    }
    updated_repair_options = {
        rk: next_regs[rk].get("repair_options") or []
        for rk in sorted(touched_regions)
        if rk in next_regs and next_regs[rk].get("repair_options")
    }

    delta: dict[str, Any] = {
        "triggers": triggers,
        "treasury": (next_briefing.get("our_faction") or {}).get("treasury"),
        "step_results": step_imm,
    }
    for key, default in (("verified_trade_partners", []), ("trade_eligibility_status", None)):
        old = (prev_briefing.get("our_faction") or {}).get(key, default)
        current = (next_briefing.get("our_faction") or {}).get(key, default)
        if current != old:
            delta[key] = current
    if step_rejected:
        delta["validation_rejected"] = step_rejected
    if combat_updates:
        delta["combat_updates"] = combat_updates
    if movement_outcomes:
        delta["movement_outcomes"] = _prompt_movement_outcomes(movement_outcomes)
    if failed_builds or failed_repairs:
        delta["failed_city_orders"] = failed_builds + failed_repairs
    if deal_outcomes:
        sanitized_deals: list[dict[str, Any]] = []
        for d in deal_outcomes:
            if not isinstance(d, dict):
                continue
            clean_d = {k: v for k, v in d.items() if k not in ("dispatched_to_human", "human_outcome")}
            if "human_outcome" in d and "outcome" not in clean_d:
                clean_d["outcome"] = d["human_outcome"]
            sanitized_deals.append(clean_d)
        if sanitized_deals:
            delta["diplomacy_updates"] = sanitized_deals
    if changed_armies:
        delta["changed_armies"] = changed_armies
    if updated_build_options:
        delta["updated_build_options"] = updated_build_options
    if updated_repair_options:
        delta["updated_repair_options"] = updated_repair_options
    if new_ecqis or new_eregs:
        new_vis_armies = []
        new_vis_regs = []
        for fac in next_briefing.get("notable_factions") or []:
            fk = fac.get("key")
            for a in fac.get("nearby_armies") or []:
                if a.get("cqi") in new_ecqis:
                    new_vis_armies.append({"owner": fk, **a})
            for r in fac.get("nearby_regions") or []:
                if r.get("key") in new_eregs:
                    new_vis_regs.append({"owner": fk, **r})
        delta["new_visible"] = {"armies": new_vis_armies, "regions": new_vis_regs}

    return triggers, delta


def merge_step_memory(earlier: dict[str, Any] | None, later: dict[str, Any]) -> dict[str, Any]:
    """Add a later step's memory fields to the earlier ones; its turn note is added, not swapped in."""
    earlier = earlier or {}
    merged = {**earlier, **{key: value for key, value in later.items() if value}}
    first, second = earlier.get("turn_note"), later.get("turn_note")
    if isinstance(first, str) and isinstance(second, str) and first.strip() and second.strip():
        first, second = first.strip(), second.strip()
        merged["turn_note"] = first if second in first else f"{first} Later: {second}"
    return merged


def _court_reply(
    recipient: str,
    sender: str,
    profile: tuple[Path, Path],
    state: dict[str, Any],
    history: list[dict[str, Any]],
    *,
    player_faction_key: str | None,
    ai_settings: config.AISettings,
    timeout: float,
    cached_briefing: dict[str, Any] | None = None,
    derived_cache: dict[str, Any] | None = None,
    court_session: TurnSession | None = None,
    court_lock: threading.Lock | None = None,
    include_leader_profile: bool = True,
) -> tuple[str | None, float, dict[str, Any]]:
    t0 = time.monotonic()
    prompt_file, memory_file = profile
    briefing = cached_briefing
    if briefing is None:
        briefing = compact_chat_briefing(
            build_briefing(
                state,
                recipient,
                player_faction_key=player_faction_key,
                include_map=False,
                derived_cache=derived_cache,
                include_leader_profile=include_leader_profile,
            )
        )
    memory = load_memory(memory_file, recipient)
    turn = int(briefing.get("turn") or 0)
    if int(memory.get("last_turn") or 0) > turn:
        sync_memory_for_turn(memory, turn)
    note_armies_lost_since(memory, state, recipient)
    pair = {sender, recipient}
    pers = _load_personality_text(
        prompt_file,
        recipient,
        include_faction_lore=include_leader_profile,
        campaign_folder=str(state.get("campaign_name") or "main_attila"),
    )
    conv = [message for message in history if {message["sender"], message["recipient"]} == pair]
    with (court_lock if court_lock is not None else contextlib.nullcontext()):
        take_call_info()
        reply = plan_court_reply(
            **asdict(ai_settings),
            personality_prompt=pers,
            memory=memory,
            briefing=briefing,
            counterpart=sender,
            conversation=conv,
            timeout=timeout,
            session=court_session,
        )
    return reply, round(time.monotonic() - t0, 4), take_call_info()


def _read_and_recover_moves(
    *,
    faction_key: str,
    turn: int,
    step: int,
    briefing: dict[str, Any],
    orders: list[dict[str, Any]],
    batches: list[dict[str, Any]],
    acks: list[dict[str, Any]],
    memory_path: Path,
    terrain_map: TerrainMap | None,
    retries_used: set[int],
    attempted_moves: set[tuple[int, int, int]],
    timing: TurnTiming,
    before_order_write: Callable[[list[dict[str, Any]]], None] | None,
    after_execute_fn: Callable[..., str | None] | None,
    check_cancel: Callable[[], None] | None,
    movement_goals: dict | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    """Read back settled movement and dispatch at most one alternate per army."""
    moves = {o["cqi"]: o for o in orders if o.get("type") == "move_army"}
    if not moves:
        return [], None
    armies = {a["cqi"]: a for a in (briefing.get("our_faction") or {}).get("armies") or []}
    recruiting = {o["cqi"] for o in orders if o.get("type") == "recruit_unit"}
    dispatched = acknowledged_characters(batches, acks, *MOVEMENT_ACTIONS)
    # Per-action writer snapshots account for AP restored by a preceding DEFAULT order.
    before_by_cqi = {}
    sent_by_cqi: dict[int, list[tuple[int, int]]] = {}
    for batch, ack in zip(batches, acks):
        if batch["turn_phase"] != "immediate":
            continue
        results_by_index = {a.get("index", i): a for i, a in enumerate(ack.get("actions") or [], 1)}
        for index, action in enumerate(batch.get("actions") or [], 1):
            cqi = action.get("character_cqi")
            if action.get("type") not in MOVEMENT_ACTIONS or cqi not in moves:
                continue
            if action["type"] == "move_to":
                sent_by_cqi.setdefault(cqi, []).append((action["x"], action["y"]))
            before = (results_by_index.get(index, {}).get("before") or {}).get("character") or {}
            if cqi not in before_by_cqi and isinstance(before.get("movement_percent"), (int, float)):
                before_by_cqi[cqi] = {
                    **armies.get(cqi, {}), "x": before.get("x"), "y": before.get("y"),
                    "stance": str(before.get("stance") or "").removeprefix("MILITARY_FORCE_ACTIVE_STANCE_TYPE_"),
                    "movement_remaining_pct": 100 - before["movement_percent"],
                    "unit_count": before.get("unit_count"),
                }
    def observe(cqi: int, order: dict[str, Any], after: dict[str, Any] | None) -> dict[str, Any]:
        return move_readback(
            order, before_by_cqi.get(cqi, armies.get(cqi, {})), after,
            dispatched=cqi in dispatched, sent=sent_by_cqi.get(cqi, []),
        )

    with timing.measure("movement_readback", step=step) as span:
        positions, readback_id = read_move_positions(faction_key, turn, set(moves), diagnostics=span)
    outcomes = {cqi: observe(cqi, order, positions.get(cqi)) for cqi, order in moves.items()}
    route_briefing = briefing
    if movement_goals:
        own = briefing["our_faction"]
        route_briefing = {**briefing, "our_faction": {**own, "armies": [
            {**a, **{key: positions[a["cqi"]][key] for key in ("x", "y") if key in positions[a["cqi"]]}}
            if a["cqi"] in positions else a for a in own.get("armies") or []
        ]}}
    retries: list[dict[str, Any]] = []
    methods = {}
    reserved_retries: set[tuple[int, int]] = set()
    for cqi, order in moves.items():
        if order.get("terrain_fallback"):
            retries_used.add(cqi)
        if cqi in retries_used or cqi in recruiting:
            continue
        goal = (movement_goals or {}).get(cqi)
        if goal and goal.get("force_cqi") is not None and positions.get(cqi, {}).get("force_cqi") != goal["force_cqi"]:
            continue
        avoid = {(x, y) for attempted_cqi, x, y in attempted_moves if attempted_cqi == cqi} | reserved_retries | {
            tuple(o["to_xy"]) for other, o in outcomes.items() if other != cqi and o.get("to_xy")
        }
        candidate = outer_staging_retry(order, outcomes[cqi], goal, briefing, terrain_map, avoid=avoid) or recovery_order(
            order, armies.get(cqi, {}), outcomes[cqi], briefing, terrain_map,
            avoid=avoid,
        )
        if goal and candidate is None:
            # The requested destination is in attempted_moves even when only a waypoint went to the game.
            sent = {tuple(tile) for tile in outcomes[cqi]["dispatched_xy"]}
            candidate = next_goal_leg(order, armies[cqi], outcomes[cqi], route_briefing, terrain_map, avoid=sent)
        if candidate:
            retry, method = candidate
            tile = (retry["x"], retry["y"])
            if goal and (tile in reserved_retries or (terrain_map is not None and not retry.get("target_region_key")
                         and exposed_move_tile(terrain_map, briefing, tile))):
                continue
            reserved_retries.add(tile)
            methods[cqi] = method
            retries.append(retry)
            retries_used.add(cqi)
            attempted_moves.add((cqi, retry["x"], retry["y"]))

    blocker = None
    retry_readback_id = None
    retry_ids: list[str] = []
    if retries:
        if check_cancel:
            check_cancel()
        retry_batches = build_state_writer_batches(retries, faction_key, mid_turn=True)
        with timing.measure("movement_fallback_dispatch", step=step):
            retry_acks = submit_batches(
                retry_batches, timing=timing, timing_step=step, before_write=before_order_write,
            )
        retry_ids = [b["command_id"] for b in retry_batches]
        batches.extend(retry_batches)
        acks.extend(retry_acks)
        blocker = after_execute_fn(
            retries, settle.expected_changes(retries, retry_acks, player_key=None),
        ) if after_execute_fn else None
        if not blocker:
            with timing.measure("movement_fallback_readback", step=step) as span:
                retry_positions, retry_readback_id = read_move_positions(faction_key, turn, set(methods), diagnostics=span)
        else:
            retry_positions = {}
        retry_dispatches = acknowledged_characters(retry_batches, retry_acks, *MOVEMENT_ACTIONS)
        for retry in retries:
            cqi = retry["cqi"]
            first = outcomes[cqi]
            retry_sent = [tuple(tile) for tile in retry.get("waypoints") or [(retry["x"], retry["y"])]]
            last = move_readback(
                retry, before_by_cqi.get(cqi, armies.get(cqi, {})), retry_positions.get(cqi),
                dispatched=cqi in retry_dispatches, sent=retry_sent, retry_method=methods[cqi],
            )
            last["first_attempt"] = first
            outcomes[cqi] = last

    _write_movement_log(memory_path, {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(), "event": "movement_readback",
        "faction_key": faction_key, "turn": turn, "step": step,
        "readback_receipt_id": readback_id, "retry_command_ids": retry_ids,
        "retry_readback_receipt_id": retry_readback_id, "outcomes": list(outcomes.values()),
    })
    return list(outcomes.values()), blocker


def run_faction_turn(
    *,
    agent: str = config.AGENT,
    faction_key: str = config.FACTION_KEY,
    player_faction_key: str | None = config.PLAYER_FACTION_KEY,
    model: str | None = config.MODEL,
    thinking: str | None = config.THINKING,
    timeout: float = config.TIMEOUT_S,
    state_file: Path = DEFAULT_STATE_FILE,
    prompt_file: Path | None = None,
    memory_file: Path | None = None,
    refresh_state: bool = False,
    no_ai: bool = False,
    execute: bool = False,
    save_mem: bool = False,
    mid_turn: bool = False,
    retry_failed_builds: bool = True,
    max_steps: int = config.MAX_TURN_STEPS,
    incoming_offers: list[dict[str, Any]] | None = None,
    debug_reasons: bool | None = None,
    after_execute_fn: Callable[..., str | None] | None = None,
    chat_dir: Path | None = None,
    chat_recipients: set[str] | None = None,
    chat_profiles: dict[str, tuple[Path, Path]] | None = None,
    chat_ai_settings: dict[str, config.AISettings] | None = None,
    active_sessions: dict[str, TurnSession] | None = None,
    turn_contexts: dict[str, dict[str, Any]] | None = None,
    session_timeout_s: float | None = None,
    strategic_review: bool | None = None,
    strategic_stagger_offset: int = 0,
    defer_strategic_review: bool = False,
    ready_strategic_plan: tuple[int, str, dict[str, Any]] | None = None,
    imperial_mode: str | None = None,
    prewarmed_session: TurnSession | None = None,
    prepared_briefing: dict[str, Any] | None = None,
    defer_post_writes: bool = False,
    preloaded_state_briefing: tuple[dict[str, Any], dict[str, Any], bool] | None = None,
    preloaded_memory_updates: dict[str, Any] | None = None,
    precomputed_step1: dict[str, Any] | None = None,
    derived_cache: dict[str, Any] | None = None,
    preloaded_state: dict[str, Any] | None = None,
    court_sessions: dict[str, TurnSession] | None = None,
    court_locks: dict[str, threading.Lock] | None = None,
    ai_settings_override: config.AISettings | None = None,
    emperor_ai_override: config.AISettings | None = None,
    check_cancel: Callable[[], None] | None = None,
    before_order_write: Callable[[list[dict[str, Any]]], None] | None = None,
    include_faction_lore: bool = config.INCLUDE_FACTION_LORE,
    game_root: Path | None = None,
    timing: TurnTiming | None = None,
    audit: Callable[..., None] | None = None,
    building_shortlist: bool = False,
    turn_preparation: dict | None = None,
    preparation_hold: dict | None = None,
    after_early_diplomacy_fn: Callable[[list[dict[str, Any]]], str | None] | None = None,
    watched_factions: set[str] | None = None,
    directed_movement: bool = False,
    native_construction: bool = False,
) -> dict[str, Any]:
    """Run one strategic turn (with bounded intra-turn follow-up steps in one session).

    `native_construction`: Attila's own AI keeps building; the model sees no construction choices and
    its construct/repair/dismantle orders are refused.
    """
    timing = timing or TurnTiming()
    if not execute or no_ai:
        audit = None
    defaults = config.AISettings(agent, model, thinking)
    ai_settings = ai_settings_override or config.ai_for_faction(faction_key, defaults)
    if prompt_file is None:
        prompt_file = config.default_prompt_path(faction_key)
    if not prompt_file.is_file():
        raise FileNotFoundError(f"Personality prompt file not found: {prompt_file}")

    mem_path = memory_file or default_memory_path(faction_key)
    with timing.measure("memory_load"):
        memory = load_memory(mem_path, faction_key)

    prev_snap = memory.get("_prev_snapshot") if isinstance(memory.get("_prev_snapshot"), dict) else {}
    prev_treasury = prev_snap.get("treasury")
    if preloaded_state_briefing is not None:
        state, briefing, probe_ok = preloaded_state_briefing
        # The watcher loaded the live briefing with its own memory copy (e.g. a fresh trade probe cache).
        for key, value in (preloaded_memory_updates or {}).items():
            if value is None:
                memory.pop(key, None)
            else:
                memory[key] = value
        if isinstance(state.get("turn"), int) and sync_memory_for_turn(memory, int(state["turn"])):
            prev_snap = memory.get("_prev_snapshot") if isinstance(memory.get("_prev_snapshot"), dict) else {}
            prev_treasury = prev_snap.get("treasury")
    else:
        state, briefing, probe_ok = _load_and_probe_briefing(
            state_file,
            faction_key,
            courts=chat_profiles or (),
            player_faction_key=player_faction_key,
            incoming_offers=incoming_offers,
            refresh_state=refresh_state,
            memory=memory,
            imperial_mode_override=imperial_mode,
            prepared_briefing=prepared_briefing,
            derived_cache=derived_cache,
            preloaded_state=preloaded_state,
            include_leader_profile=include_faction_lore,
            timing=timing,
        )
    personality = _load_personality_text(
        prompt_file,
        faction_key,
        include_faction_lore=include_faction_lore,
        game_root=game_root,
        campaign_folder=str(state.get("campaign_name") or "main_attila"),
    )
    terrain_map = load_or_probe_terrain_map(state, refresh_state=False)
    if isinstance(prev_treasury, (int, float)) and isinstance((briefing.get("our_faction") or {}).get("treasury"), (int, float)):
        briefing["our_faction"]["treasury_change_last_turn"] = int(briefing["our_faction"]["treasury"]) - int(prev_treasury)
    if faction_key not in config.FACTION_AI and bool((briefing.get("our_faction") or {}).get("at_war_with")):
        ai_settings = _resolve_ai_override(
            ai_settings,
            model_override=config.WAR_MODEL,
            thinking_override=config.WAR_THINKING,
            only_when_matching=defaults,
        )
    turn_num = int(briefing.get("turn") or 0)
    note_unplayed_turns(memory, turn_num)
    if audit is not None:
        audit("turn_state", snapshot=observed_turn_state(state, faction_key),
              personality=prompt_file.name, include_faction_lore=include_faction_lore,
              **asdict(ai_settings))
    reconcile_delayed_attacks(memory, state, faction_key)
    memory = record_turn_observations(memory, briefing, turn=turn_num, state=state)
    show_unfinished_orders(memory, briefing)
    apply_ready_strategic_plan(memory, ready_strategic_plan, briefing)
    our_f = briefing.get("our_faction")
    if isinstance(our_f, dict) and not our_f.get("home_region") and memory.get("home_region"):
        our_f["home_region"] = memory["home_region"]
    saved_world_vassals = (
        prepared_briefing.get("world_vassals")
        if isinstance(prepared_briefing, dict) and isinstance(prepared_briefing.get("world_vassals"), dict)
        else None
    )
    def restore_briefing_context(refreshed: dict) -> None:
        for neighbor in refreshed.get("notable_factions") or []:
            links = (saved_world_vassals or {}).get(neighbor.get("key"))
            if isinstance(links, dict):
                for key in ("vassals", "vassal_of"):
                    if links.get(key) and not neighbor.get(key):
                        neighbor[key] = list(links[key])
        our = refreshed.get("our_faction") or {}
        if memory.get("home_region") and not our.get("home_region"):
            our["home_region"] = memory["home_region"]
        if isinstance(our_f, dict) and "treasury_change_last_turn" in our_f:
            our["treasury_change_last_turn"] = our_f["treasury_change_last_turn"]
        show_unfinished_orders(memory, refreshed, replaced={
            o.get("cqi") for o in valid_orders if o.get("type") in REPLACING_ORDERS
        })

    curr_snap = snapshot_from_briefing(briefing)
    shock_reason = detect_strategic_shock(prev_snap, curr_snap, turn=turn_num)
    run_strat, strat_trigger = should_run_strategic_review(
        memory,
        turn_num,
        stagger_offset=strategic_stagger_offset,
        shock_reason=shock_reason,
        explicit=strategic_review,
        execute=execute,
    )
    strategic_meta: dict[str, Any] | None = None
    if not no_ai and run_strat:
        if defer_strategic_review:
            strategic_meta = {
                "status": "deferred",
                "trigger": strat_trigger or "periodic",
                "turn": turn_num,
            }
        else:
            strat_ai = _resolve_ai_override(
                ai_settings,
                model_override=config.STRATEGIC_MODEL,
                thinking_override=config.STRATEGIC_THINKING,
            )
            try:
                with timing.measure("strategist_call") as strat_span:
                    strat_out = plan_strategic_review(
                        agent=strat_ai.agent,
                        personality_prompt=personality,
                        memory=memory,
                        briefing=hand_construction_to_native_ai(briefing) if native_construction else briefing,
                        model=strat_ai.model,
                        thinking=strat_ai.thinking,
                        timeout=max(float(timeout), config.STRATEGIC_TIMEOUT_S),
                        trigger_reason=strat_trigger or "periodic",
                        state=state,
                        terrain_map=terrain_map,
                    )
                strat_span.update(strat_out.get("call_info") or {})
                proposal = bind_strategic_plan(strat_out["plan"], memory, briefing)
                accept_strategic_plan(
                    memory,
                    proposal,
                    briefing,
                    turn=turn_num,
                    trigger_reason=strat_trigger or "periodic",
                )
                strategic_meta = {
                    "status": "updated",
                    "trigger": strat_trigger,
                    "turn": turn_num,
                    "model": strat_ai.model,
                    "thinking": strat_ai.thinking,
                    "prompt_chars": len(strat_out["prompt"]),
                    "plan": memory.get("strategic_plan"),
                }
            except (OSError, ValueError, RuntimeError, TimeoutError, subprocess.SubprocessError) as exc:
                print(
                    f"[run_turn] strategic review failed cleanly on turn {turn_num} ({exc}); continuing tactical turn.",
                    file=sys.stderr,
                )
                strategic_meta = {
                    "status": "error",
                    "trigger": strat_trigger,
                    "turn": turn_num,
                    "model": strat_ai.model,
                    "thinking": strat_ai.thinking,
                    "error": str(exc),
                }
    court_profiles = {
        key: profile for key, profile in (chat_profiles or {}).items()
        if key != faction_key and key != (player_faction_key or state.get("player_faction"))
    }
    court_settings = {
        key: (chat_ai_settings or {}).get(key) or config.ai_for_faction(key, defaults)
        for key in court_profiles
    }
    recipients = (set(chat_recipients or ()) | court_profiles.keys()) - {faction_key}
    briefing, inbox, _inbox_sig = attach_chat_context(
        briefing,
        chat_dir=chat_dir,
        faction_key=faction_key,
        player_faction_key=player_faction_key,
        turn_num=turn_num,
        since_court_turn=int(memory.get("last_turn") or 0),
        include_court_chat=bool(court_profiles),
    )
    court_history = list(briefing.get("diplomatic_court_chat") or [])

    imperial_mode = resolve_imperial_mode(faction_key, briefing, override_mode=imperial_mode)
    recommendations = (turn_preparation or {}).get("building_recommendations")
    recommendations = recommendations[:5] if isinstance(recommendations, list) else []
    movement_goals = current_goals(memory.get("_movement_goals") or {}, briefing) if directed_movement else {}

    def prompt_view(current: dict) -> dict:
        if turn_preparation is not None:
            view = build_tactical_split_briefing(current, recommendations)
        elif building_shortlist:
            view = shortlist_buildings(current, recommendations)
        else:
            view = current
        if imperial_mode == "hybrid":
            view = build_hybrid_briefing(view, terrain_map=terrain_map)
        if native_construction:
            view = hand_construction_to_native_ai(view)
        if directed_movement:
            view = {**view, "directed_movement": True, "ongoing_marches": list(movement_goals.values())}
        return view

    if no_ai:
        preview_briefing = prompt_view(briefing)
        return {
            "status": "no_ai_preview",
            **asdict(ai_settings),
            "imperial_mode": imperial_mode,
            "faction_key": faction_key,
            "turn": briefing.get("turn"),
            "briefing": preview_briefing,
            "memory": memory,
            "timing": timing.spans,
            "prompt": build_turn_prompt(personality, memory, preview_briefing, debug_reasons=debug_reasons,
                                        chat_recipients=recipients),
        }

    step_limit = 1 if imperial_mode == "council" else max(1, int(max_steps))
    valid_orders: list[dict[str, Any]] = []
    rejected_orders: list[dict[str, Any]] = []
    batches: list[dict[str, Any]] = []
    acks: list[dict[str, Any]] = []
    immediate_results: list[dict[str, Any]] = []
    unrecorded_deal_outcomes: list[dict[str, Any]] = []
    auto_peace_tried: set[str] = set()
    new_locked_slots: dict[str, str] = {}
    new_busy_slots: set[str] = set()
    turn_constructing_slots: set[str] = (
        {str(k) for k, v in prepared_briefing["constructing_slots"].items() if v}
        if isinstance(prepared_briefing, dict) and isinstance(prepared_briefing.get("constructing_slots"), dict)
        else set()
    )
    followup_triggers: list[str] = []

    executed_builds_all: list[dict[str, Any]] = []
    executed_repairs_all: list[tuple[str, int]] = []
    executed_dismantles_all: list[tuple[str, int]] = []
    attempted_deals: set[tuple[str, tuple[str, ...], int, int]] = set()
    attempted_moves: set[tuple[int, int, int]] = set()
    movement_retries_used: set[int] = set()
    # Distance walked this turn per army; the game reports any moved army as spent (live probes 1 Dec 2026).
    walked_tiles: dict[int, float] = {}
    ap_per_turn: dict[int, float] = {}
    movement_exhausted: set[int] = set()
    recruits_already_queued: dict[int, int] = {}
    done_city_slots: set[tuple[str, int, str]] = set()
    committed_cqis: dict[int, dict[str, Any]] = {}
    treasury_delta_offline = 0

    build_retry_attempted = False
    first_thought_summary: Any = None
    final_memory_update: dict[str, Any] | None = None
    latest_diplomacy_policy: dict[str, Any] | None = None
    steps_executed = 0
    current_briefing = briefing
    treasury_at_hold = (briefing.get("our_faction") or {}).get("treasury")  # before any order of ours is paid
    current_state = state
    combat_history: list[dict[str, Any]] = []
    movement_history: list[dict[str, Any]] = []
    remaining_triggers: list[str] = []
    session_kind = "fallback"
    session = None
    planning: list[dict[str, Any]] = []
    court_briefing_cache: dict[str, dict[str, Any]] = {}
    mailbox_messages: list[tuple[str, str]] = []
    seen_messages: set[tuple[str, str]] = set()
    sent_messages: list[dict[str, Any]] = []
    # Agy's stream has a total lifetime tied to the planning budget unless raised for persistent sessions.
    live_chat = execute and chat_dir is not None and bool(court_profiles)
    map_bytes = len(str(briefing.get("ascii_map") or "").encode("utf-8"))

    early_blocker = None
    early_orders = (turn_preparation or {}).get("orders")
    verified_preparation = (
        execute and mid_turn and refresh_state and probe_ok and turn_num > 0
        and state.get("turn") == turn_num and state.get("is_player_turn") is False
        and (prepared_briefing or {}).get("early_diplomacy_held_guard") is True
        and matches_held_turn(preparation_hold or {}, faction_key, turn_num)
    )
    if isinstance(early_orders, list) and verified_preparation:
        deferred_targets = set(court_profiles) | (watched_factions or set()) | {
            key for key in (player_faction_key, state.get("player_faction")) if isinstance(key, str)
        }
        deferred_targets.update(f["key"] for f in state.get("factions") or [] if f.get("is_human") and f.get("key"))
        selected, deferred = choose_early_deals(early_orders, briefing, memory, deferred_targets=deferred_targets, turn=turn_num)
        early_valid, early_rejected = validate_orders(selected, briefing, terrain_map=terrain_map)
        rejected_orders.extend(early_rejected)
        early_batches = build_state_writer_batches(early_valid, faction_key, mid_turn=True)
        early_results: list[dict] = []
        early_acks: list[dict] = []
        if early_batches:
            for batch in early_batches:
                for action in batch["actions"]:
                    action["expected_held_turn"] = turn_num
            if check_cancel is not None:
                check_cancel()
            # Suppress same-turn resubmission even if the receipt is lost after publication.
            attempted_deals.update(sig for o in early_valid if (sig := deal_signature(o)) is not None)
            if audit is not None:
                audit("early_diplomacy_prepared", commands=early_batches, rejected=early_rejected, deferred=deferred)
            with timing.measure("early_diplomacy_dispatch") as span:
                try:
                    early_acks = submit_batches(early_batches, timing=timing, before_write=before_order_write)
                except TimeoutError as exc:
                    span.update(status="receipt_timeout", error=str(exc))
                    early_acks = []
            valid_orders.extend(early_valid)
            batches.extend(early_batches)
            acks.extend(early_acks)
            matched_acks = [ack for ack in early_acks if matches_held_turn(ack.get("after") or {}, faction_key, turn_num)]
            immediate_results.extend(_extract_immediate_results(matched_acks))
            early_results = _collect_deal_outcomes(matched_acks, early_valid)
            unrecorded_deal_outcomes.extend(early_results)
            if any(
                snap.get("turn_number") != turn_num or snap.get("active_faction") != faction_key
                or snap.get("is_player_turn") is True
                for ack in early_acks if (snap := ack.get("after")) and isinstance(snap, dict)
            ):
                if audit is not None:
                    audit("early_diplomacy_hold_changed", receipts=early_acks)
                raise RuntimeError("Held faction changed during early diplomacy.")
            settle_early = after_early_diplomacy_fn or after_execute_fn
            if settle_early is not None:
                early_blocker = settle_early(early_valid)
            if not early_blocker and (len(early_results) < len(early_valid) or any(
                not (d["rejected_by_target"] or d["unavailable"]) for d in early_results
            )):
                refreshed_state, refreshed, _ = _load_and_probe_briefing(
                    state_file, faction_key, courts=court_profiles,
                    player_faction_key=player_faction_key, incoming_offers=incoming_offers,
                    refresh_state=True, locked_slots=memory.get("locked_slots"),
                    busy_slots=active_busy_slots(memory, turn_num), imperial_mode_override=imperial_mode,
                    prepared_briefing={
                        key: prepared_briefing[key]
                        for key in ("buildable_meta", "buildable_by_slot", "buildable_cost_by_slot", "unbuilt_locked_slots", "constructing_slots", "finance")
                        if prepared_briefing is not None and key in prepared_briefing
                    },
                    include_leader_profile=include_faction_lore, timing=timing, memory=memory,
                    previous_trade_state=state if all("trade_agreement" not in o["actions"] for o in early_valid) else None,
                )
                if refreshed_state.get("turn") != turn_num or refreshed_state.get("is_player_turn") is not False:
                    raise RuntimeError("Faction turn changed while refreshing early diplomacy.")
                restore_briefing_context(refreshed)
                refreshed, _, _ = attach_chat_context(
                    refreshed, chat_dir=chat_dir, faction_key=faction_key, player_faction_key=player_faction_key,
                    turn_num=turn_num, since_court_turn=int(memory.get("last_turn") or 0),
                    include_court_chat=bool(court_profiles),
                )
                current_state, current_briefing = refreshed_state, refreshed
        statuses = {d["target"]: ("accepted" if d["accepted"] else "rejected" if d["rejected_by_target"]
                                  else "unavailable" if d["unavailable"] else "unconfirmed") for d in early_results}
        early_context = {
            "attempted": [{"target": o["target_faction_key"], "actions": o["actions"],
                           "status": statuses.get(o["target_faction_key"], "unconfirmed")} for o in early_valid],
            "rejected": early_rejected,
            "suggestions": [o for o in deferred if o["target_faction_key"] not in {v["target_faction_key"] for v in early_valid}],
        }
        if any(early_context.values()):
            current_briefing = {**current_briefing, "early_diplomacy": early_context}
        if audit is not None:
            audit("early_diplomacy_result", **early_context, receipts=early_acks)
    elif isinstance(early_orders, list) and audit is not None:
        audit("early_diplomacy_skipped", reason="held faction, live state, or writer guard unverified")

    old_session = active_sessions.pop(faction_key, None) if active_sessions is not None else None

    turn_system_prompt = (
        None
        if imperial_mode == "council"
        else build_turn_system_prompt(
            personality,
            debug_reasons=debug_reasons,
            directed_movement=directed_movement,
            split_tactical=(turn_preparation is not None),
            native_construction=native_construction,
        )
    )

    def _prewarmed_usable(sess: Any) -> bool:
        if sess is None or imperial_mode == "council" or not sess.is_alive:
            return False
        is_stale_fn = getattr(sess, "is_stale", None)
        if callable(is_stale_fn) and is_stale_fn():
            return False
        matches_fn = getattr(sess, "matches_config", None)
        if callable(matches_fn) and not matches_fn(
            agent=ai_settings.agent,
            model=ai_settings.model,
            thinking=ai_settings.thinking,
            system_prompt=turn_system_prompt,
        ):
            return False
        return True

    def session_options() -> dict[str, Any]:
        options: dict[str, Any] = {
            **asdict(ai_settings),
            "timeout": timeout,
            "steps_budget": step_limit,
            "session_timeout_s": session_timeout_s,
            "reuse_context": not (live_chat and ai_settings.agent == "agy" and session_timeout_s is None),
        }
        if turn_system_prompt is not None:
            options["system_prompt"] = turn_system_prompt
            options["workdir_key"] = faction_key
        return options

    draft = precomputed_step1 if (precomputed_step1 or {}).get("mode") in ("review", "shadow", "economy", "early") else None
    if draft is not None and draft["mode"] == "shadow":
        precomputed_step1 = None  # the draft keeps its own session; this turn is planned as usual

    model_error: str | None = None
    keep_open = execute and active_sessions is not None
    with contextlib.ExitStack() as stack:
        spec_sess = precomputed_step1.get("session") if isinstance(precomputed_step1, dict) else None
        if spec_sess is not None and (imperial_mode == "council" or not spec_sess.is_alive):
            spec_sess.close()
            spec_sess = None
            precomputed_step1 = None
            draft = None if draft is not None and draft["mode"] != "shadow" else draft
        rolling_reused_turn = False
        rolling_prev_state = None
        if spec_sess is not None:
            if old_session is not None and old_session is not spec_sess:
                old_session.close()
                old_session = None
            if prewarmed_session is not None and prewarmed_session is not spec_sess:
                prewarmed_session.close()
            active_turn_session = spec_sess
        else:
            cand_roll = getattr(old_session, "_rolling_state", None) if old_session is not None else None
            faction_count_est = max(1, len(chat_profiles) + 1) if chat_profiles else 1
            if (
                imperial_mode != "council"
                and draft is None
                and rolling_session.can_reuse(
                    cand_roll,
                    agent=ai_settings.agent,
                    model=ai_settings.model,
                    thinking=ai_settings.thinking,
                    system_prompt=turn_system_prompt,
                    turn_num=turn_num,
                    faction_count=faction_count_est,
                )
            ):
                if prewarmed_session is not None and prewarmed_session is not old_session:
                    prewarmed_session.close()
                active_turn_session = old_session
                rolling_reused_turn = True
                rolling_prev_state = cand_roll
            else:
                if old_session is not None:
                    old_session.close()
                    old_session = None
                if prewarmed_session is not None and not _prewarmed_usable(prewarmed_session):
                    prewarmed_session.close()
                    prewarmed_session = None
                if prewarmed_session is not None:
                    active_turn_session = prewarmed_session
                else:
                    active_turn_session = TurnSession(**session_options())
        session = stack.enter_context(active_turn_session)
        session_kind = "imperial_council" if imperial_mode == "council" else session.session_kind
        uses_split_system = bool(getattr(session, "uses_custom_system_prompt", False))
        with timing.measure("initial_prompt_build"):
            prompt_briefing = prompt_view(current_briefing)
            shown_live = rolling_session.capture_snapshot(prompt_briefing)
            # What this session knows of the map: next turn's "unchanged" parts are compared with it. A draft saw an older map.
            shown = precomputed_step1["shown"] if spec_sess is not None and "shown" in precomputed_step1 else shown_live
            map_bytes = len(str(prompt_briefing.get("ascii_map") or "").encode("utf-8"))
            if imperial_mode == "council":
                full_initial_prompt = ""
            elif uses_split_system:
                full_initial_prompt = build_turn_user_prompt(
                    memory,
                    prompt_briefing,
                    debug_reasons=debug_reasons,
                    chat_recipients=recipients,
                )
            else:
                full_initial_prompt = build_turn_prompt(
                    personality,
                    memory,
                    prompt_briefing,
                    debug_reasons=debug_reasons,
                    chat_recipients=recipients,
                )
            if rolling_reused_turn and rolling_prev_state is not None:
                diff_briefing, _roll_stats = rolling_session.apply_rolling_diff(prompt_briefing, rolling_prev_state)
                initial_prompt = (
                    rolling_session.rolling_continuation_header(turn_num, prev_note=rolling_prev_state.prev_note)
                    + build_turn_user_prompt(
                        memory,
                        diff_briefing,
                        debug_reasons=debug_reasons,
                        chat_recipients=recipients,
                    )
                )
            else:
                initial_prompt = full_initial_prompt
        review_prompt: str | None = None
        checked: dict[str, Any] | None = None  # army check that already ran during Attila's start of the turn
        late: dict[str, Any] = {}
        two_part = draft if draft is not None and draft["mode"] == "economy" else None
        early = draft if draft is not None and draft["mode"] == "early" else None
        economy_orders: list[dict[str, Any]] = []
        economy_waiting: list[dict[str, Any]] = []

        def army_prompt(current: dict[str, Any], gold: int, *, new_session: bool) -> str:
            text = two_part_turn.build_military_prompt(
                two_part_turn.turn_facts(memory, prompt_view(current), recipients), gold=gold, sent=economy_orders,
                waiting=economy_waiting, skipped=economy_skipped, part_one=None if new_session else two_part["part_one"],
            )
            return f"{turn_system_prompt}\n\n{text}" if new_session and not uses_split_system else text

        if two_part is not None:
            turn_system_prompt = two_part["system_prompt"]
            with timing.measure("economy_orders_check"):
                economy_orders, economy_waiting, economy_skipped, army_gold = settle_economy_orders(
                    two_part["plan"], current_briefing, terrain_map=terrain_map,
                )
                initial_prompt = army_prompt(current_briefing, army_gold, new_session=False)
            if audit is not None:
                audit("economy_orders", prompt=two_part["initial_prompt"], system_prompt=turn_system_prompt,
                      plan=two_part["plan"], seconds=two_part["seconds"], usage=two_part["usage"],
                      talk_seconds=two_part["talk_seconds"], sent=economy_orders, waiting=economy_waiting, skipped=economy_skipped,
                      army_gold=army_gold)
        elif early is not None:
            with timing.measure("draft_comparison"):
                settled = settle_early_draft(
                    early, current_briefing, prompt_facts(memory, prompt_briefing), terrain_map=terrain_map,
                    movement_goals=movement_goals if directed_movement else None, native_construction=native_construction,
                    busy_slots=turn_constructing_slots,
                )
            economy_orders, economy_waiting, review_prompt = settled["economy"], settled["waiting"], settled["prompt"]
            audited_economy_orders = list(economy_orders)
            if (
                execute
                and mid_turn
                and early.get("check") is not None
                and not early["check"].done()
                and economy_orders
            ):
                early_city = [
                    o for o in economy_orders
                    if isinstance(o, dict) and o.get("type") in ("construct_building", "repair_building", "dismantle_building")
                ]
                if early_city:
                    pre_valid, pre_rejected = validate_orders(
                        early_city, current_briefing, terrain_map=terrain_map, native_construction=native_construction,
                    )
                    rejected_orders.extend(pre_rejected)
                    pre_batches = (
                        build_state_writer_batches(pre_valid, faction_key, mid_turn=mid_turn) if pre_valid else []
                    )
                    if pre_batches:
                        pre_publish = before_order_write
                        if audit is not None:
                            def pre_publish(commands: list[dict[str, Any]]) -> None:
                                if before_order_write is not None:
                                    before_order_write(commands)
                                audit("writer_publish_attempt", step=1, purpose="early_economy", commands=commands)
                        pre_opts = {"before_write": pre_publish} if pre_publish is not None else {}
                        with timing.measure("early_economy_dispatch", step=1) as span:
                            span["batches"] = len(pre_batches)
                            pre_acks = submit_batches(pre_batches, timing=timing, timing_step=1, **pre_opts)
                        if audit is not None:
                            audit("writer_receipts", step=1, purpose="early_economy", receipts=pre_acks)
                        pre_imm = _extract_immediate_results(pre_acks)
                        own_reg_map = {
                            r["key"]: r for r in ((current_briefing.get("our_faction") or {}).get("regions") or [])
                            if r.get("key")
                        }
                        pre_ok_b, pre_fail_b, pre_locked, pre_busy = _collect_build_outcomes(
                            pre_acks, pre_valid, own_reg_map,
                            existing_busy_slots=(active_busy_slots(memory, turn_num) | new_busy_slots),
                            engine_buildables=(prepared_briefing or {}).get("buildable_by_slot"),
                        )
                        pre_ok_r, pre_fail_r = _collect_repair_outcomes(pre_acks, pre_valid)
                        pre_ok_d = _collect_dismantle_outcomes(pre_acks, pre_valid)
                        for rep in pre_fail_r:
                            rep_msg = str(rep.get("message") or "").lower()
                            if (
                                ("active project" in rep_msg or "already under construction" in rep_msg)
                                and rep.get("region_key")
                                and isinstance(rep.get("slot_index"), int)
                            ):
                                pre_busy.add(f"{rep['region_key']}:{rep['slot_index']}")
                        valid_orders.extend(pre_valid)
                        batches.extend(pre_batches)
                        acks.extend(pre_acks)
                        immediate_results.extend(pre_imm)
                        new_locked_slots.update(pre_locked)
                        new_busy_slots.update(pre_busy)
                        for d_rk, d_sidx in pre_ok_d:
                            d_slot_tag = f"{d_rk}:{d_sidx}"
                            new_busy_slots.discard(d_slot_tag)
                            turn_constructing_slots.discard(d_slot_tag)
                            new_locked_slots.pop(d_slot_tag, None)
                        executed_builds_all.extend(pre_ok_b)
                        executed_repairs_all.extend(pre_ok_r)
                        executed_dismantles_all.extend(pre_ok_d)
                        for o in pre_valid:
                            if o.get("region_key") is not None and isinstance(o.get("slot_index"), int):
                                done_city_slots.add((str(o["region_key"]), int(o["slot_index"]), str(o.get("type") or "")))
                        repair_cost_by_slot = {
                            (str(rk), int(opt["slot_index"])): int(opt.get("estimated_cost") or 0)
                            for rk, reg in own_reg_map.items()
                            for opt in (reg.get("repair_options") or [])
                            if isinstance(opt, dict) and isinstance(opt.get("slot_index"), int)
                        }
                        spent_pre = sum(int(b.get("cost") or 0) for b in pre_ok_b) + sum(
                            repair_cost_by_slot.get((rk, sidx), 0) for rk, sidx in pre_ok_r
                        )
                        own_b = current_briefing.get("our_faction")
                        if isinstance(own_b, dict) and isinstance(own_b.get("treasury"), (int, float)):
                            own_b["treasury"] = max(0, int(own_b["treasury"]) - spent_pre)
                    economy_orders = [o for o in economy_orders if o not in early_city]
            if early.get("check") is not None:
                try:
                    with timing.measure("early_check_wait") as check_span:
                        checked = early["check"].result(timeout=max(5.0, config.provider_timeout(ai_settings.agent, timeout)))
                        if checked["usage"]:
                            check_span["usage"] = checked["usage"]
                    if checked["note"]:  # written on the map of the check: name the orders that were really skipped
                        checked["note"] = front_checks.drafting_session_note(
                            checked["review"], checked["impossible"], settled["skipped"])
                    late = settle_early_check(checked, settled, prompt_facts(memory, prompt_briefing), current_briefing)
                    settled["army_plan"], review_prompt = late["army_plan"], checked["prompt"]
                    if audit is not None:
                        audit("early_check", answer=checked["review"], seconds=checked["seconds"], usage=checked["usage"],
                              late_changes=late["changes"], late_impossible=late["impossible"], late_prompt=late["prompt"],
                              fronts=checked["fronts"])
                except Exception as exc:  # noqa: BLE001 - the check is asked again on the map of this moment
                    checked, late = None, {}
                    if not early["check"].done():
                        session.close()  # still busy with the early check: a fresh session plans the turn
                    print(f"[run_turn] {faction_key}: no early army check ({exc}); checking now.", file=sys.stderr)
                    if audit is not None:
                        audit("early_check", error=f"{type(exc).__name__}: {exc}")
            if audit is not None:
                audit("early_draft", prompt=early["initial_prompt"], plan=early["plan"], seconds=early["seconds"],
                      usage=early["usage"], talk_seconds=early["talk_seconds"], answers_read=early["answers_read"],
                      sent=audited_economy_orders, waiting=economy_waiting,
                      skipped=settled["skipped"], impossible_army_orders=settled["impossible"], army_gold=settled["gold"])
        elif draft is not None:
            with timing.measure("draft_comparison"):
                review_prompt = draft_review_prompt(
                    draft, current_briefing, prompt_facts(memory, prompt_briefing), terrain_map=terrain_map,
                    movement_goals=movement_goals if directed_movement else None, native_construction=native_construction,
                )
        for message in ((two_part or early or {}).get("plan") or {}).get("diplomatic_messages") or []:
            recipient, text = (message.get("recipient"), message.get("text")) if isinstance(message, dict) else (None, None)
            if not isinstance(text, str) or not text.strip() or recipient not in recipients:
                continue
            seen_messages.add((recipient, text.strip()))
            if text.strip() not in draft["letters"].get(recipient, []):
                mailbox_messages.append((recipient, text.strip()))
        shadow_result: dict[str, Any] = {}
        shadow_thread: threading.Thread | None = None
        if draft is not None and draft["mode"] == "shadow":
            def run_shadow_review(prompt: str | None = review_prompt) -> None:
                started = time.monotonic()
                try:
                    review = draft["session"].plan_prompt(prompt)["plan"] if prompt else {"keep_draft": True, "orders": []}
                    shadow_result.update(review=review, merged=apply_review(draft["plan"], review),
                                         usage=draft["session"].last_usage)
                except _MODEL_ERRORS as exc:
                    shadow_result["error"] = str(exc)
                finally:
                    shadow_result["seconds"] = round(time.monotonic() - started, 2)
                    draft["session"].close()

            shadow_thread = threading.Thread(target=run_shadow_review, name="shadow_review", daemon=True)
            shadow_thread.start()
        dump_dir = os.environ.get("ATTILA_PROMPT_DUMP_DIR")
        if dump_dir and initial_prompt:
            try:
                dp = Path(dump_dir)
                dp.mkdir(parents=True, exist_ok=True)
                dump_text = (
                    f"=== SYSTEM PROMPT ===\n{turn_system_prompt}\n\n=== USER PROMPT ===\n{initial_prompt}"
                    if (uses_split_system and turn_system_prompt)
                    else initial_prompt
                )
                (dp / f"turn{turn_num}_{faction_key}.txt").write_text(dump_text, encoding="utf-8")
            except OSError:
                pass
        next_prompt = initial_prompt

        def ask_model(prompt: str, whole_prompt: Callable[[], str]) -> dict[str, Any]:
            """One retry in a fresh session, which needs the whole context again. Orders are never resent."""
            nonlocal session
            try:
                return session.plan_prompt(prompt)["plan"]
            except _MODEL_ERRORS as exc:
                if is_usage_limit(str(exc)):
                    raise ModelUnavailableError(str(exc)) from exc
                print(f"[run_turn] {faction_key}: the AI app failed ({exc}); trying once more.", file=sys.stderr)
                if audit is not None:
                    audit("model_retry", step=step, error=str(exc))
            session.close()
            time.sleep(MODEL_RETRY_DELAY_S)
            if check_cancel is not None:
                check_cancel()
            session = stack.enter_context(TurnSession(**session_options()))
            try:
                return session.plan_prompt(whole_prompt())["plan"]
            except _MODEL_ERRORS as exc:
                raise ModelUnavailableError(str(exc)) from exc

        for step in range(1, 1 if early_blocker else step_limit + 1):
            if check_cancel is not None:
                check_cancel()
            if model_error is not None:
                break
            steps_executed = step
            if imperial_mode == "council" and step == 1:
                emperor_ai = emperor_ai_override or resolve_emperor_ai(faction_key, ai_settings)
                with timing.measure("council_calls", step=step):
                    try:
                        plan, council_entries, council_dumps = run_council_step(
                            faction_key=faction_key,
                            personality_prompt=personality,
                            memory=memory,
                            briefing=prompt_view(current_briefing),
                            gov_ai=ai_settings,
                            emperor_ai=emperor_ai,
                            terrain_map=terrain_map,
                            timeout=timeout,
                            debug_reasons=bool(debug_reasons),
                            chat_recipients=recipients,
                        )
                    except _MODEL_ERRORS as exc:
                        raise ModelUnavailableError(str(exc)) from exc
                planning.extend(council_entries)
                if audit is not None:
                    audit("council_result", step=step, prompts=council_dumps, calls=council_entries, plan=plan)
                if dump_dir:
                    try:
                        dp = Path(dump_dir)
                        dp.mkdir(parents=True, exist_ok=True)
                        for role_k, ptext in council_dumps.items():
                            safe_role = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in role_k)
                            (dp / f"turn{turn_num}_{faction_key}_{safe_role}.txt").write_text(ptext, encoding="utf-8")
                    except OSError:
                        pass
            else:
                request_prompt = next_prompt
                if step > 1 and checked is not None and checked["note"]:
                    request_prompt = checked["note"] + request_prompt  # what the drafting session was not asked about
                if live_chat and step > 1 and not session.uses_native_session:
                    step_b = prompt_view(current_briefing)
                    refreshed_prompt = build_turn_prompt(
                        personality, memory, {**step_b, "diplomatic_court_chat": court_history},
                        debug_reasons=debug_reasons, chat_recipients=recipients,
                    )
                    request_prompt = f"{refreshed_prompt}\n\n{next_prompt}"
                step_context = request_prompt
                exchanges: list[dict[str, Any]] = []
                max_court = max(1, int(config.MAX_COURT_ROUNDS) + 1)
                for _court_round in range(max_court):
                    if (
                        step == 1
                        and _court_round == 0
                        and isinstance(precomputed_step1, dict)
                        and precomputed_step1.get("mode") == "hit"
                        and isinstance(precomputed_step1.get("plan"), dict)
                    ):
                        plan = precomputed_step1["plan"]
                        planning.append({
                            "seconds": 0.0,
                            "speculative_hit": True,
                            "speculative_saved_seconds": precomputed_step1.get("seconds"),
                            "prompt_bytes": len(str(precomputed_step1.get("initial_prompt") or "").encode("utf-8")),
                            "initial_map_bytes": map_bytes,
                        })
                        if audit is not None:
                            audit("model_result", step=step, round=_court_round + 1, source="speculative", plan=plan)
                    else:
                        reviewing = step == 1 and _court_round == 0 and draft is not None and draft["mode"] in ("review", "early")
                        if reviewing and review_prompt is not None:
                            request_prompt = review_prompt
                        elif (
                            step == 1
                            and _court_round == 0
                            and isinstance(precomputed_step1, dict)
                            and precomputed_step1.get("mode") == "replan"
                            and isinstance(precomputed_step1.get("replan_prompt"), str)
                        ):
                            request_prompt = precomputed_step1["replan_prompt"]
                        if audit is not None:
                            req_extra = (
                                {"system_prompt": turn_system_prompt}
                                if (step == 1 and _court_round == 0 and uses_split_system and turn_system_prompt)
                                else {}
                            )
                            audit("model_request", step=step, round=_court_round + 1, prompt=request_prompt, **req_extra)
                        plan_started = time.monotonic()
                        by_fronts: dict[str, Any] | None = None
                        if config.FRONT_FOLLOWUPS and step > 1 and _court_round == 0 and checked is not None and checked["crew"]:
                            try:
                                with timing.measure("front_followup", step=step) as front_span:
                                    by_fronts = front_followup(checked, delta, session, step=step, max_steps=step_limit)
                                    if by_fronts is not None and by_fronts["usage"]:
                                        front_span["usage"] = by_fronts["usage"]
                            except Exception as exc:  # noqa: BLE001 - the drafting session decides instead
                                print(f"[run_turn] {faction_key}: front agents failed after step {step - 1} ({exc}).", file=sys.stderr)
                            if by_fronts is not None:
                                # In case the drafting session is asked later in this turn.
                                checked["note"] += (f"{next_prompt}\n\nYour front commanders answered this with: "
                                                    f"{json.dumps(by_fronts['plan']['orders'])}\n\n")
                                if audit is not None:
                                    audit("front_followup", step=step, fronts=by_fronts["log"])

                        def whole_prompt() -> str:
                            nonlocal reviewing_draft, early, shown
                            if step == 1:
                                shown = shown_live
                                if not exchanges:  # after a talk `plan` holds army orders only: the drafted economy stays
                                    early = None
                                if checked is not None:
                                    checked["crew"] = None  # the front agents only know the old draft
                            reviewing_draft = False  # a fresh session never saw the draft: it plans the turn itself
                            if two_part is not None:
                                gold = army_gold if step == 1 else int((current_briefing.get("our_faction") or {}).get("treasury") or 0)
                                context = army_prompt(current_briefing, gold, new_session=True)
                                context += f"\n\n{next_prompt}" if step > 1 else ""
                                return f"{context}\n\n{build_court_followup_prompt(exchanges, plan)}" if exchanges else context
                            context = full_initial_prompt
                            if step > 1:
                                view = {**prompt_view(current_briefing), "diplomatic_court_chat": court_history}
                                shown = rolling_session.capture_snapshot(view)
                                options = {"debug_reasons": debug_reasons, "chat_recipients": recipients}
                                context = (
                                    build_turn_user_prompt(memory, view, **options) if uses_split_system
                                    else build_turn_prompt(personality, memory, view, **options)
                                ) + f"\n\n{next_prompt}"
                            return f"{context}\n\n{build_court_followup_prompt(exchanges, plan)}" if exchanges else context

                        prev_draft = plan if exchanges and isinstance(plan, dict) else None
                        reviewing_draft = reviewing
                        try:
                            with timing.measure("tactical_model_call", step=step) as model_span:
                                if reviewing and checked is not None and late["prompt"] is None:
                                    plan, usage = checked["review"], None  # counted in early_check_wait
                                elif reviewing and checked is not None:
                                    settled["army_plan"] = late["corrected"]
                                    plan = ask_model(late["prompt"], whole_prompt)
                                    checked["note"] = ""
                                    if reviewing_draft:
                                        plan = {**plan, "diplomatic_messages": [
                                            *(checked["review"].get("diplomatic_messages") or []),
                                            *(plan.get("diplomatic_messages") or []),
                                        ]}
                                    usage = getattr(session, "last_usage", None)
                                elif reviewing and review_prompt is None:
                                    plan, usage = {"keep_draft": True, "orders": []}, None  # nothing changed
                                elif by_fronts is not None:
                                    plan, usage = by_fronts["plan"], by_fronts["usage"]
                                else:
                                    plan = ask_model(request_prompt, whole_prompt)
                                    usage = getattr(session, "last_usage", None)
                                    if checked is not None:
                                        checked["note"] = ""
                                if isinstance(usage, dict) and usage and by_fronts is None:
                                    model_span["usage"] = usage
                        except ModelUnavailableError as exc:
                            model_error = str(exc)
                            if exchanges:
                                break  # the plan made before the talk still stands
                            if step == 1 and not valid_orders:
                                raise
                            plan = None
                            break
                        if reviewing_draft:
                            plan = apply_review(draft["plan"], plan) if early is None else apply_review(
                                settled["army_plan"], {**plan, "orders": two_part_turn.part_orders(plan.get("orders"), economy=False)},
                            )
                        elif prev_draft is not None and isinstance(plan, dict) and plan.get("keep_draft") is True:
                            merged_mem = prev_draft.get("memory_update")
                            if isinstance(plan.get("memory_update"), dict):
                                merged_mem = {**(merged_mem if isinstance(merged_mem, dict) else {}), **plan["memory_update"]}
                            plan = {
                                **prev_draft,
                                "orders": plan["orders"] if plan.get("orders") else prev_draft["orders"],
                                "thought_summary": plan.get("thought_summary") or prev_draft.get("thought_summary"),
                                "memory_update": merged_mem,
                                "diplomacy_policy": plan.get("diplomacy_policy") or prev_draft.get("diplomacy_policy"),
                                "diplomatic_messages": plan.get("diplomatic_messages") or [],
                                "keep_draft": True,
                            }
                        plan_entry: dict[str, Any] = {
                            "seconds": time.monotonic() - plan_started,
                            "prompt_bytes": len(request_prompt.encode("utf-8")),
                            "initial_map_bytes": map_bytes if step == 1 and not exchanges else None,
                        }
                        if two_part is not None and step == 1:
                            plan_entry["role"] = "armies"
                        if reviewing_draft:
                            plan_entry.update(plan["draft_review"], role="draft_review", draft_seconds=draft.get("seconds"))
                        if step == 1 and not exchanges and uses_split_system and turn_system_prompt:
                            plan_entry["system_prompt_bytes"] = len(turn_system_prompt.encode("utf-8"))
                        planning.append(plan_entry)
                        if audit is not None:
                            audit("model_result", step=step, round=_court_round + 1, source="live",
                                  plan=plan, **planning[-1])
                    messages = plan.get("diplomatic_messages")
                    if not execute or chat_dir is None or not isinstance(messages, list):
                        break
                    outgoing: dict[str, list[str]] = {}
                    for message in messages:
                        if not isinstance(message, dict):
                            continue
                        recipient, text = message.get("recipient"), message.get("text")
                        if not isinstance(recipient, str) or recipient not in recipients or not isinstance(text, str):
                            continue
                        text = text.strip()
                        if not text or (recipient, text) in seen_messages:
                            continue
                        seen_messages.add((recipient, text))
                        if recipient in court_profiles:
                            note = diplomatic_chat.send(chat_dir, faction_key, recipient, text, turn=turn_num, live=True)
                            sent_messages.append(note)
                            court_history.append(note)
                            outgoing.setdefault(recipient, []).append(text)
                        else:
                            mailbox_messages.append((recipient, text))
                    if not outgoing:
                        break

                    replies = []
                    items = list(outgoing.items())
                    for rec_k, _ in items:
                        if rec_k not in court_briefing_cache:
                            court_briefing_cache[rec_k] = compact_chat_briefing(
                                build_briefing(
                                    current_state,
                                    rec_k,
                                    player_faction_key=player_faction_key,
                                    include_map=False,
                                    derived_cache=derived_cache,
                                    include_leader_profile=include_faction_lore,
                                )
                            )
                        if court_sessions is not None:
                            cs = court_sessions.get(rec_k)
                            if cs is not None and not cs.is_alive:
                                cs.close()
                                cs = None
                            if cs is None and court_settings[rec_k].agent in config.AGENTS:
                                cs = TurnSession(
                                    **asdict(court_settings[rec_k]),
                                    timeout=timeout,
                                    session_timeout_s=session_timeout_s,
                                    reuse_context=True,
                                )
                            if cs is not None:
                                court_sessions[rec_k] = cs
                    if len(items) == 1:
                        recipient, notes = items[0]
                        result: dict[str, Any] = {"court": recipient, "outgoing": notes}
                        c_sess = court_sessions.get(recipient) if court_sessions is not None else None
                        c_lock = court_locks.get(recipient) if court_locks is not None else None
                        try:
                            reply, c_sec, *c_info = _court_reply(
                                recipient, faction_key, court_profiles[recipient], current_state, court_history,
                                player_faction_key=player_faction_key, ai_settings=court_settings[recipient],
                                timeout=timeout,
                                cached_briefing=court_briefing_cache.get(recipient),
                                derived_cache=derived_cache,
                                court_session=c_sess,
                                court_lock=c_lock,
                                include_leader_profile=include_faction_lore,
                            )
                        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                            result["status"] = "reply_unavailable"
                        else:
                            planning.append({
                                "seconds": c_sec,
                                "role": "court_reply",
                                "recipient": recipient,
                                "initial_map_bytes": None,
                                **(c_info[0] if c_info else {}),
                            })
                            if reply:
                                note = diplomatic_chat.send(chat_dir, recipient, faction_key, reply, turn=turn_num, live=True)
                                sent_messages.append(note)
                                court_history.append(note)
                                result["reply"] = reply
                            else:
                                result["status"] = "court_closed_talk"
                        replies.append(result)
                    else:
                        history_snap = list(court_history)
                        with ThreadPoolExecutor(max_workers=min(4, len(items))) as pool:
                            futs = [
                                (
                                    recipient,
                                    notes,
                                    pool.submit(
                                        _court_reply,
                                        recipient,
                                        faction_key,
                                        court_profiles[recipient],
                                        current_state,
                                        history_snap,
                                        player_faction_key=player_faction_key,
                                        ai_settings=court_settings[recipient],
                                        timeout=timeout,
                                        cached_briefing=court_briefing_cache.get(recipient),
                                        derived_cache=derived_cache,
                                        court_session=(court_sessions.get(recipient) if court_sessions is not None else None),
                                        court_lock=(court_locks.get(recipient) if court_locks is not None else None),
                                        include_leader_profile=include_faction_lore,
                                    ),
                                )
                                for recipient, notes in items
                            ]
                            for recipient, notes, fut in futs:
                                result = {"court": recipient, "outgoing": notes}
                                try:
                                    reply, c_sec, *c_info = fut.result()
                                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                                    result["status"] = "reply_unavailable"
                                else:
                                    planning.append({
                                        "seconds": c_sec,
                                        "role": "court_reply",
                                        "recipient": recipient,
                                        "initial_map_bytes": None,
                                        **(c_info[0] if c_info else {}),
                                    })
                                    if reply:
                                        note = diplomatic_chat.send(chat_dir, recipient, faction_key, reply, turn=turn_num, live=True)
                                        sent_messages.append(note)
                                        court_history.append(note)
                                        result["reply"] = reply
                                    else:
                                        result["status"] = "court_closed_talk"
                                replies.append(result)
                    exchanges.extend(replies)
                    update = build_court_followup_prompt(
                        replies if session.uses_native_session else exchanges,
                        plan,
                        include_draft=not session.uses_native_session,
                    )
                    if draft is not None and draft["mode"] != "shadow" and step == 1:
                        update += ("\nIf you revise orders, list ALL orders you still want, also the unchanged ones: "
                                   "the list replaces everything you drafted.")
                    request_prompt = update if session.uses_native_session else f"{step_context}\n\n{update}"

            if plan is None:  # earlier orders are already in the game: finish the turn and keep its memory
                steps_executed = step - 1
                break

            if two_part is not None:  # each part only decides its own orders
                plan = (two_part_turn.join_parts(two_part["plan"], economy_orders, plan) if step == 1
                        else {**plan, "orders": two_part_turn.part_orders(plan["orders"], economy=False)})
            elif early is not None:
                plan = (two_part_turn.join_parts(early["plan"], economy_orders, plan) if step == 1
                        else {**plan, "orders": two_part_turn.part_orders(plan["orders"], economy=False)})
            army_only = two_part is not None or early is not None
            if step == 1:
                first_thought_summary = plan.get("thought_summary")
                final_memory_update = plan.get("memory_update")
            elif isinstance(plan.get("memory_update"), dict):
                final_memory_update = merge_step_memory(final_memory_update, plan["memory_update"])
            if isinstance(plan.get("diplomacy_policy"), dict):
                latest_diplomacy_policy = plan["diplomacy_policy"]

            if check_cancel is not None:
                check_cancel()
            with timing.measure("order_validation", step=step):
                raw_orders = plan["orders"]
                suppressed: list[dict[str, Any]] = []
                if step == 1 and attempted_deals:
                    repeated = [o for o in raw_orders if isinstance(o, dict) and o.get("type") == "propose_deal"
                                and deal_signature(o) in attempted_deals]
                    suppressed.extend({"order": o, "reason": "already attempted diplomacy in early planning"} for o in repeated)
                    raw_orders = [o for o in raw_orders if o not in repeated]
                if step == 1 and done_city_slots:
                    already_done_city = [
                        o for o in raw_orders
                        if isinstance(o, dict)
                        and o.get("region_key") is not None
                        and isinstance(o.get("slot_index"), int)
                        and (str(o["region_key"]), int(o["slot_index"]), str(o.get("type") or "")) in done_city_slots
                    ]
                    suppressed.extend({"order": o, "reason": "already dispatched in early economy pass"} for o in already_done_city)
                    raw_orders = [o for o in raw_orders if o not in already_done_city]
                if step > 1:
                    raw_orders, followup_rejected = _filter_followup_orders(
                        raw_orders,
                        attempted_deals=attempted_deals,
                        attempted_moves=attempted_moves,
                        done_city_slots=done_city_slots,
                    )
                    suppressed.extend(followup_rejected)

                later: list[dict[str, Any]] = []
                if execute and mid_turn and refresh_state:
                    raw_orders, later = split_later_orders(raw_orders)
                proposed_goals = {}
                if directed_movement:
                    current_marches = current_goals(movement_goals, current_briefing)
                    raw_orders, movement_rejected, proposed_goals = resolve_orders(
                        raw_orders, current_briefing, terrain_map, current_marches, resume=step == 1,
                    )
                    suppressed.extend(movement_rejected)
                leftover = [dict(o) for o in economy_waiting] if step == 1 and army_only else []  # paid last, from what armies left
                def check_orders(orders: list[Any], briefing: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
                    return validate_orders(
                        orders, briefing, terrain_map=terrain_map, recruits_already_queued=recruits_already_queued,
                        directed_goal_cqis=set(proposed_goals) if proposed_goals else None,
                        native_construction=native_construction,
                    )

                def keep_gold(orders: list[dict[str, Any]]) -> dict[str, Any]:
                    """The briefing without the gold that recruits after a move or attack will need.

                    Drafted economy orders come first: recruits only get what those leave.
                    """
                    own = current_briefing.get("our_faction") or {}
                    economy_gold = two_part_turn.spent_gold(economy_orders, current_briefing) if step == 1 and army_only else 0
                    treasury = int(own.get("treasury") or 0)
                    left = max(min(treasury, economy_gold), treasury - recruit_cost(orders, current_briefing))
                    return {**current_briefing, "our_faction": {**own, "treasury": left}} if orders else current_briefing

                step_valid, step_rejected = check_orders([*raw_orders, *leftover], keep_gold(later))
                if later:
                    # Nothing to wait for when the move or attack itself was refused.
                    acting = acting_cqis(step_valid)
                    refused = {r["order"].get("cqi"): str(r.get("reason") or "") for r in [*step_rejected, *suppressed]
                               if isinstance(r.get("order"), dict) and isinstance(r["order"].get("cqi"), int)
                               and r["order"]["cqi"] not in acting}
                    at_once = [o for o in later if o["cqi"] not in acting
                               and (o["type"] == "recruit_unit" or "already " in refused.get(o["cqi"], "already "))]
                    dropped = [o for o in later if o["cqi"] not in acting and o not in at_once]
                    later = [o for o in later if o["cqi"] in acting]
                    if at_once:
                        step_valid, step_rejected = check_orders([*raw_orders, *at_once, *leftover], keep_gold(later))
                    step_rejected.extend({"order": o, "reason": "not sent: this army's move or attack was refused"} for o in dropped)
                if leftover:
                    step_rejected = [r for r in step_rejected if r.get("order") not in leftover]
                if directed_movement:
                    for order in step_valid:
                        if (
                            order["type"] in ("move_army", "attack_army", "attack_settlement", "hold", "disband_army")
                            or (order["type"] == "set_stance" and order["stance"] in ("SET_CAMP", "MUSTER", "AMBUSH", "RAIDING"))
                        ):
                            movement_goals.pop(str(order["cqi"]), None)
                if proposed_goals:
                    proposed_goals = validated_goals(proposed_goals, step_valid)
                step_rejected.extend(suppressed)
            with timing.measure("command_preparation", step=step):
                reset_stance_cqis = {
                    o["cqi"]
                    for o in step_valid
                    if o.get("type") == "set_stance"
                    and o.get("stance") not in ("MUSTER", "SET_CAMP", "AMBUSH", "RAIDING")
                    and isinstance(o.get("cqi"), int)
                }
                existing_protect_cqis = {
                    a["cqi"]
                    for a in ((current_briefing.get("our_faction") or {}).get("armies") or [])
                    if isinstance(a.get("cqi"), int)
                    and a.get("stance") in ("MUSTER", "SET_CAMP", "AMBUSH", "RAIDING")
                    and a["cqi"] not in reset_stance_cqis
                }
                step_batches = build_state_writer_batches(
                    step_valid,
                    faction_key,
                    mid_turn=mid_turn,
                    protect_next_turn=(turn_num + 1 if execute and mid_turn and turn_num > 0 else None),
                    protect_existing_cqis=existing_protect_cqis or None,
                )

            step_acks: list[dict[str, Any]] = []
            publish_order = before_order_write
            if audit is not None:
                audit("orders_validated", step=step, valid_orders=step_valid, rejected_orders=step_rejected,
                      prepared_command_ids=[batch["command_id"] for batch in step_batches])

                def publish_order(commands: list[dict[str, Any]]) -> None:
                    if before_order_write is not None:
                        before_order_write(commands)
                    audit("writer_publish_attempt", step=step, commands=commands)

            if execute:
                _append_movement_log(
                    mem_path, faction_key, turn_num, step, current_briefing,
                    plan["orders"] + [goal for goal in proposed_goals.values()
                                      if not any(isinstance(o, dict) and o.get("cqi") == goal["cqi"]
                                                  for o in plan["orders"])],
                    step_rejected, step_batches,
                )
                if step_batches:
                    submit_options = {"before_write": publish_order} if publish_order is not None else {}
                    with timing.measure("bridge_dispatch", step=step) as span:
                        span["batches"] = len(step_batches)
                        step_acks = submit_batches(
                            step_batches, timing=timing, timing_step=step, **submit_options,
                        )
                    if audit is not None:
                        audit("writer_receipts", step=step, receipts=step_acks)

            with timing.measure("receipt_processing", step=step):
                _count_recruits(step_acks, recruits_already_queued)
                step_imm = _extract_immediate_results(step_acks)
                own_reg_map = {
                    r["key"]: r for r in ((current_briefing.get("our_faction") or {}).get("regions") or []) if r.get("key")
                }
                step_ok_builds, step_fail_builds, step_locked, step_busy = _collect_build_outcomes(
                    step_acks,
                    step_valid,
                    own_reg_map,
                    existing_busy_slots=(active_busy_slots(memory, turn_num) | new_busy_slots),
                    engine_buildables=(prepared_briefing or {}).get("buildable_by_slot"),
                )
                step_ok_repairs, step_fail_repairs = _collect_repair_outcomes(step_acks, step_valid)
                step_ok_dismantles = _collect_dismantle_outcomes(step_acks, step_valid)
                for rep in step_fail_repairs:
                    rep_msg = str(rep.get("message") or "").lower()
                    if (
                        ("active project" in rep_msg or "already under construction" in rep_msg)
                        and rep.get("region_key")
                        and isinstance(rep.get("slot_index"), int)
                    ):
                        step_busy.add(f"{rep['region_key']}:{rep['slot_index']}")
                step_deals = _collect_deal_outcomes(step_acks, step_valid)

            if execute and step_deals:
                fb_orders = _auto_peace_fallback_orders(
                    step_deals, step_acks, valid_orders + step_valid, current_briefing, memory, turn_num,
                    auto_peace_tried,
                )  # earlier steps count too: never auto-pay after the model already offered gold this turn
                fb_valid, _fb_rejected = validate_orders(fb_orders, current_briefing) if fb_orders else ([], [])
                for o in fb_valid:
                    o["auto_fallback"] = True
                if fb_valid:
                    fb_batches = build_state_writer_batches(fb_valid, faction_key, mid_turn=mid_turn)
                    fb_options = {"before_write": publish_order} if publish_order is not None else {}
                    with timing.measure("auto_peace_fallback", step=step) as span:
                        span["offers"] = [o.get("target_faction_key") for o in fb_valid]
                        fb_acks = submit_batches(fb_batches, timing=timing, timing_step=step, **fb_options)
                    fb_deals = _collect_deal_outcomes(fb_acks, fb_valid)
                    if audit is not None:
                        audit("auto_peace_fallback", step=step, valid_orders=fb_valid, receipts=fb_acks,
                              deal_outcomes=fb_deals)
                    step_valid = step_valid + fb_valid
                    step_batches = step_batches + fb_batches
                    step_acks = step_acks + fb_acks
                    step_imm = step_imm + _extract_immediate_results(fb_acks)
                    step_deals = step_deals + fb_deals

            valid_orders.extend(step_valid)
            rejected_orders.extend(step_rejected)
            batches.extend(step_batches)
            acks.extend(step_acks)
            immediate_results.extend(step_imm)
            unrecorded_deal_outcomes.extend(step_deals)
            new_locked_slots.update(step_locked)
            new_busy_slots.update(step_busy)
            for d_rk, d_sidx in step_ok_dismantles:
                d_slot_tag = f"{d_rk}:{d_sidx}"
                new_busy_slots.discard(d_slot_tag)
                turn_constructing_slots.discard(d_slot_tag)
                new_locked_slots.pop(d_slot_tag, None)
            executed_builds_all.extend(step_ok_builds)
            executed_repairs_all.extend(step_ok_repairs)
            executed_dismantles_all.extend(step_ok_dismantles)

            for o in step_valid:
                ot = o.get("type")
                if ot == "propose_deal":
                    if (signature := deal_signature(o)) is not None:
                        attempted_deals.add(signature)
                elif ot == "move_army":
                    attempted_moves.add((o["cqi"], o["x"], o["y"]))
                    req_xy = o.get("requested_xy")
                    if isinstance(req_xy, list) and len(req_xy) == 2:
                        attempted_moves.add((o["cqi"], int(req_xy[0]), int(req_xy[1])))
                    snapped_from = o.get("ring_snapped_from")
                    if isinstance(snapped_from, list) and len(snapped_from) == 2:
                        attempted_moves.add((o["cqi"], int(snapped_from[0]), int(snapped_from[1])))
                elif ot == "construct_building":
                    done_city_slots.add((o["region_key"], o["slot_index"], "construct_building"))
                elif ot == "repair_building":
                    done_city_slots.add((o["region_key"], o["slot_index"], "repair_building"))
                elif ot == "dismantle_building":
                    done_city_slots.add((o["region_key"], o["slot_index"], "dismantle_building"))
            for d in step_deals:
                if d.get("accepted"):
                    treasury_delta_offline += int(d.get("demand_gold") or 0) - int(d.get("offer_gold") or 0)

            dispatched_attacks = acknowledged_characters(step_batches, step_acks, "attack", "initiate_siege_assault")
            dispatched_moves = acknowledged_characters(step_batches, step_acks, *MOVEMENT_ACTIONS)
            if directed_movement:
                movement_goals.update({str(cqi): goal for cqi, goal in proposed_goals.items() if cqi in dispatched_moves})
            if not execute:
                break
            if step > 1 and not step_valid and not step_rejected:
                if audit is not None:
                    audit("step_outcome", step=step, status="no_orders", followup_triggers=[])
                break

            blocker: str | None = None
            if after_execute_fn is not None and step_valid:
                with timing.measure("post_order_settle_and_popups", step=step):
                    own = current_briefing.get("our_faction") or {}
                    blocker = after_execute_fn(step_valid, settle.expected_changes(
                        step_valid, step_acks, player_key=player_faction_key,
                        player_involved=any(player_faction_key in (own.get(k) or []) for k in ("at_war_with", "allied_with"))
                        # Only the state of the turn start lists vassals; the one read between steps has the newest wars.
                        or any(settle.player_has_ties(s.get("factions") or [], player_faction_key, step_valid)
                               for s in (state, current_state)),
                    ))
            movement_outcomes: list[dict[str, Any]] = []
            if not blocker and mid_turn and refresh_state and refresh_live_state is _ORIG_REFRESH_LIVE_STATE:
                initial_batch_count = len(step_batches)
                movement_outcomes, blocker = _read_and_recover_moves(
                    faction_key=faction_key, turn=turn_num, step=step, briefing=current_briefing,
                    orders=step_valid, batches=step_batches, acks=step_acks, memory_path=mem_path,
                    terrain_map=terrain_map, retries_used=movement_retries_used, attempted_moves=attempted_moves,
                    timing=timing, before_order_write=publish_order, after_execute_fn=after_execute_fn,
                    check_cancel=check_cancel, movement_goals=proposed_goals,
                )
                if len(step_batches) > initial_batch_count:
                    extra_batches = step_batches[initial_batch_count:]
                    extra_acks = step_acks[initial_batch_count:]
                    batches.extend(extra_batches)
                    acks.extend(extra_acks)
                    extra_results = _extract_immediate_results(extra_acks)
                    step_imm.extend(extra_results)
                    immediate_results.extend(extra_results)
                    dispatched_moves.update(acknowledged_characters(extra_batches, extra_acks, *MOVEMENT_ACTIONS))
                    if audit is not None:
                        audit("writer_receipts", step=step, purpose="movement_recovery", receipts=extra_acks)
            movement_history.extend(movement_outcomes)
            for outcome in movement_outcomes:
                if outcome.get("status") in ("entered_settlement", "arrived"):
                    movement_goals.pop(str(outcome["cqi"]), None)
            _record_walked(movement_outcomes, current_briefing, walked_tiles, ap_per_turn, movement_exhausted)
            if blocker:
                combat_updates = observe_attacks(
                    step_valid, dispatched_attacks, current_state, None, current_briefing, current_briefing
                )
                combat_history.extend(combat_updates)
                if audit is not None:
                    audit("step_outcome", step=step, status="blocked", blocker=blocker,
                          combat_updates=combat_updates, movement_outcomes=movement_outcomes)
                rejected_orders.extend({"order": o, "reason": "not sent: the state after the move or attack is unknown"} for o in later)
                break

            # Quick heuristic check: avoid an unnecessary live refresh if nothing state-changing ran
            # and nothing was rejected.
            may_change_state = any(
                o.get("type")
                in (
                    "move_army",
                    "attack_settlement",
                    "attack_army",
                    "set_stance",
                    "propose_deal",
                    "raise_army",
                    "declare_war",
                    "offer_peace",
                    "construct_building",
                    "repair_building",
                    "dismantle_building",
                    "recruit_unit",
                    "transfer_units",
                    "merge_units",
                    "disband_unit",
                )
                for o in step_valid
            )
            if not may_change_state and not step_rejected:
                break

            effective_locked = {**(memory.get("locked_slots") or {}), **new_locked_slots}
            effective_busy = active_busy_slots(memory, turn_num) | new_busy_slots | turn_constructing_slots
            acks_have_actions = any(bool(ack.get("actions")) for ack in step_acks)
            raised_ok_step = _raise_army_needs_followup(step_acks, step_valid)
            has_positional_action = any(
                o.get("type") in ("move_army", "attack_settlement", "attack_army")
                or (o.get("type") == "set_stance" and o.get("stance") in ("DEFAULT", "MARCH"))
                for o in step_valid
            )
            has_non_trade_deal_followup = any(
                (
                    d.get("accepted") and int(d.get("demand_gold") or 0) > 0
                )
                or (
                    d.get("rejected_by_target")
                    and not _is_routine_zero_gold_deal_reject(d)
                )
                for d in step_deals
            ) or any(
                a.get("type") == "propose_deal"
                and a.get("ok") is not True
                and "unavailable or blocked" in str(a.get("message") or "").lower()
                and "type=0 " not in str(a.get("message") or "").lower()
                and "type=12 " not in str(a.get("message") or "").lower()
                for a in step_imm
            )
            other_followup_needed = (
                bool(dispatched_attacks)
                or any(d.get("dispatched_to_human") for d in step_deals)
                or raised_ok_step
                or bool(step_ok_dismantles)
                or (retry_failed_builds and (bool(step_fail_repairs) or (bool(step_fail_builds) and not step_ok_builds)))
                or has_non_trade_deal_followup
                or any(
                    "duplicate" not in str(r.get("reason") or "").lower()
                    and "already " not in str(r.get("reason") or "").lower()
                    and "can_trade=false" not in str(r.get("reason") or "").lower()
                    and "trade_route_limit_reached" not in str(r.get("reason") or "").lower()
                    and "cannot move (stance=default, movement_remaining_pct=0)" not in str(r.get("reason") or "").lower()
                    and "not sent: this army's move or attack was refused" not in str(r.get("reason") or "").lower()
                    and r.get("reason") != NATIVE_CONSTRUCTION_REJECT_REASON
                    for r in step_rejected
                )
            )
            needs_live_refresh = bool(dispatched_attacks) or any(
                d.get("dispatched_to_human") for d in step_deals
            ) or (
                step < step_limit
                and (has_positional_action or other_followup_needed)
            ) or bool(later)
            if (
                needs_live_refresh
                and not later
                and step < step_limit
                and not other_followup_needed
                and has_positional_action
                and all(o.get("type") == "move_army" for o in step_valid if o.get("type") in ("move_army", "attack_settlement", "attack_army", "set_stance"))
                and not ((current_briefing.get("our_faction") or {}).get("at_war_with"))
                and not any(r.get("rebel_army_present") for r in ((current_briefing.get("our_faction") or {}).get("regions") or []))
                and not any(nf.get("relation") == "at_war" for nf in (current_briefing.get("notable_factions") or []))
                and refresh_state
                and acks_have_actions
                and refresh_live_state is _ORIG_REFRESH_LIVE_STATE
                and movement_outcomes
                and all(o["status"] in ("arrived", "arrived_nearby", "waypoint_reached", "moved",
                                       "entered_settlement", "approaching_settlement") for o in movement_outcomes)
                and not any(o["status"] == "entered_settlement" for o in movement_outcomes)
            ):
                needs_live_refresh = False
            # Without the engine lists the briefing guesses build options, offering illegal
            # buildings and making the validator refuse legal ones from Step 1.
            engine_buildables = _followup_buildables(prepared_briefing, executed_dismantles_all)
            next_state = None
            if refresh_state and acks_have_actions and needs_live_refresh and (probe_ok or dispatched_attacks):
                try:
                    next_state, next_briefing, _ = _load_and_probe_briefing(
                        state_file,
                        faction_key,
                        courts=court_profiles,
                        player_faction_key=player_faction_key,
                        locked_slots=effective_locked,
                        busy_slots=effective_busy,
                        incoming_offers=None,
                        refresh_state=True,
                        imperial_mode_override=imperial_mode,
                        prepared_briefing=engine_buildables or None,
                        extra_buildable_meta=(prepared_briefing or {}).get("buildable_meta"),
                        include_leader_profile=include_faction_lore,
                        timing=timing,
                        timing_step=step,
                        memory=memory,
                        previous_trade_state=current_state if not dispatched_attacks and not any(
                            o.get("type") in ("propose_deal", "declare_war", "offer_peace", "break_treaty")
                            for o in step_valid
                        ) else None,
                    )
                except StateReadTimeout as exc:
                    # These orders are already in the game: finish the turn with them and keep its memory.
                    print(f"[run_turn] {faction_key}: no state after step {step} ({exc}); finishing the turn.", file=sys.stderr)
                    combat_updates = observe_attacks(
                        step_valid, dispatched_attacks, current_state, None, current_briefing, current_briefing
                    )
                    combat_history.extend(combat_updates)
                    if audit is not None:
                        audit("step_outcome", step=step, status="state_unavailable", error=str(exc),
                              combat_updates=combat_updates, movement_outcomes=movement_outcomes)
                    rejected_orders.extend({"order": o, "reason": "not sent: the state after the move or attack is unknown"} for o in later)
                    break
                restore_briefing_context(next_briefing)
                _apply_movement_estimates(next_briefing, walked_tiles, ap_per_turn, movement_exhausted)
                live_refreshed = True
                court_briefing_cache.clear()
            elif step >= step_limit or (
                not other_followup_needed
                and not any(
                    o.get("status") in ("blocked", "writer_rejected", "settlement_not_entered", "merged_into_city_army")
                    for o in movement_outcomes
                )
            ):
                # No live refresh needed and either this is the last step or no follow-up can fire:
                # skip rebuilding an offline briefing that will never be sent to the model.
                # Only the gold is updated: memory compares it with next turn's treasury.
                own = current_briefing.get("our_faction") or {}
                gold_change = sum(
                    int(d.get("demand_gold") or 0) - int(d.get("offer_gold") or 0) for d in step_deals if d.get("accepted")
                ) - sum(int(b.get("cost") or 0) for b in step_ok_builds)
                next_briefing = {**current_briefing, "our_faction": {
                    **own, "treasury": max(0, int(own.get("treasury") or 0) + gold_change),
                }} if gold_change else current_briefing
                live_refreshed = False
            else:
                next_briefing = _prepare_offline_retry_briefing(
                    current_state,
                    faction_key,
                    player_faction_key=player_faction_key,
                    locked_slots=effective_locked,
                    busy_slots=effective_busy,
                    succeeded_builds=executed_builds_all,
                    failed_builds=step_fail_builds,
                    executed_repairs=executed_repairs_all,
                    executed_dismantles=executed_dismantles_all,
                    buildable_meta=(prepared_briefing or {}).get("buildable_meta"),
                    engine_buildables=engine_buildables,
                    treasury_delta=treasury_delta_offline,
                    include_leader_profile=include_faction_lore,
                )
                live_refreshed = False

            with timing.measure("combat_readback", step=step):
                combat_updates = observe_attacks(
                    step_valid, dispatched_attacks, current_state, next_state, current_briefing, next_briefing
                ) if dispatched_attacks else []
            combat_history.extend(combat_updates)
            if next_state is not None:
                current_state = next_state

            # The engine does not expose whether all empty secondary slots are
            # unlocked. After an empty-slot failure, leave occupied upgrades
            # available and avoid stepping through more speculative slots
            # in this settlement during the same turn.
            rejected_empty_regions = {slot.rsplit(":", 1)[0] for slot in new_locked_slots}
            for region in (next_briefing.get("our_faction") or {}).get("regions") or []:
                if region.get("key") in rejected_empty_regions:
                    region["build_options"] = [
                        option for option in region.get("build_options") or []
                        if option.get("kind") != "new_building"
                    ]

            if live_refreshed and after_execute_fn is not None and any(d.get("dispatched_to_human") for d in step_deals):
                temp_mem = apply_memory_update(
                    memory,
                    None,
                    turn=turn_num,
                    deal_outcomes=unrecorded_deal_outcomes,
                    save_checkpoint=False,
                )
                resolved_human = reconcile_pending_human_deals(temp_mem, next_briefing, popup_cleared=True)
                if resolved_human:
                    memory["milestones"] = temp_mem["milestones"]
                    memory["declined_deals"] = temp_mem["declined_deals"]
                    memory["pending_human_deals"] = temp_mem["pending_human_deals"]
                    unrecorded_deal_outcomes.clear()
                    for d in step_deals:
                        if not d.get("dispatched_to_human"):
                            continue
                        rm = next((r for r in resolved_human if r.get("target") == d.get("target")), None)
                        if rm:
                            d["human_outcome"] = rm["outcome"]
                            d["dispatched_to_human"] = False
                            if rm["outcome"] == "accepted":
                                d["accepted"] = True
                            elif rm["outcome"] == "declined":
                                d["rejected_by_target"] = True

            retreated_from = {
                fact["army_cqi"] for fact in combat_updates if fact.get("battle_result") == "target_retreated"
            }
            for o in step_valid:
                ocqi = o.get("cqi")
                ot = o.get("type")
                if ocqi in retreated_from:
                    committed_cqis.pop(ocqi, None)  # no battle took place: it may attack again this turn
                    continue
                if isinstance(ocqi, int) and ot in ("attack_settlement", "attack_army") and ocqi in dispatched_attacks:
                    committed_cqis[ocqi] = {
                        "cqi": ocqi,
                        "type": ot,
                        "target": o.get("target_region_key") or o.get("target_cqi"),
                    }

            attacks_finished = False
            later_rejected: list[dict[str, Any]] = []
            if later:
                done_after: set[int] = set()
                held = {} if step >= step_limit else {
                    o["cqi"]: reason for o in later
                    if (reason := _hold_back_reason(o["cqi"], combat_updates, movement_outcomes))
                }
                later_rejected = [{"order": o, "reason": f"not sent: {held[o['cqi']]}"} for o in later if o["cqi"] in held]
                ready = [o for o in later if o["cqi"] not in held]
                if not live_refreshed:
                    later_rejected += [{"order": o, "reason": "not sent: the state after the move or attack is unknown"} for o in ready]
                    ready = []
                later_valid, refused = check_orders(ready, next_briefing) if ready else ([], [])
                later_rejected += refused
                later_batches = build_state_writer_batches(
                    later_valid, faction_key, mid_turn=True, protect_next_turn=turn_num + 1 if turn_num > 0 else None,
                )
                later_acks: list[dict[str, Any]] = []
                if later_batches:
                    if check_cancel is not None:
                        check_cancel()
                    submit_options = {"before_write": publish_order} if publish_order is not None else {}
                    with timing.measure("later_orders_dispatch", step=step) as span:
                        span["orders"] = len(later_valid)
                        later_acks = submit_batches(later_batches, timing=timing, timing_step=step, **submit_options)
                    _count_recruits(later_acks, recruits_already_queued)
                    _show_later_orders(next_briefing, later_valid)
                    done_after = {o["cqi"] for o in later_valid}
                    if any(a.get("ok") is not True for ack in later_acks for a in ack.get("actions") or []):
                        done_after = set()  # let the model see what the game refused
                if audit is not None:
                    audit("later_orders", step=step, valid_orders=later_valid, rejected_orders=later_rejected,
                          receipts=later_acks)
                attacks_finished = _attacks_finished(dispatched_attacks, combat_updates, done_after)
                later_results = _extract_immediate_results(later_acks)
                step_imm = step_imm + later_results
                immediate_results.extend(later_results)
                valid_orders.extend(later_valid)
                rejected_orders.extend(later_rejected)
                batches.extend(later_batches)
                acks.extend(later_acks)

            triggers, delta = _assess_step_and_build_delta(
                prev_briefing=current_briefing,
                next_briefing=next_briefing,
                step_valid=step_valid,
                step_rejected=[*step_rejected, *later_rejected],
                step_acks=step_acks,
                step_imm=step_imm,
                succeeded_builds=step_ok_builds,
                failed_builds=step_fail_builds,
                failed_repairs=step_fail_repairs,
                succeeded_dismantles=step_ok_dismantles,
                deal_outcomes=step_deals,
                retry_failed_builds=retry_failed_builds,
                live_refreshed=live_refreshed,
                combat_updates=combat_updates,
                movement_outcomes=movement_outcomes,
                attacks_finished=attacks_finished,
                recruits_queued=recruits_already_queued,
            )
            if army_only and two_part_turn.ECONOMY_TRIGGERS.intersection(triggers):
                triggers = [t for t in triggers if t not in two_part_turn.ECONOMY_TRIGGERS]
                delta = {**{k: v for k, v in delta.items() if k not in ("updated_build_options", "updated_repair_options")},
                         "triggers": triggers}
            if proposed_goals and live_refreshed and step < step_limit:
                staged = support_staged(movement_outcomes, proposed_goals, next_briefing, set(committed_cqis))
                if staged:
                    triggers.append("support_staged")
                    delta.update(triggers=triggers, treasury=(next_briefing.get("our_faction") or {}).get("treasury"))
                    delta["support_staged"] = staged
                    delta["movement_outcomes"] = _prompt_movement_outcomes(movement_outcomes)
            stuck_now = {
                int(a["cqi"])
                for a in (delta.get("changed_armies") or [])
                if isinstance(a, dict) and a.get("move_blocked") and isinstance(a.get("cqi"), int)
            }
            if live_refreshed:
                for o in step_valid:
                    ocqi = o.get("cqi")
                    if o.get("type") == "move_army" and ocqi in dispatched_moves and ocqi not in stuck_now:
                        committed_cqis[ocqi] = {"cqi": ocqi, "type": "move_army", "to": [o["x"], o["y"]]}
            if delta and committed_cqis:
                delta["committed_orders"] = list(committed_cqis.values())
            current_briefing = next_briefing
            plan_changes = update_strategic_plan_changes(memory, next_briefing) if live_refreshed else []
            if delta and plan_changes:
                delta["changed_since_plan"] = plan_changes
            if audit is not None:
                audit("step_outcome", step=step, status="observed" if live_refreshed else "no_state_refresh",
                      snapshot=observed_turn_state(next_state, faction_key) if next_state is not None else None,
                      combat_updates=combat_updates, movement_outcomes=movement_outcomes, deal_outcomes=step_deals,
                      followup_triggers=triggers, changed_since_plan=plan_changes)
            if step >= step_limit:
                remaining_triggers = triggers
                break
            if triggers:
                if "build_or_repair_retry" in triggers:
                    build_retry_attempted = True
                if "stuck_move" in triggers and "ascii_map" not in delta:
                    if stuck_now:
                        tmap_cached = terrain_map or load_or_probe_terrain_map(state, refresh_state=False)
                        if tmap_cached is not None:
                            stuck_ascii = render_stuck_move_patch(
                                tmap_cached,
                                next_briefing,
                                faction_key,
                                stuck_now,
                            )
                            if stuck_ascii:
                                delta["ascii_map"] = stuck_ascii
                            move_targets_by_cqi = {
                                o["cqi"]: tuple(o.get("requested_xy") or [o["x"], o["y"]])
                                for o in step_valid
                                if o.get("type") == "move_army" and isinstance(o.get("cqi"), int)
                            }
                            for a in delta.get("changed_armies") or []:
                                if not isinstance(a, dict) or not a.get("move_blocked"):
                                    continue
                                acqi = a.get("cqi")
                                tgt = move_targets_by_cqi.get(acqi)
                                if (
                                    tgt is not None
                                    and isinstance(a.get("x"), (int, float))
                                    and isinstance(a.get("y"), (int, float))
                                ):
                                    here = (int(round(float(a["x"]))), int(round(float(a["y"]))))
                                    goal_xy = (int(tgt[0]), int(tgt[1]))
                                    # Never suggest a tile the game already refused for this army.
                                    tried = {(x, y) for c, x, y in attempted_moves if c == acqi}
                                    for outcome in movement_outcomes or []:
                                        if outcome.get("cqi") == acqi:
                                            for o in (outcome, outcome.get("first_attempt") or {}):
                                                tried.update(tuple(t) for t in o.get("dispatched_xy") or [])
                                    wps = route_move_waypoints(tmap_cached, next_briefing, faction_key, here, goal_xy)
                                    tile = tuple(wps[0]) if wps else None
                                    if tile is None or tile in tried:
                                        tile = nearby_land_move(
                                            tmap_cached, next_briefing, faction_key, here, goal_xy, avoid=tried,
                                        )
                                    if tile is not None:
                                        a["suggested_waypoint"] = [tile[0], tile[1]]
                for trig in triggers:
                    if trig not in followup_triggers:
                        followup_triggers.append(trig)
                with timing.measure("followup_prompt_build", step=step):
                    next_prompt = build_followup_prompt(
                        delta,
                        step=step + 1,
                        max_steps=step_limit,
                        uses_session=session.uses_native_session,
                    )
                    if army_only:
                        next_prompt = f"Your turn goes on. This step takes army orders and declarations of war only.\n{next_prompt}"
            else:
                break

        if draft is not None:  # only a drafting session has helpers
            for helper in session.helpers:
                helper.close()
            session.helpers = []

        if shadow_thread is not None:
            shadow_thread.join(timeout=float(timeout))
            if audit is not None:
                audit("shadow_review", draft_plan=draft["plan"], draft_seconds=draft.get("seconds"),
                      draft_usage=draft.get("usage"), draft_prompt=draft.get("initial_prompt"),
                      review_prompt=review_prompt, **shadow_result)

        if keep_open and model_error is None:
            assert active_sessions is not None
            stack.pop_all()
            prev_r = getattr(session, "_rolling_state", None)
            snap_regions, snap_distant, snap_map = shown
            session._rolling_state = rolling_session.RollingSessionState(
                session=session,
                agent=ai_settings.agent,
                model=ai_settings.model,
                thinking=ai_settings.thinking,
                system_prompt=turn_system_prompt,
                turn_num=turn_num,
                turns_used=(prev_r.turns_used + 1) if isinstance(prev_r, rolling_session.RollingSessionState) else 1,
                last_used_at=time.monotonic(),
                prev_regions=snap_regions,
                prev_distant=snap_distant,
                prev_ascii_map=snap_map,
                prev_note=str((checked or {}).get("note") or ""),
            )
            active_sessions[faction_key] = session

    receipt_summary = _order_receipt_summary(immediate_results, rejected_orders, combat_history)
    if first_thought_summary:
        first_thought_summary = f"{receipt_summary} Model plan — {first_thought_summary}".strip()
    elif receipt_summary:
        first_thought_summary = receipt_summary
    planner_note = (final_memory_update or {}).get("turn_note")
    if receipt_summary or (isinstance(planner_note, str) and planner_note.strip()):
        final_memory_update = dict(final_memory_update or {})
        final_memory_update["turn_note"] = (
            f"{receipt_summary} Unverified planner note — {planner_note}".strip()
            if isinstance(planner_note, str) and planner_note.strip() else receipt_summary
        )

    built_keys = {b["building_key"] for b in executed_builds_all if b.get("building_key")}
    cleared_build_cooldowns = {f"*:{key}" for key in built_keys}
    cleared_build_cooldowns.update(
        key for key in (active_busy_slots(memory, turn_num) | new_busy_slots)
        if key.startswith("rejected:") and key.rsplit(":", 1)[-1] in built_keys
    )
    if directed_movement and movement_goals:
        memory["_movement_goals"] = current_goals(movement_goals, current_briefing)
    else:
        memory.pop("_movement_goals", None)
    memory["_unfinished_orders"] = unfinished_orders(
        valid_orders, movement_history, combat_history, (current_briefing.get("our_faction") or {}).get("armies") or [],
        memory.get("_unfinished_orders") or {}, turn_num,
    )
    memory["_refused_entries"] = refused_entries(movement_history, memory.get("_refused_entries") or {}, turn_num)
    updated_memory = apply_memory_update(
        memory,
        final_memory_update,
        turn=turn_num,
        order_results=[
            {
                "valid_orders": valid_orders,
                "rejected_orders": rejected_orders,
                "immediate_results": immediate_results,
            }
        ],
        new_locked_slots=new_locked_slots,
        new_busy_slots=new_busy_slots,
        cleared_busy_slots=cleared_build_cooldowns or None,
        deal_outcomes=unrecorded_deal_outcomes,
        combat_updates=combat_history,
        snapshot=snapshot_from_briefing(current_briefing),
    )
    def _commit_post_writes() -> list[dict[str, Any]]:
        if execute or save_mem:
            with timing.measure("memory_write"):
                save_memory(mem_path, updated_memory)
        extra_msgs: list[dict[str, Any]] = []
        if execute and chat_dir is not None:
            for recipient, text in mailbox_messages:
                msg_note = diplomatic_chat.send(chat_dir, faction_key, recipient, text, turn=turn_num)
                sent_messages.append(msg_note)
                extra_msgs.append(msg_note)
            if inbox:
                diplomatic_chat.mark_read(chat_dir, inbox, turn=turn_num)
        return extra_msgs

    if not defer_post_writes:
        _commit_post_writes()
    if turn_contexts is not None:
        turn_contexts[faction_key] = {
            "turn": turn_num,
            "briefing": current_briefing,
            "state": current_state,
            "terrain_map": terrain_map,
            "initial_prompt": initial_prompt,
        }

    return {
        "status": "executed" if execute else "dry_run_planned",
        "imperial_mode": imperial_mode,
        **asdict(ai_settings),
        "faction_key": faction_key,
        "turn": briefing.get("turn"),
        "treasury_before": treasury_at_hold,
        "thought_summary": first_thought_summary,
        "diplomacy_policy": latest_diplomacy_policy,
        "valid_orders": valid_orders,
        "rejected_orders": rejected_orders,
        "build_retry_attempted": build_retry_attempted,
        "construction": "native" if native_construction else "llm",
        "steps_executed": steps_executed,
        "step_limit_reached": execute and steps_executed >= step_limit,
        "followup_triggers_at_limit": remaining_triggers,
        "combat_updates": combat_history,
        "session_kind": session_kind,
        "ai_build": getattr(session, "app_build", None),
        "followup_triggers": followup_triggers,
        "model_error": model_error,
        "state_writer_batches": batches,
        "state_writer_acks": acks,
        "updated_memory": updated_memory,
        "memory_saved": bool((execute or save_mem) and not defer_post_writes),
        "post_write_fn": _commit_post_writes if defer_post_writes else None,
        "strategic_review": strategic_meta,
        "planning": planning,
        "timing": timing.spans,
        "diplomatic_messages": sent_messages,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one strategic AI turn for a single Attila faction.")
    parser.add_argument("--agent", choices=config.AGENTS, help="Default AI CLI for factions without an assignment.")
    parser.add_argument("--model", help="Default model for factions without an assignment.")
    parser.add_argument("--thinking", help="Default reasoning effort for factions without an assignment.")
    parser.add_argument("--faction", default=config.FACTION_KEY, help="AI-controlled faction key.")
    parser.add_argument("--player-faction", default=config.PLAYER_FACTION_KEY, help="Human player faction key.")
    parser.add_argument("--prompt-file", type=Path, help="Override the faction's configured personality prompt.")
    parser.add_argument("--memory-file", type=Path, default=None, help="Override memory JSON path.")
    parser.add_argument("--state-file", type=Path, default=DEFAULT_STATE_FILE, help="Path to state_reader/state.json.")
    parser.add_argument("--refresh-state", action="store_true", help="Pull fresh state.json from running Attila first.")
    parser.add_argument("--no-ai", action="store_true", help="Only build and print the briefing/prompt without calling AI.")
    parser.add_argument("--save-memory", action="store_true", help="Save updated memory file even in dry-run mode.")
    parser.add_argument("--execute", action="store_true", help="Actually send commands to running Attila via state_writer.")
    parser.add_argument("--mid-turn", action="store_true", help="Schedule all orders immediate (use when already paused inside faction turn).")
    parser.add_argument("--max-steps", type=int, default=config.MAX_TURN_STEPS, help="Max intra-turn planning steps per turn.")
    parser.add_argument("--debug-reasons", action="store_true", default=config.DEBUG_ORDER_REASONS, help="Include per-order 'reason' fields in prompt schema.")
    parser.add_argument(
        "--imperial-mode",
        choices=("auto", "full", "hybrid", "council"),
        default=None,
        help="Override mega-empire scaling mode (default uses config.IMPERIAL_MODE).",
    )
    parser.add_argument(
        "--construction",
        choices=config.CONSTRUCTION_MODES,
        default=config.CONSTRUCTION_MODE,
        help="Who builds in the faction's cities: llm (default) or native (Attila's own AI; the LLM skips construction).",
    )
    parser.add_argument("--strategic-review", dest="strategic_review", action="store_true", help="Force a higher-thinking grand strategy review on this turn.")
    parser.add_argument("--no-strategic-review", dest="strategic_review", action="store_false", help="Skip the higher-thinking grand strategy review on this turn.")
    parser.set_defaults(strategic_review=None)
    parser.add_argument("--timeout", type=float, default=config.TIMEOUT_S, help="AI CLI timeout in seconds.")
    args = parser.parse_args(argv)

    try:
        out = run_faction_turn(
            **asdict(config.cli_ai_defaults(args.agent, args.model, args.thinking)),
            faction_key=args.faction,
            player_faction_key=args.player_faction,
            timeout=args.timeout,
            state_file=args.state_file,
            prompt_file=args.prompt_file,
            memory_file=args.memory_file,
            refresh_state=args.refresh_state,
            no_ai=args.no_ai,
            execute=args.execute,
            save_mem=args.save_memory,
            mid_turn=args.mid_turn,
            max_steps=args.max_steps,
            debug_reasons=args.debug_reasons,
            strategic_review=args.strategic_review,
            imperial_mode=args.imperial_mode,
            native_construction=args.construction == "native",
        )
    except Exception as exc:  # noqa: BLE001
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
