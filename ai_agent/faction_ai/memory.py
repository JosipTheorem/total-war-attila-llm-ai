"""Persistent long-term memory and turn-over-turn observation diffs for a faction."""

from __future__ import annotations

import copy
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from . import config
from .combat import SAME_TURN_FIELDS

MAX_CHECKPOINTS = 10
_MILESTONE_TURN_RE = re.compile(r"^T(\d+)(?:\s*\([^)]*\))?:")
_HISTORY_TURN_RE = re.compile(r"^Turn (\d+):")
_CHECKPOINT_KEYS = (
    "last_turn",
    "current_goal",
    "plan_notes",
    "strategic_plan",
    "milestones",
    "declined_deals",
    "lessons",
    "diplomatic_notes",
    "locked_slots",
    "_busy_slots",
    "recent_history",
    "last_order_results",
    "combat_history",
    "pending_human_deals",
    "_prev_snapshot",
    "_last_strategic_plan_turn",
    "_last_strategic_shock_turn",
    "_retired_turn_plan",
    "_movement_goals",
    "_unfinished_orders",
    "_refused_entries",
)


def default_memory(faction_key: str) -> dict[str, Any]:
    """Return initial memory structure for a faction."""
    return {
        "faction_key": faction_key,
        "last_turn": 0,
        "current_goal": "Defend our settlements and look for a safe opening against our enemies.",
        "plan_notes": "",
        "milestones": [],
        "declined_deals": {},
        "lessons": [],
        "diplomatic_notes": [],
        "locked_slots": {},
        "recent_history": [],
        "last_order_results": [],
        "combat_history": [],
        "pending_human_deals": [],
        "accepted_offers_unconfirmed": [],
    }


def anonymize_order_receipt(message: Any) -> Any:
    if isinstance(message, str):
        return message.replace("dispatched_to_human", "dispatched")
    return message


_ROUTINE_SUCCEEDED_PREFIXES = (
    "recruit_unit:",
    "construct_building:",
    "repair_building:",
    "instantly_dismantle_building:",
)
_HEX_PTR_RE = re.compile(r"\s+\b(?:project|item)=0x[0-9a-fA-F]+\b")


def _clean_prompt_succeeded(entries: list[Any]) -> list[str]:
    """Keep diplomatic/combat confirmations for the prompt; drop routine build/recruit echo lines."""
    out: list[str] = []
    for raw in entries:
        if not isinstance(raw, str):
            continue
        cleaned = _HEX_PTR_RE.sub("", anonymize_order_receipt(raw)).strip()
        if not cleaned or cleaned.startswith(_ROUTINE_SUCCEEDED_PREFIXES):
            continue
        out.append(cleaned)
    return out


def _compact_order_results(order_results: list[dict[str, Any]], *, for_prompt: bool = False) -> list[dict[str, Any]]:
    """Compact raw order/ack batches to counts + failures (+ optional internal roster CQIs)."""
    out: list[dict[str, Any]] = []
    for batch in order_results:
        if not isinstance(batch, dict):
            continue
        if any(key in batch for key in ("order_counts", "failures", "dispatched")):
            item = dict(batch)
            if for_prompt:
                item.pop("_roster_cqis", None)
                if isinstance(item.get("succeeded"), list):
                    cleaned = _clean_prompt_succeeded(item["succeeded"])
                    if cleaned:
                        item["succeeded"] = cleaned
                    else:
                        item.pop("succeeded", None)
                if isinstance(item.get("failures"), list):
                    item["failures"] = [
                        {**receipt, "message": anonymize_order_receipt(receipt["message"])}
                        if isinstance(receipt, dict) and "message" in receipt else receipt
                        for receipt in item["failures"]
                    ]
            out.append(item)
            continue
        counts: dict[str, int] = {}
        roster_cqis: list[Any] = []
        for o in batch.get("valid_orders") or []:
            if not isinstance(o, dict):
                continue
            otype = str(o.get("type") or "unknown")
            counts[otype] = counts.get(otype, 0) + 1
            if otype in ("transfer_units", "disband_unit", "merge_units") and o.get("cqi") is not None:
                roster_cqis.append(o["cqi"])
        failures: list[Any] = list(batch.get("rejected_orders") or [])
        succeeded: list[str] = []
        dispatched: list[str] = []
        for imm in batch.get("immediate_results") or []:
            if not isinstance(imm, dict):
                continue
            itype = str(imm.get("type") or "")
            msg = str(imm.get("message") or "")
            if for_prompt:
                msg = anonymize_order_receipt(msg)
            if imm.get("ok") is False:
                failures.append({"type": itype, "message": msg})
            elif imm.get("ok") is True and itype not in ("force_character_force_into_stance",):
                if itype == "attack" and "queued=true" in msg.lower():
                    dispatched.append("attack: dispatched_queued (verify position, siege, or battle result)")
                elif itype in ("attack", "move_to", "force_declare_war", "force_make_peace", "faction_offers_peace_to_other_faction"):
                    if itype in ("force_declare_war", "force_make_peace") and imm.get("confirmed") is True:
                        succeeded.append(f"{itype}: {msg}" if msg else itype)
                    else:
                        dispatched.append(f"{itype}: dispatched (verify in game state)")
                elif itype == "instantly_dismantle_building" and imm.get("confirmed") is not True:
                    dispatched.append("instantly_dismantle_building: dispatched (check whether the slot is empty)")
                else:
                    succeeded.append(f"{itype}: {msg[:80]}" if msg else itype)
        entry: dict[str, Any] = {"order_counts": counts}
        if succeeded:
            if for_prompt:
                succeeded = _clean_prompt_succeeded(succeeded)
            if succeeded:
                entry["succeeded"] = succeeded[:12]
        if dispatched:
            entry["dispatched"] = dispatched[:12]
        if failures:
            entry["failures"] = failures[:12]
        if roster_cqis and not for_prompt:
            entry["_roster_cqis"] = roster_cqis
        out.append(entry)
    return out


def _busy_slot_ttl(slot_key: str) -> int:
    """Return turn offset TTL: 4 turns (+3) for numeric slots, 8 (+7) for region:bkey, 19 (+18) for faction-wide *:bkey."""
    key_str = str(slot_key)
    if key_str.startswith("*:"):
        return 18
    suffix = key_str.rsplit(":", 1)[-1] if ":" in key_str else ""
    return 3 if suffix.isdigit() else 7


def active_busy_slots(memory: dict[str, Any], current_turn: int) -> set[str]:
    """Return active under-construction slots and rejected-building cooldown keys."""
    raw = memory.get("_busy_slots")
    if not isinstance(raw, dict):
        return set()
    return {
        str(slot)
        for slot, rec_turn in raw.items()
        if isinstance(rec_turn, int) and rec_turn <= current_turn <= rec_turn + _busy_slot_ttl(str(slot))
    }


def _is_unconfirmed_transit(fact: Any) -> bool:
    if not isinstance(fact, dict):
        return False
    return (
        fact.get("battle_result") in ("unconfirmed", "target_retreated")
        and not fact.get("captured")
        and not fact.get("besieging")
        and not fact.get("army_no_longer_listed")
        and "unit_count_before_after" not in fact
        and "avg_strength_pct_before_after" not in fact
    )


def _merge_combat_history(
    existing: list[Any],
    updates: list[Any],
    max_entries: int | None = None,
) -> list[dict[str, Any]]:
    """Append combat updates while coalescing repeated unconfirmed transit entries and counting stalled retries."""
    max_entries = config.MAX_COMBAT_HISTORY if max_entries is None else max_entries
    merged = [dict(x) for x in existing if isinstance(x, dict)]
    for raw in updates:
        if not isinstance(raw, dict):
            continue
        new_entry = {key: value for key, value in raw.items() if key not in SAME_TURN_FIELDS}
        sig = (new_entry.get("army_cqi"), new_entry.get("target_region"), new_entry.get("target_cqi"))
        prev_stalled = 0
        # A field army can slip away, so its attempts are counted even when our army marched.
        counter = "stalled_attempts" if new_entry.get("target_region") else "attempts_without_battle"
        if sig[0] is not None and (sig[1] is not None or sig[2] is not None):
            kept: list[dict[str, Any]] = []
            for prev in merged:
                same_attack = (prev.get("army_cqi"), prev.get("target_region"), prev.get("target_cqi")) == sig
                if same_attack and _is_unconfirmed_transit(prev):
                    prev_stalled = max(prev_stalled, int(prev.get(counter) or 1))
                else:
                    if same_attack and not sig[1]:
                        prev_stalled = 0  # a battle was fought, so the chase starts over
                    kept.append(prev)
            merged = kept
        if prev_stalled > 0 and _is_unconfirmed_transit(new_entry):
            dist_ba = new_entry.get("distance_to_target_before_after")
            advanced = (
                isinstance(dist_ba, list)
                and len(dist_ba) == 2
                and isinstance(dist_ba[0], (int, float))
                and isinstance(dist_ba[1], (int, float))
                and float(dist_ba[1]) < float(dist_ba[0]) - 1.5
            )
            if not advanced and not new_entry.get("moved_closer") and not new_entry.get("transit_unobserved"):
                new_entry[counter] = prev_stalled + 1
        merged.append(new_entry)
    return merged[-max(1, int(max_entries)):]


_OLD_HISTORY_BOILERPLATE_RE = re.compile(
    r"(?:Recruitment|Construction|Repairs) results — [^.]+\."
    r"|Validation blocked [^.]+\."
    r"|Writer reported failure for [^.]+\."
    r"|Dispatch acknowledgments for [^.]+\.\s*Check game state for outcomes\."
)


def _trim_older_history(entries: list[Any]) -> list[Any]:
    """Keep the latest turn's history verbatim; strip routine receipt boilerplate from older turns."""
    if len(entries) <= 1:
        return list(entries)
    out: list[Any] = []
    for item in entries[:-1]:
        if not isinstance(item, str):
            out.append(item)
            continue
        m = re.match(r"^(Turn \d+:\s*)(.*)$", item)
        if not m:
            out.append(item)
            continue
        body = " ".join(_OLD_HISTORY_BOILERPLATE_RE.sub(" ", m.group(2)).split())
        out.append(f"{m.group(1)}{body}" if body else item)
    out.append(entries[-1])
    return out


def memory_for_prompt(memory: dict[str, Any]) -> dict[str, Any]:
    """Return a clean prompt-facing copy of memory without internal snapshot keys."""
    out: dict[str, Any] = {}
    for k, v in memory.items():
        if str(k).startswith("_") or k == "locked_slots":
            continue
        if not v and k in (
            "pending_human_deals",
            "accepted_offers_unconfirmed",
            "combat_history",
            "diplomatic_notes",
            "last_order_results",
            "strategic_plan",
        ):
            continue
        if k == "last_order_results" and isinstance(v, list):
            out[k] = _compact_order_results(v, for_prompt=True)
        elif k == "recent_history" and isinstance(v, list):
            out[k] = _trim_older_history(v)
        elif k == "strategic_plan" and isinstance(v, dict):
            out[k] = {key: value for key, value in v.items() if not key.startswith("_")}
        elif k == "pending_human_deals":
            out["pending_deals"] = v
        else:
            out[k] = v
    return out


def _safe_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool) or value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _quarantine_corrupt_file(path: Path) -> None:
    try:
        backup = path.with_name(path.name + ".corrupt.bak")
        if backup.exists():
            backup.unlink(missing_ok=True)
        path.replace(backup)
    except OSError:
        pass


def load_memory(path: Path, faction_key: str) -> dict[str, Any]:
    """Load memory JSON from disk or initialize a fresh memory dict (quarantining corrupt files)."""
    if not path.is_file():
        return default_memory(faction_key)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"Memory file {path} must contain a JSON object")
    except (OSError, ValueError, TypeError):
        _quarantine_corrupt_file(path)
        return default_memory(faction_key)
    mem = default_memory(faction_key)
    mem.update(data)
    for list_key in (
        "milestones",
        "lessons",
        "diplomatic_notes",
        "recent_history",
        "last_order_results",
        "pending_human_deals",
        "accepted_offers_unconfirmed",
        "combat_history",
    ):
        if not isinstance(mem.get(list_key), list):
            mem[list_key] = []
    for dict_key in ("declined_deals", "locked_slots"):
        if not isinstance(mem.get(dict_key), dict):
            mem[dict_key] = {}
    return mem


def note_unplayed_turns(memory: dict[str, Any], turn: int) -> None:
    """Tell the model about turns since its last one that it did not play (e.g. a used-up AI plan)."""
    last = _safe_int(memory.get("last_turn"), 0)
    if last <= 0 or turn - last < 2:
        return
    missed = f"turn {turn - 1}" if turn - last == 2 else f"turns {last + 1}-{turn - 1}"
    history = [*(memory.get("recent_history") or []),
               f"Turn {turn - 1}: You gave no orders on {missed}. Attila's own AI ran the faction."]
    memory["recent_history"] = history[-config.MAX_HISTORY:]


def sync_memory_for_turn(memory: dict[str, Any], current_turn: int) -> bool:
    """Roll back/trim future-turn AI memory when an earlier save or branch is loaded (#26)."""
    last_turn = _safe_int(memory.get("last_turn"), 0)
    if current_turn <= 0:
        return False
    accepted = memory.get("accepted_offers_unconfirmed") or []
    # Offers answered after a turn are not checkpointed. Preserve equal-turn offers for treaty
    # reconciliation, but drop future offers even when no AI turn had been played yet.
    remaining = [offer for offer in accepted
                 if isinstance(offer, dict) and _safe_int(offer.get("turn"), 0) <= current_turn]
    removed_offers = len(remaining) != len(accepted)
    if removed_offers:
        memory["accepted_offers_unconfirmed"] = remaining
    if last_turn <= 0 or current_turn > last_turn:
        return removed_offers
    if current_turn == 1:
        memory.update(default_memory(str(memory.get("faction_key") or config.FACTION_KEY)))
        memory["accepted_offers_unconfirmed"] = remaining
        memory.pop("_turn_checkpoints", None)
        memory.pop("_prev_snapshot", None)
        memory.pop("_busy_slots", None)
        memory.pop("strategic_plan", None)
        memory.pop("_last_strategic_plan_turn", None)
        memory.pop("_last_strategic_shock_turn", None)
        memory.pop("_retired_turn_plan", None)
        memory.pop("_movement_goals", None)
        memory.pop("_unfinished_orders", None)
        memory.pop("_refused_entries", None)
        return True

    checkpoints = memory.get("_turn_checkpoints")
    memory.pop("_movement_goals", None)
    memory.pop("_unfinished_orders", None)
    memory.pop("_refused_entries", None)
    if isinstance(checkpoints, dict):
        valid_turns: list[int] = []
        future_keys: list[str] = []
        for k in list(checkpoints.keys()):
            try:
                kt = int(k)
            except (TypeError, ValueError):
                continue
            if kt < current_turn:
                valid_turns.append(kt)
            else:
                future_keys.append(k)
        for fk in future_keys:
            checkpoints.pop(fk, None)
        if valid_turns:
            best_turn = max(valid_turns)
            ck = checkpoints.get(str(best_turn))
            if isinstance(ck, dict):
                restored = copy.deepcopy(ck)
                for key in _CHECKPOINT_KEYS:
                    if key in restored:
                        memory[key] = restored[key]
                    elif key in ("strategic_plan", "current_goal", "plan_notes", "_retired_turn_plan"):
                        memory.pop(key, None)
        else:
            # No prior checkpoint exists before current_turn: clear transient and untagged
            # future-timeline fields so abandoned plans/goals do not leak into the reloaded turn.
            memory["current_goal"] = default_memory(str(memory.get("faction_key") or config.FACTION_KEY))["current_goal"]
            memory["plan_notes"] = ""
            memory.pop("strategic_plan", None)
            memory.pop("_retired_turn_plan", None)
            memory["last_order_results"] = []
            memory["locked_slots"] = {}
            memory.pop("_busy_slots", None)
            memory.pop("_prev_snapshot", None)

    milestones_out: list[str] = []
    for item in memory.get("milestones") or []:
        if not isinstance(item, str):
            continue
        m = _MILESTONE_TURN_RE.match(item.strip())
        if m and int(m.group(1)) >= current_turn:
            continue
        milestones_out.append(item)
    memory["milestones"] = milestones_out

    dip_notes_out: list[str] = []
    for item in memory.get("diplomatic_notes") or []:
        if not isinstance(item, str):
            continue
        m = _MILESTONE_TURN_RE.match(item.strip())
        if m and int(m.group(1)) >= current_turn:
            continue
        dip_notes_out.append(item)
    memory["diplomatic_notes"] = dip_notes_out

    history_out: list[str] = []
    for item in memory.get("recent_history") or []:
        if not isinstance(item, str):
            continue
        m = _HISTORY_TURN_RE.match(item.strip())
        if m and int(m.group(1)) >= current_turn:
            continue
        history_out.append(item)
    memory["recent_history"] = history_out
    memory["combat_history"] = [
        fact for fact in memory.get("combat_history") or []
        if isinstance(fact, dict) and _safe_int(fact.get("turn"), 0) < current_turn
        and _safe_int(fact.get("resolved_turn"), 0) < current_turn
    ]

    declined = memory.get("declined_deals")
    if isinstance(declined, dict):
        for dk in list(declined.keys()):
            rec = declined.get(dk)
            if isinstance(rec, dict) and _safe_int(rec.get("last_turn"), 0) >= current_turn:
                del declined[dk]

    pending = memory.get("pending_human_deals")
    if isinstance(pending, list):
        memory["pending_human_deals"] = [
            d for d in pending if isinstance(d, dict) and _safe_int(d.get("turn"), 0) < current_turn
        ]

    prev_snap = memory.get("_prev_snapshot")
    if isinstance(prev_snap, dict) and int(prev_snap.get("turn") or 0) >= current_turn:
        memory["_prev_snapshot"] = {}

    strat_plan = memory.get("strategic_plan")
    if isinstance(strat_plan, dict) and int(strat_plan.get("turn") or 0) >= current_turn:
        memory.pop("strategic_plan", None)
    if int(memory.get("_last_strategic_plan_turn") or 0) >= current_turn:
        memory["_last_strategic_plan_turn"] = 0
    if int(memory.get("_last_strategic_shock_turn") or 0) >= current_turn:
        memory["_last_strategic_shock_turn"] = 0
    retired = memory.get("_retired_turn_plan")
    if isinstance(retired, dict) and int(retired.get("turn") or 0) >= current_turn:
        memory.pop("_retired_turn_plan", None)

    busy = memory.get("_busy_slots")
    if isinstance(busy, dict):
        for sk in list(busy.keys()):
            if not isinstance(busy[sk], int) or busy[sk] >= current_turn or current_turn > busy[sk] + _busy_slot_ttl(str(sk)):
                del busy[sk]

    memory["last_turn"] = min(int(memory.get("last_turn") or 0), max(0, current_turn - 1))
    return True


def snapshot_from_briefing(briefing: dict[str, Any]) -> dict[str, Any]:
    """Extract compact turn state for turn-over-turn milestone diffing."""
    our = briefing.get("our_faction") or {}
    armies: dict[str, dict[str, Any]] = {}
    for army in our.get("armies") or []:
        if not isinstance(army, dict):
            continue
        key_id = army.get("force_cqi") if army.get("force_cqi") is not None else army.get("cqi")
        if key_id is None:
            continue
        armies[str(key_id)] = {
            "cqi": army.get("cqi"),
            "name": army.get("name") or f"Force {key_id}",
            "unit_count": int(army.get("unit_count") or 0),
            "army_value": int(army.get("army_value") or 0),
            "avg_strength_pct": float(army.get("avg_strength_pct") or 0.0),
            "region": army.get("region_name") or army.get("region_key") or "at sea",
        }
    regions = {
        str(r["key"]): str(r.get("name") or r["key"])
        for r in (our.get("regions") or [])
        if isinstance(r, dict) and r.get("key")
    }
    notable = {
        str(f["key"]): {
            "name": str(f.get("name") or f["key"]),
            "total_regions": int(f.get("total_regions") or 0),
            "treaties": list(f.get("treaties_with_us") or []),
        }
        for f in (briefing.get("notable_factions") or [])
        if isinstance(f, dict) and f.get("key")
    }
    return {
        "turn": int(briefing.get("turn") or 0),
        "treasury": int(our.get("treasury") or 0) if isinstance(our.get("treasury"), (int, float)) else None,
        "armies": armies,
        "regions": regions,
        "at_war_with": list(our.get("at_war_with") or []),
        "notable": notable,
    }


def _append_milestone(milestones: list[str], item: str, *, max_milestones: int) -> None:
    text = item.strip()
    if not text or text in milestones:
        return
    milestones.append(text)
    if max_milestones < 1:
        max_milestones = 1
    while len(milestones) > max_milestones:
        if len(milestones) == 1:
            break
        old = milestones.pop(0)
        head = milestones[0]
        prefix = "Earlier: "
        old_body = old[len(prefix) :] if old.startswith(prefix) else old
        head_body = head[len(prefix) :] if head.startswith(prefix) else head
        body = f"{old_body}; {head_body}" if old_body and head_body else (head_body or old_body)
        # Keep the compressed summary bounded by dropping the oldest entries first so newer history isn't truncated.
        max_body = 240 - len(prefix)
        while len(body) > max_body and "; " in body:
            body = body.split("; ", 1)[1]
        if len(body) > max_body:
            body = body[:max_body]
        milestones[0] = f"{prefix}{body}"


def _clear_deals_for_target_treaties(
    declined: dict[str, dict[str, Any]],
    target: str,
    treaties: list[str],
) -> None:
    if not target or not treaties:
        return
    tset = set(treaties)
    for k in list(declined.keys()):
        if not k.startswith(f"{target}:"):
            continue
        toks = set(k.split(":", 1)[1].split(","))
        if toks & tset:
            del declined[k]


def _transfer_or_disband_cqis(memory: dict[str, Any]) -> set[Any]:
    cqis: set[Any] = set()
    for batch in memory.get("last_order_results") or []:
        if not isinstance(batch, dict):
            continue
        for cqi in batch.get("_roster_cqis") or []:
            if cqi is not None:
                cqis.add(cqi)
        for o in batch.get("valid_orders") or []:
            if isinstance(o, dict) and o.get("type") in ("transfer_units", "disband_unit", "merge_units"):
                if o.get("cqi") is not None:
                    cqis.add(o.get("cqi"))
    return cqis


def _deal_treaties_active(
    actions: list[str],
    *,
    target: str,
    our: dict[str, Any],
    fac: dict[str, Any] | None,
) -> bool | None:
    """Return True if all treaty actions are now active with `target`, False if absent, None for gold-only."""
    treaty_acts = [a for a in actions if a and a not in ("payments", "gold")]
    if not treaty_acts:
        return None
    tset = set((fac or {}).get("treaties_with_us") or [])
    war_set = set(our.get("at_war_with") or [])
    trading = set(our.get("trading_with") or [])
    naps = set(our.get("non_aggression_pacts_with") or [])
    def_allies = set(our.get("defensive_allies_with") or [])
    mil_allies = set(our.get("military_allies_with") or [])
    allies = set(our.get("allied_with") or [])
    access = set(our.get("military_access_with") or [])
    vassals = set(our.get("vassals") or [])

    for act in treaty_acts:
        if act == "peace":
            if target in war_set or (fac and fac.get("relation") == "at_war"):
                return False
        elif act in ("trade", "trade_agreement"):
            if "trade_agreement" not in tset and target not in trading:
                return False
        elif act in ("nap", "non_aggression", "non_aggression_pact"):
            if "non_aggression_pact" not in tset and target not in naps:
                return False
        elif act == "military_access":
            if "military_access" not in tset and target not in access:
                return False
        elif act == "defensive_alliance":
            if not (tset & {"defensive_alliance", "military_alliance", "alliance"}) and target not in (def_allies | mil_allies | allies):
                return False
        elif act == "military_alliance":
            if "military_alliance" not in tset and target not in mil_allies:
                return False
        elif act in ("vassal", "client_state", "make_tributary"):
            if "target_is_our_vassal" not in tset and target not in vassals:
                return False
        else:
            return False
    return True


MAX_UNCONFIRMED_ACCEPTED_OFFERS = 8


def note_accepted_offer(
    memory: dict[str, Any], *, turn: int, proposer: str, actions: list[str], note: str,
) -> dict[str, Any]:
    """Remember an offer this faction ACCEPTED as unconfirmed, instead of as a fact.

    The game may never apply it: the player can reload a save from the same turn, or the deal can
    fail in the engine. `reconcile_accepted_offers` checks the live treaties on the faction's next
    turn and only then writes "confirmed" or "NOT in effect" into recent_history.
    """
    pending = [d for d in (memory.get("accepted_offers_unconfirmed") or []) if isinstance(d, dict)]
    pending = [d for d in pending if not (d.get("proposer") == proposer and d.get("actions") == actions)]
    pending.append({"turn": int(turn or 0), "proposer": proposer, "actions": actions, "note": note[:300]})
    memory["accepted_offers_unconfirmed"] = pending[-MAX_UNCONFIRMED_ACCEPTED_OFFERS:]
    return memory


def reconcile_accepted_offers(memory: dict[str, Any], briefing: dict[str, Any]) -> list[dict[str, Any]]:
    """Confirm or drop accepted offers by comparing them with the live treaties in the briefing."""
    pending = [d for d in (memory.get("accepted_offers_unconfirmed") or []) if isinstance(d, dict)]
    if not pending:
        return []
    cur_turn = int(briefing.get("turn") or 0)
    our = briefing.get("our_faction") or {}
    fac_by_key = {f.get("key"): f for f in (briefing.get("notable_factions") or []) if isinstance(f, dict) and f.get("key")}
    history = list(memory.get("recent_history") or [])
    resolved: list[dict[str, Any]] = []
    awaiting_readback: list[dict[str, Any]] = []
    for deal in pending:
        proposer = str(deal.get("proposer") or "")
        acts = [str(a) for a in (deal.get("actions") or []) if str(a)]
        label = ",".join(acts) or "deal"
        other = fac_by_key.get(proposer)
        if "peace" in acts and not isinstance(our.get("at_war_with"), list) and not (other or {}).get("relation"):
            awaiting_readback.append(deal)
            continue
        active = _deal_treaties_active(acts, target=proposer, our=our, fac=other)
        if active is True:
            text = f"Accepted [{label}] from {proposer}; confirmed in effect. {deal.get('note') or ''}".strip()
            outcome = "confirmed"
        elif active is False:
            text = (f"The [{label}] deal with {proposer} accepted on T{deal.get('turn')} is NOT in effect "
                    "(the save was reloaded or the deal failed). Trust the current treaties, not earlier talk of it.")
            outcome = "not_in_effect"
        else:
            text = f"Accepted [{label}] from {proposer} (gold only; not verifiable from treaties). {deal.get('note') or ''}".strip()
            outcome = "unverifiable"
        history.append(f"Turn {cur_turn or deal.get('turn')}: {text}")
        resolved.append({**deal, "outcome": outcome})
    memory["recent_history"] = history[-config.MAX_HISTORY:]
    memory["accepted_offers_unconfirmed"] = awaiting_readback
    return resolved


def reconcile_pending_human_deals(
    memory: dict[str, Any],
    briefing: dict[str, Any],
    *,
    popup_cleared: bool = False,
    max_milestones: int | None = None,
) -> list[dict[str, Any]]:
    """Resolve pending human-targeted deals by comparing against current active treaties & offers (#24)."""
    max_milestones = config.MAX_MILESTONES if max_milestones is None else max_milestones
    pending = list(memory.get("pending_human_deals") or [])
    if not pending:
        return []
    cur_turn = int(briefing.get("turn") or 0)
    our = briefing.get("our_faction") or {}
    fac_by_key = {f.get("key"): f for f in (briefing.get("notable_factions") or []) if isinstance(f, dict) and f.get("key")}
    incoming_from = {
        str(o.get("proposer") or o.get("from_faction") or "")
        for o in (briefing.get("incoming_offers") or [])
        if isinstance(o, dict)
    }

    milestones = memory.setdefault("milestones", [])
    declined = memory.setdefault("declined_deals", {})
    still_pending: list[dict[str, Any]] = []
    resolved: list[dict[str, Any]] = []

    for deal in pending:
        if not isinstance(deal, dict):
            continue
        deal_turn = int(deal.get("turn") or 0)
        if not popup_cleared and cur_turn <= deal_turn:
            still_pending.append(deal)
            continue
        tgt = str(deal.get("target") or "")
        acts = [str(a) for a in (deal.get("actions") or []) if str(a)]
        offer_gold = int(deal.get("offer_gold") or 0)
        demand_gold = int(deal.get("demand_gold") or 0)
        if not tgt:
            continue

        fac = fac_by_key.get(tgt)
        active = _deal_treaties_active(acts, target=tgt, our=our, fac=fac)
        countered = tgt in incoming_from
        act_label = ",".join(acts) if acts else "gold"
        deal_key = f"{tgt}:{act_label}"
        milestone_turn = cur_turn or deal_turn

        if active is True:
            declined.pop(deal_key, None)
            _clear_deals_for_target_treaties(declined, tgt, acts)
            _append_milestone(
                milestones,
                f"T{milestone_turn}: {tgt} accepted deal [{act_label}]",
                max_milestones=max_milestones,
            )
            resolved.append({**deal, "outcome": "accepted"})
        elif countered:
            prev_rec = declined.get(deal_key) or {}
            declined[deal_key] = {
                "last_turn": milestone_turn,
                "max_gold": max(int(prev_rec.get("max_gold") or 0), offer_gold),
                "fails": int(prev_rec.get("fails") or 0) + 1,
            }
            _append_milestone(
                milestones,
                f"T{milestone_turn}: {tgt} counter-offered on [{act_label}]",
                max_milestones=max_milestones,
            )
            resolved.append({**deal, "outcome": "counter_offered"})
        elif active is None:
            t_delta = our.get("treasury_change_last_turn")
            gold_accepted = isinstance(t_delta, int) and (
                (demand_gold > 0 and t_delta >= demand_gold)
                or (offer_gold > 0 and t_delta <= -offer_gold)
            )
            if gold_accepted:
                declined.pop(deal_key, None)
                _append_milestone(
                    milestones,
                    f"T{milestone_turn}: {tgt} accepted gold deal [{act_label}]",
                    max_milestones=max_milestones,
                )
                resolved.append({**deal, "outcome": "accepted"})
            else:
                resolved.append({**deal, "outcome": "completed"})
        elif active is False or offer_gold > 0 or demand_gold > 0:
            prev_rec = declined.get(deal_key) or {}
            declined[deal_key] = {
                "last_turn": milestone_turn,
                "max_gold": max(int(prev_rec.get("max_gold") or 0), offer_gold),
                "fails": int(prev_rec.get("fails") or 0) + 1,
            }
            _append_milestone(
                milestones,
                f"T{milestone_turn}: {tgt} declined deal [{act_label}] (offer_gold={offer_gold})",
                max_milestones=max_milestones,
            )
            resolved.append({**deal, "outcome": "declined"})

    memory["pending_human_deals"] = still_pending
    return resolved


def _last_battle_text(state: dict[str, Any], cqi: Any, since_turn: int) -> str:
    """How the last battle of an army ended and against whom, from the game's own battle events."""
    window = state.get("audit_event_window")
    events = (window.get("events") if isinstance(window, dict) else None) or []
    for event in reversed(events):
        battle = event.get("battle")
        if not isinstance(battle, dict) or int(event.get("turn") or 0) < since_turn:
            continue
        for ours, theirs in (("attacker", "defender"), ("defender", "attacker")):
            if battle.get(f"{ours}_cqi") != cqi:
                continue
            enemy = battle.get(f"{theirs}_cqi")
            factions = state.get("factions") or []
            against = next((
                f"{' '.join(filter(None, (c.get('forename'), c.get('surname'))))} ({f.get('name') or f.get('key')})"
                for f in factions for c in f.get("characters") or [] if c.get("cqi") == enemy
            ), None)
            if against is None:  # a dead or garrison commander: the event still names the faction
                key = next((e["char_faction"] for e in events if e.get("char_cqi") == enemy and e.get("char_faction")), None)
                against = next((f.get("name") or key for f in factions if key and f.get("key") == key), key or "an unknown army")
            result = str(battle.get(f"{ours}_battle_result") or "battle").replace("_", " ")
            return f"; last battle: {result} against {against}"
    return ""


def _lost_army_text(turn: int, army: dict[str, Any], state: dict[str, Any] | None, since_turn: int) -> str:
    return (
        f"T{turn}: Lost {army.get('name')}'s {int(army.get('unit_count') or 0)}-unit army near {army.get('region')}"
        + _last_battle_text(state or {}, army.get("cqi"), since_turn)
    )


def note_armies_lost_since(memory: dict[str, Any], state: dict[str, Any], faction_key: str) -> None:
    """For a court that answers a letter outside its own turn: armies gone since its last recorded turn."""
    own = next((f for f in state.get("factions") or [] if f.get("key") == faction_key), None)
    prev = memory.get("_prev_snapshot")
    if own is None or not isinstance(prev, dict):
        return
    alive = {str(force.get("force_cqi")) for force in own.get("forces") or []}
    planned = _transfer_or_disband_cqis(memory)
    memory["milestones"] = list(memory.get("milestones") or []) + [
        _lost_army_text(int(state.get("turn") or 0), army, state, int(prev.get("turn") or 0))
        for force_cqi, army in (prev.get("armies") or {}).items()
        if force_cqi not in alive and army.get("cqi") not in planned and int(army.get("unit_count") or 0) >= 2
    ]


def _forget_destroyed_factions(memory: dict[str, Any], living: set[Any]) -> None:
    """Drop refused deals and planned diplomacy with factions that no longer exist."""
    declined = memory["declined_deals"]
    for deal_key in [key for key in declined if key.split(":", 1)[0] not in living]:
        del declined[deal_key]
    plan = memory.get("strategic_plan")
    if isinstance(plan, dict) and plan.get("diplomacy_moves"):
        plan["diplomacy_moves"] = [m for m in plan["diplomacy_moves"] if m.get("target_faction_key") in living]


def record_turn_observations(
    memory: dict[str, Any],
    briefing: dict[str, Any],
    *,
    turn: int,
    max_milestones: int | None = None,
    state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare previous saved snapshot against current briefing to update milestones."""
    max_milestones = config.MAX_MILESTONES if max_milestones is None else max_milestones
    updated = copy.deepcopy(memory)
    updated["milestones"] = list(updated.get("milestones") or [])
    updated["declined_deals"] = dict(updated.get("declined_deals") or {})
    updated["pending_human_deals"] = list(updated.get("pending_human_deals") or [])

    sync_memory_for_turn(updated, turn)
    update_strategic_plan_changes(updated, briefing)
    reconcile_pending_human_deals(updated, briefing, max_milestones=max_milestones)
    reconcile_accepted_offers(updated, briefing)
    our_hr = (briefing.get("our_faction") or {}).get("home_region")
    if isinstance(our_hr, str) and our_hr.strip():
        updated["home_region"] = our_hr.strip()

    prev = updated.get("_prev_snapshot")
    cur = snapshot_from_briefing(briefing)
    if not isinstance(prev, dict) or not prev:
        updated["_prev_snapshot"] = cur
        return updated

    prev_turn = int(prev.get("turn") or 0)
    if turn <= prev_turn:
        return updated

    milestones = updated["milestones"]
    declined = updated["declined_deals"]
    notable_cur = cur.get("notable") or {}
    notable_prev = prev.get("notable") or {}
    planned_roster_cqis = _transfer_or_disband_cqis(updated)

    def fname(fkey: str) -> str:
        info = notable_cur.get(fkey) or notable_prev.get(fkey) or {}
        return str(info.get("name") or fkey)

    # 1. Regions captured / lost
    prev_regs = prev.get("regions") or {}
    cur_regs = cur.get("regions") or {}
    for rkey, rname in cur_regs.items():
        if rkey not in prev_regs:
            _append_milestone(milestones, f"T{turn}: Captured {rname}", max_milestones=max_milestones)
    for rkey, rname in prev_regs.items():
        if rkey not in cur_regs:
            _append_milestone(milestones, f"T{turn}: Lost {rname}", max_milestones=max_milestones)

    # 2. Wars & treaties
    prev_war = set(prev.get("at_war_with") or [])
    cur_war = set(cur.get("at_war_with") or [])
    for fkey in sorted(cur_war - prev_war):
        _append_milestone(milestones, f"T{turn}: War started with {fname(fkey)}", max_milestones=max_milestones)
    living = {f.get("key") for f in (state or {}).get("factions") or []}  # the game lists no destroyed factions
    for fkey in sorted(prev_war - cur_war):
        if living and fkey not in living:
            _append_milestone(milestones, f"T{turn}: {fname(fkey)} eliminated", max_milestones=max_milestones)
        else:
            _append_milestone(milestones, f"T{turn}: Peace with {fname(fkey)}", max_milestones=max_milestones)

    for fkey, cur_info in notable_cur.items():
        old_t = set((notable_prev.get(fkey) or {}).get("treaties") or [])
        new_t = [t for t in (cur_info.get("treaties") or []) if t not in old_t]
        if new_t:
            _append_milestone(
                milestones,
                f"T{turn}: Signed {','.join(new_t)} with {fname(fkey)}",
                max_milestones=max_milestones,
            )
            _clear_deals_for_target_treaties(declined, fkey, new_t)

    if living:
        _forget_destroyed_factions(updated, living)

    # 3. Armies wiped out or heavily battered
    prev_armies = prev.get("armies") or {}
    cur_armies = cur.get("armies") or {}
    for fid, pa in prev_armies.items():
        cqi = pa.get("cqi")
        if cqi in planned_roster_cqis:
            continue
        p_units = int(pa.get("unit_count") or 0)
        p_val = int(pa.get("army_value") or 0)
        ca = cur_armies.get(fid)
        if ca is None:
            if p_units >= 2:
                _append_milestone(
                    milestones,
                    _lost_army_text(turn, pa, state, prev_turn),
                    max_milestones=max_milestones,
                )
            continue
        c_units = int(ca.get("unit_count") or 0)
        c_val = int(ca.get("army_value") or 0)
        val_drop = p_val > 0 and c_val <= int(p_val * 0.55)
        # The value follows the strength of the units: fewer units with the same value were only combined.
        unit_drop = p_units >= 4 and c_units <= p_units - 3 and (not p_val or c_val < p_val * 0.9)
        if val_drop or unit_drop:
            _append_milestone(
                milestones,
                f"T{turn}: {ca.get('name')}'s army battered ({p_units}->{c_units} units) near {ca.get('region')}",
                max_milestones=max_milestones,
            )

    updated["_prev_snapshot"] = cur
    return updated


def append_diplomatic_note(
    memory: dict[str, Any],
    note: str,
    *,
    turn: int,
    counterpart: str | None = None,
    max_notes: int | None = None,
) -> None:
    """Append a bounded turn-stamped diplomatic takeaway or commitment to memory."""
    max_notes = config.MAX_DIPLOMACY_NOTES if max_notes is None else max_notes
    text = str(note or "").strip()
    if not text:
        return
    notes = list(memory.get("diplomatic_notes") or [])
    if not _MILESTONE_TURN_RE.match(text):
        prefix = f"T{turn} ({counterpart}):" if counterpart else f"T{turn}:"
        formatted = f"{prefix} {text}"
    else:
        formatted = text
    formatted = formatted[:220]
    if notes and notes[-1] == formatted:
        return
    notes = [item for item in notes if item != formatted]
    notes.append(formatted)
    memory["diplomatic_notes"] = notes[-max(1, int(max_notes)):]


def apply_memory_update(
    memory: dict[str, Any],
    update: dict[str, Any] | None,
    *,
    turn: int,
    order_results: list[dict[str, Any]] | None = None,
    new_locked_slots: dict[str, str] | None = None,
    new_busy_slots: set[str] | None = None,
    cleared_busy_slots: set[str] | None = None,
    deal_outcomes: list[dict[str, Any]] | None = None,
    combat_updates: list[dict[str, Any]] | None = None,
    snapshot: dict[str, Any] | None = None,
    save_checkpoint: bool = True,
    max_history: int | None = None,
    max_milestones: int | None = None,
    max_lessons: int | None = None,
    max_diplomacy_notes: int | None = None,
) -> dict[str, Any]:
    """Return an updated copy of memory without letting history grow unbounded."""
    max_history = config.MAX_HISTORY if max_history is None else max_history
    max_milestones = config.MAX_MILESTONES if max_milestones is None else max_milestones
    max_lessons = config.MAX_LESSONS if max_lessons is None else max_lessons
    max_diplomacy_notes = config.MAX_DIPLOMACY_NOTES if max_diplomacy_notes is None else max_diplomacy_notes
    locked = dict(memory.get("locked_slots") or {})
    if new_locked_slots:
        locked.update(new_locked_slots)
    busy = {
        str(k): v
        for k, v in (memory.get("_busy_slots") or {}).items()
        if isinstance(v, int) and turn <= v + _busy_slot_ttl(str(k))
    }
    for bs in new_busy_slots or ():
        busy[str(bs)] = turn
    for cbs in cleared_busy_slots or ():
        busy.pop(str(cbs), None)

    declined = {
        k: dict(v)
        for k, v in (memory.get("declined_deals") or {}).items()
        if isinstance(v, dict) and (turn <= 0 or (turn - int(v.get("last_turn") or 0)) <= config.DECLINED_DEAL_TURNS)
    }
    pending_human = [dict(d) for d in (memory.get("pending_human_deals") or []) if isinstance(d, dict)]
    for do in deal_outcomes or []:
        tgt = str(do.get("target") or "")
        acts = [str(a) for a in (do.get("actions") or []) if str(a)]
        if not tgt:
            continue
        deal_key = f"{tgt}:{','.join(acts) if acts else 'gold'}"
        if do.get("accepted") is True:
            declined.pop(deal_key, None)
            _clear_deals_for_target_treaties(declined, tgt, acts)
            pending_human = [d for d in pending_human if d.get("target") != tgt]
        elif do.get("rejected_by_target") or do.get("unavailable"):
            prev_rec = declined.get(deal_key) or {}
            declined[deal_key] = {
                "last_turn": turn,
                "max_gold": max(int(prev_rec.get("max_gold") or 0), int(do.get("offer_gold") or 0)),
                "fails": int(prev_rec.get("fails") or 0) + 1,
                **({"unavailable": True} if do.get("unavailable") else {}),
            }
            if do.get("auto_fallback"):
                # Make it explicit to the model that Python already tried this paid offer for it.
                declined[deal_key]["note"] = (
                    f"automatic {int(do.get('offer_gold') or 0)}-gold peace offer after your free peace offer, refused on turn {turn}"
                )
            pending_human = [d for d in pending_human if d.get("target") != tgt]
        elif do.get("dispatched_to_human"):
            pending_human = [d for d in pending_human if d.get("target") != tgt]
            pending_human.append(
                {
                    "turn": turn,
                    "target": tgt,
                    "actions": acts,
                    "offer_gold": int(do.get("offer_gold") or 0),
                    "demand_gold": int(do.get("demand_gold") or 0),
                }
            )

    lessons = [str(x).strip() for x in (memory.get("lessons") or []) if isinstance(x, str) and x.strip()]
    dip_notes = [str(x).strip() for x in (memory.get("diplomatic_notes") or []) if isinstance(x, str) and x.strip()]
    updated: dict[str, Any] = {
        **memory,
        "last_turn": turn if save_checkpoint else int(memory.get("last_turn") or 0),
        "milestones": list(memory.get("milestones") or [])[-max_milestones:],
        "declined_deals": declined,
        "pending_human_deals": pending_human,
        "lessons": lessons[-max_lessons:],
        "diplomatic_notes": dip_notes[-max_diplomacy_notes:],
        "recent_history": list(memory.get("recent_history") or []),
        "last_order_results": (
            _compact_order_results(list(order_results), for_prompt=False)
            if order_results is not None
            else list(memory.get("last_order_results") or [])
        ),
        "locked_slots": locked,
        "combat_history": _merge_combat_history(
            list(memory.get("combat_history") or []),
            list(combat_updates or []),
            max_entries=config.MAX_COMBAT_HISTORY,
        ),
    }
    if busy:
        updated["_busy_slots"] = busy
    else:
        updated.pop("_busy_slots", None)
    if snapshot is not None:
        updated["_prev_snapshot"] = snapshot

    if isinstance(update, dict):
        goal = update.get("current_goal")
        if isinstance(goal, str) and goal.strip():
            updated["current_goal"] = goal.strip()
        notes = update.get("plan_notes")
        if isinstance(notes, str):
            updated["plan_notes"] = notes.strip()
        if isinstance(update.get("lessons"), list):
            cleaned_lessons: list[str] = []
            for item in update["lessons"]:
                if isinstance(item, str) and item.strip() and item.strip() not in cleaned_lessons:
                    cleaned_lessons.append(item.strip())
            updated["lessons"] = cleaned_lessons[-max_lessons:]
        elif isinstance(update.get("add_lesson"), str) and update["add_lesson"].strip():
            nl = update["add_lesson"].strip()
            cur_l = list(updated["lessons"])
            if nl not in cur_l:
                cur_l.append(nl)
            updated["lessons"] = cur_l[-max_lessons:]
        turn_note = update.get("turn_note")
        if isinstance(turn_note, str) and turn_note.strip():
            note = turn_note.strip()
            prefix = f"Turn {turn}:"
            if note.lower().startswith(prefix.lower()):
                note = note[len(prefix) :].strip()
            updated["recent_history"].append(f"Turn {turn}: {note}")
            updated["recent_history"] = updated["recent_history"][-max_history:]
        if isinstance(update.get("diplomatic_notes"), list):
            cleaned_notes: list[str] = []
            for item in update["diplomatic_notes"]:
                if isinstance(item, str) and item.strip() and item.strip() not in cleaned_notes:
                    cleaned_notes.append(item.strip()[:220])
            updated["diplomatic_notes"] = cleaned_notes[-max_diplomacy_notes:]
        elif isinstance(update.get("diplomatic_note"), str) and update["diplomatic_note"].strip():
            append_diplomatic_note(
                updated,
                update["diplomatic_note"],
                turn=turn,
                counterpart=str(update.get("diplomatic_counterpart") or "").strip() or None,
                max_notes=max_diplomacy_notes,
            )

    if save_checkpoint and turn > 0:
        checkpoints = dict(memory.get("_turn_checkpoints") or {})
        checkpoints[str(turn)] = {
            key: copy.deepcopy(updated[key])
            for key in _CHECKPOINT_KEYS
            if key in updated
        }
        int_keys = sorted(
            (int(k) for k in checkpoints if str(k).lstrip("-").isdigit()),
        )
        for old_k in int_keys[:-MAX_CHECKPOINTS]:
            checkpoints.pop(str(old_k), None)
        updated["_turn_checkpoints"] = checkpoints
    return updated


def save_memory(path: Path, memory: dict[str, Any]) -> None:
    """Persist memory JSON atomically to disk with short Windows lock retries."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(memory, indent=2, ensure_ascii=False) + "\n"
    tmp_path = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp_path.write_text(payload, encoding="utf-8")
    try:
        for attempt in range(6):
            try:
                os.replace(tmp_path, path)
                return
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.015 * (attempt + 1))
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def detect_strategic_shock(
    prev_snapshot: dict[str, Any] | None,
    curr_snapshot: dict[str, Any] | None,
    *,
    turn: int,
) -> str | None:
    """Detect a major strategic inflection between prev_snapshot and curr_snapshot."""
    if not isinstance(prev_snapshot, dict) or not isinstance(curr_snapshot, dict):
        return None
    prev_turn = int(prev_snapshot.get("turn") or 0)
    if prev_turn <= 0 or prev_turn >= int(turn):
        return None

    prev_regs = set((prev_snapshot.get("regions") or {}).keys())
    curr_regs = set((curr_snapshot.get("regions") or {}).keys())
    lost_regs = sorted(prev_regs - curr_regs)
    if lost_regs:
        return f"lost_region:{lost_regs[0]}"
    gained_regs = sorted(curr_regs - prev_regs)
    if gained_regs:
        return f"captured_region:{gained_regs[0]}"

    prev_wars = set(prev_snapshot.get("at_war_with") or [])
    curr_wars = set(curr_snapshot.get("at_war_with") or [])
    new_wars = sorted(curr_wars - prev_wars)
    if new_wars:
        return f"war_started:{new_wars[0]}"
    if prev_wars and not curr_wars:
        return "all_wars_ended"

    prev_armies = prev_snapshot.get("armies") or {}
    curr_armies = curr_snapshot.get("armies") or {}
    for cqi in sorted(set(prev_armies.keys()) - set(curr_armies.keys())):
        if int((prev_armies.get(cqi) or {}).get("unit_count") or 0) >= 6:
            return f"army_lost:{cqi}"
    return None


def should_run_strategic_review(
    memory: dict[str, Any],
    turn: int,
    *,
    interval: int | None = None,
    shock_cooldown: int | None = None,
    stagger_offset: int = 0,
    shock_reason: str | None = None,
    explicit: bool | None = None,
    execute: bool = True,
) -> tuple[bool, str | None]:
    """Decide whether a higher-thinking grand strategy review should run on this turn."""
    eff_interval = int(config.STRATEGIC_PLAN_INTERVAL if interval is None else interval)
    eff_cooldown = int(config.STRATEGIC_PLAN_SHOCK_COOLDOWN if shock_cooldown is None else shock_cooldown)
    if explicit is True:
        return True, (f"shock:{shock_reason}" if shock_reason else "explicit")
    if explicit is False:
        return False, None
    if not execute or eff_interval <= 0 or turn <= 0:
        return False, None
    last_plan = int(memory.get("_last_strategic_plan_turn") or 0)
    last_shock = int(memory.get("_last_strategic_shock_turn") or 0)
    offset = max(0, int(stagger_offset)) % eff_interval

    if last_plan <= 0:
        if turn >= eff_interval + offset:
            return True, "periodic"
        if shock_reason and turn >= eff_interval and (turn - last_shock >= max(1, eff_cooldown)):
            return True, f"shock:{shock_reason}"
        return False, None

    if turn - last_plan >= eff_interval:
        return True, "periodic"
    if shock_reason and (turn - max(last_plan, last_shock) >= max(1, eff_cooldown)):
        return True, f"shock:{shock_reason}"
    return False, None


def _clip_clean(text: Any, limit: int) -> str:
    s = str(text or "").strip()
    if len(s) <= limit:
        return s
    cut = s[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return cut if len(cut) >= limit // 2 else s[:limit]


def _known_region_owners(briefing: dict[str, Any]) -> dict[str, str]:
    owners: dict[str, str] = {}
    for faction in briefing.get("notable_factions") or []:
        if not isinstance(faction, dict):
            continue
        for region in faction.get("nearby_regions") or []:
            if region.get("key") and faction.get("key"):
                owners[region["key"]] = faction["key"]
    our = briefing.get("our_faction") or {}
    for region in our.get("regions") or []:
        for neighbor in region.get("adjacent") or []:
            if neighbor.get("key") and neighbor.get("owner"):
                owners[neighbor["key"]] = neighbor["owner"]
        if region.get("key") and our.get("key"):
            owners[region["key"]] = our["key"]
    return owners


def _turn_plan_version(memory: dict[str, Any]) -> list[Any]:
    return [memory.get(key) for key in ("last_turn", "current_goal", "plan_notes")]


def bind_strategic_plan(
    plan: dict[str, Any], memory: dict[str, Any], briefing: dict[str, Any],
) -> dict[str, Any]:
    """Attach facts observed when the Strategist conceived the plan."""
    bound = dict(plan)
    raw = plan.get("objective")
    objective: dict[str, Any] = {}
    if isinstance(raw, dict):
        for field in ("region_key", "requires_war_with", "requires_peace_with"):
            if isinstance(raw.get(field), str) and raw[field].strip():
                objective[field] = raw[field].strip()[:80]
        if isinstance(raw.get("required_cqis"), list):
            cqis = [c for c in raw["required_cqis"] if type(c) is int][:12]
            if cqis:
                objective["required_cqis"] = cqis
    bound["objective"] = objective
    named = [objective.get("region_key"), *(
        d.get("target_region_key") for d in (plan.get("army_directives") or []) if isinstance(d, dict)
    )]
    owners = _known_region_owners(briefing)
    if region_owners := {region: owners[region] for region in named if region in owners}:
        bound["_region_owners"] = region_owners
    bound["_army_forces"] = {
        str(a["cqi"]): a["force_cqi"] for a in (briefing.get("our_faction") or {}).get("armies") or []
        if a.get("cqi") is not None and a.get("force_cqi") is not None
    }
    bound["source_turn"] = int(briefing.get("turn") or 0)
    if isinstance(plan.get("retire_turn_plan"), str) and plan["retire_turn_plan"].strip():
        bound["_reviewed_turn_plan"] = _turn_plan_version(memory)
    return bound


def _strategic_plan_changes(plan: dict[str, Any], briefing: dict[str, Any]) -> list[str]:
    """Facts that differ from when the plan was made. The model decides what they mean for the plan."""
    our = briefing.get("our_faction") or {}
    objective = plan.get("objective") if isinstance(plan.get("objective"), dict) else {}
    directives = [d for d in (plan.get("army_directives") or []) if isinstance(d, dict)]
    changes: list[str] = []

    owners = _known_region_owners(briefing)
    own_regions = our.get("regions")
    full_region_list = isinstance(own_regions, list) and not our.get("interior_summary") and (
        len(own_regions) == our.get("region_count", len(own_regions))
    )
    for region, before in (plan.get("_region_owners") or {}).items():
        now = owners.get(region)
        if now and now != before:
            changes.append(f"Ownership of {region} changed from {before} to {now}.")
        elif not now and before == our.get("key") and full_region_list:
            changes.append(f"We no longer hold {region}.")
    if "regions" in our:
        wars = set(our.get("at_war_with") or [])
        war_target = objective.get("requires_war_with")
        peace_target = objective.get("requires_peace_with")
        if war_target and war_target not in wars:
            changes.append(f"We are not at war with {war_target}.")
        if peace_target and peace_target in wars:
            changes.append(f"We are at war with {peace_target}.")
    if isinstance(our.get("armies"), list):
        planned = {*(objective.get("required_cqis") or []), *(d.get("cqi") for d in directives)} - {None}
        leaders = {a.get("force_cqi"): a.get("cqi") for a in our["armies"]}
        forces = plan.get("_army_forces") or {}
        gone = []
        for cqi in sorted(planned - set(leaders.values())):
            force = forces.get(str(cqi))
            if force is not None and leaders.get(force) is not None:  # an army gets a new cqi with a new general
                changes.append(f"The army of cqi {cqi} is now led by cqi {leaders[force]}.")
            elif None not in leaders:  # the short briefing for letters has no force_cqi, so it cannot tell
                gone.append(cqi)
        if gone:
            changes.append(f"Armies that no longer exist: {', '.join(map(str, gone))}.")
    return changes


def _retire_turn_plan(memory: dict[str, Any], turn: int, reason: str) -> None:
    previous = {key: memory.pop(key) for key in ("current_goal", "plan_notes") if key in memory}
    if previous:
        memory["_retired_turn_plan"] = {"turn": turn, "reason": reason, **previous}


def update_strategic_plan_changes(memory: dict[str, Any], briefing: dict[str, Any]) -> list[str]:
    """Keep the plan and list next to it what has changed since. Returns the facts that are new since the last call."""
    plan = memory.get("strategic_plan")
    if not isinstance(plan, dict):
        return []
    known = plan.get("changed_since_plan") or []
    changes = _strategic_plan_changes(plan, briefing)
    memory["strategic_plan"] = {k: v for k, v in plan.items() if k != "changed_since_plan"}
    if changes:
        memory["strategic_plan"]["changed_since_plan"] = changes
    return [change for change in changes if change not in known]


def accept_strategic_plan(
    memory: dict[str, Any], plan: dict[str, Any], briefing: dict[str, Any], *, turn: int, trigger_reason: str,
) -> None:
    """Store a finished review, with anything that changed while it was being written."""
    record_strategic_plan(memory, plan, turn=turn, trigger_reason=trigger_reason)
    update_strategic_plan_changes(memory, briefing)
    if plan.get("_reviewed_turn_plan") == _turn_plan_version(memory):
        _retire_turn_plan(memory, turn, _clip_clean(plan.get("retire_turn_plan"), 220))


def apply_ready_strategic_plan(
    memory: dict[str, Any], proposal: tuple[int, str, dict[str, Any]] | None, briefing: dict[str, Any],
) -> None:
    if proposal is None:
        return
    ready_turn, trigger, plan = proposal
    turn = int(briefing.get("turn") or 0)
    if turn >= max(ready_turn, int(plan.get("source_turn") or 0), int(memory.get("last_turn") or 0)):
        accept_strategic_plan(memory, plan, briefing, turn=turn, trigger_reason=trigger)


def record_strategic_plan(
    memory: dict[str, Any],
    plan: dict[str, Any],
    *,
    turn: int,
    trigger_reason: str = "periodic",
    interval: int | None = None,
) -> dict[str, Any]:
    """Store a compact structured multi-turn strategic plan and merge any new lessons."""
    eff_interval = int(config.STRATEGIC_PLAN_INTERVAL if interval is None else interval)
    stored: dict[str, Any] = {
        "turn": int(turn),
        "trigger": str(trigger_reason or "periodic"),
        "next_review_turn": int(turn) + max(1, eff_interval or config.STRATEGIC_PLAN_INTERVAL),
        "focus": _clip_clean(plan.get("focus"), 500),
    }
    for key in ("objective", "_region_owners", "_army_forces", "source_turn"):
        if plan.get(key):
            stored[key] = plan[key]
    priorities = [_clip_clean(x, 320) for x in (plan.get("priorities") or []) if str(x).strip()][:5]
    if priorities or not any(plan.get(k) for k in ("army_directives", "diplomacy_moves", "region_focus")):
        stored["priorities"] = priorities

    raw_armies = plan.get("army_directives")
    if isinstance(raw_armies, list):
        clean_armies: list[dict[str, Any]] = []
        for item in raw_armies[:12]:
            if not isinstance(item, dict) or isinstance(item.get("cqi"), bool) or not isinstance(item.get("cqi"), int):
                continue
            ca: dict[str, Any] = {
                "cqi": int(item["cqi"]),
                "role": _clip_clean(item.get("role") or "reposition", 40),
            }
            t_reg = _clip_clean(item.get("target_region_key"), 80)
            if t_reg:
                ca["target_region_key"] = t_reg
            if isinstance(item.get("link_with_cqis"), list):
                links = [int(c) for c in item["link_with_cqis"] if isinstance(c, int) and not isinstance(c, bool) and c != ca["cqi"]][:5]
                if links:
                    ca["link_with_cqis"] = links
            p_txt = _clip_clean(item.get("plan"), 220)
            if p_txt:
                ca["plan"] = p_txt
            clean_armies.append(ca)
        if clean_armies:
            stored["army_directives"] = clean_armies

    raw_dip = plan.get("diplomacy_moves")
    if isinstance(raw_dip, list):
        clean_dip: list[dict[str, Any]] = []
        for item in raw_dip[:8]:
            if not isinstance(item, dict):
                continue
            tfk = _clip_clean(item.get("target_faction_key"), 80)
            intent = _clip_clean(item.get("intent"), 40)
            if not tfk or not intent:
                continue
            cd: dict[str, Any] = {"target_faction_key": tfk, "intent": intent}
            d_txt = _clip_clean(item.get("plan"), 200)
            if d_txt:
                cd["plan"] = d_txt
            clean_dip.append(cd)
        if clean_dip:
            stored["diplomacy_moves"] = clean_dip

    raw_regs = plan.get("region_focus")
    if isinstance(raw_regs, list):
        clean_regs: list[dict[str, Any]] = []
        for item in raw_regs[:8]:
            if not isinstance(item, dict):
                continue
            rk = _clip_clean(item.get("region_key"), 80)
            prio = _clip_clean(item.get("priority"), 40)
            if not rk or not prio:
                continue
            cr: dict[str, Any] = {"region_key": rk, "priority": prio}
            r_txt = _clip_clean(item.get("plan"), 180)
            if r_txt:
                cr["plan"] = r_txt
            clean_regs.append(cr)
        if clean_regs:
            stored["region_focus"] = clean_regs

    for key in ("diplomacy_stance", "economy_focus", "avoid"):
        val = _clip_clean(plan.get(key), 420)
        if val:
            stored[key] = val

    memory["strategic_plan"] = stored
    memory["_last_strategic_plan_turn"] = int(turn)
    if str(trigger_reason).startswith("shock:"):
        memory["_last_strategic_shock_turn"] = int(turn)

    lessons = list(memory.get("lessons") or [])
    for raw_lesson in plan.get("lessons") or []:
        text = str(raw_lesson).strip()
        if text and text not in lessons:
            lessons.append(text)
    if lessons:
        memory["lessons"] = lessons[-config.MAX_LESSONS:]
    return memory
