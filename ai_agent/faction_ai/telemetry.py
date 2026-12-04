"""Elapsed-time spans for a faction turn, using one monotonic clock."""

from contextlib import contextmanager
import time
from typing import Any, Iterator


CAMPAIGN_AUDIT_EVENTS = {
    "CharacterCompletedBattle", "CharacterConvalescedOrKilled", "CharacterBesiegesSettlement",
    "RegionFactionChangeEvent", "SettlementOccupied", "GarrisonOccupiedEvent",
    "FactionLeaderDeclaresWar", "FactionLeaderSignsPeaceTreaty",
}


def observed_turn_state(state: dict[str, Any], faction_key: str) -> dict[str, Any]:
    """Preserve observed force identity and position independently of the planner's briefing."""
    faction = next((f for f in state.get("factions", []) if f.get("key") == faction_key), None)
    own = faction or {}
    characters = {c.get("cqi"): c for c in own.get("characters", [])}
    forces = []
    for force in own.get("forces", []):
        commander = characters.get(force.get("general_cqi"), {})
        forces.append({
            **{k: force[k] for k in ("force_cqi", "general_cqi", "stance", "is_navy", "is_garrison") if k in force},
            **{k: commander[k] for k in (
                "forename", "x", "y", "region", "garrison_region", "movement_percent", "in_settlement", "is_besieging",
            ) if k in commander},
            "unit_count": len(force["units"]) if isinstance(force.get("units"), list) else None,
        })
    event_window = state.get("audit_event_window")
    if not isinstance(event_window, dict):
        event_window = {"source": "recent_events", "events": [
            event for event in state.get("recent_events", [])
            if event.get("event") in CAMPAIGN_AUDIT_EVENTS or event.get("battle")
        ]}
    return {
        "request_id": state.get("request_id"), "turn": state.get("turn"),
        "campaign": state.get("campaign_name"), "player": state.get("player_faction"),
        "difficulty_level": state.get("difficulty_level"), "is_player_turn": state.get("is_player_turn"),
        "faction_found": faction is not None, "treasury": own.get("treasury"),
        "forces": forces, "at_war_with": own.get("at_war_with"), "trading_with": own.get("trading_with"),
        "regions": [
            {k: r[k] for k in ("key", "name", "owner", "under_siege", "can_assault", "garrison_unit_count") if k in r}
            for r in state.get("regions", []) if r.get("owner") == faction_key
        ],
        "pending_battle": state.get("pending_battle"), "event_window": event_window,
    }


class TurnTiming:
    def __init__(self) -> None:
        self.started = time.monotonic()
        self.spans: list[dict[str, Any]] = []

    @contextmanager
    def measure(self, phase: str, *, step: int | None = None) -> Iterator[dict[str, Any]]:
        started = time.monotonic()
        span = {"phase": phase, "start_ms": round((started - self.started) * 1000, 2)}
        if step is not None:
            span["step"] = step
        self.spans.append(span)
        try:
            yield span
        except BaseException:
            span["status"] = "failed"
            raise
        finally:
            span["duration_ms"] = round((time.monotonic() - started) * 1000, 2)
