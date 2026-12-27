"""Rolling multi-turn LLM sessions with safe turn-to-turn diff briefings.

Keeps a faction's main planning session alive for a short window (`K` turns, default 3) so
providers with prefix prompt caching reuse Turn 1's briefing instead of re-writing 25k-38k
tokens cold every turn:
  - Claude / Codex / Agy : K turns, 4.5 min idle reset (safely within 5m prompt-cache TTL).
  - Ollama               : K turns ONLY for 1 LLM faction (25 min idle < 30m keep_alive);
                           disabled (K=1) for 2+ factions because peer turns evict VRAM KV-cache.
  - Player2              : disabled (K=1) because stateless HTTP bills every resent token in Joules.

Front agents (`session.helpers`) are NOT rolled across turns; only the main ruler session rolls.
Volatile tactical state (treasury, armies, wars, offers, events, memory) is always sent in full;
only 100%-identical semi-static data (unchanged regions, unchanged distant factions, unchanged
ASCII map) is omitted on continuation turns.
"""

from __future__ import annotations

import copy
import json
import time
from dataclasses import dataclass, field
from typing import Any

from . import config

CLOUD_CACHE_IDLE_S = 270.0  # 4.5 min: safely below Claude's 5m prompt-cache TTL
OLLAMA_CACHE_IDLE_S = 1500.0  # 25 min: safely below OLLAMA_KEEP_ALIVE="30m"


def rolling_window_for(agent: str, *, faction_count: int = 1) -> tuple[int, float]:
    """Return `(max_turns, idle_limit_s)` for `agent`. `max_turns <= 1` disables rolling."""
    limit = int(getattr(config, "ROLLING_SESSION_TURNS", 3) or 1)
    if limit <= 1:
        return 1, 0.0
    name = (agent or "").strip().lower()
    if name == "player2":
        return 1, 0.0
    if name == "ollama":
        return (min(limit, 3), OLLAMA_CACHE_IDLE_S) if faction_count <= 1 else (1, 0.0)
    if name in ("claude", "codex", "agy"):
        return limit, CLOUD_CACHE_IDLE_S
    return 1, 0.0


@dataclass
class RollingSessionState:
    """State carried across turns for one faction's warm main session."""

    session: Any
    agent: str
    model: str | None
    thinking: str | None
    system_prompt: str | None
    turn_num: int
    turns_used: int = 1
    last_used_at: float = field(default_factory=time.monotonic)
    prev_regions: dict[str, dict[str, Any]] = field(default_factory=dict)
    prev_distant: list[Any] | None = None
    prev_ascii_map: str = ""
    prev_note: str = ""


def capture_snapshot(briefing: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], list[Any] | None, str]:
    """Snapshot the semi-static parts of `briefing` for next-turn diffing."""
    own = briefing.get("our_faction") or {}
    regions = {
        str(r["key"]): copy.deepcopy(r)
        for r in (own.get("regions") or [])
        if isinstance(r, dict) and r.get("key")
    }
    notable = briefing.get("notable_factions")
    distant = copy.deepcopy(notable.get("distant")) if isinstance(notable, dict) and isinstance(notable.get("distant"), list) else None
    ascii_map = str(briefing.get("ascii_map") or "")
    return regions, distant, ascii_map


def can_reuse(
    state: RollingSessionState | None,
    *,
    agent: str,
    model: str | None,
    thinking: str | None,
    system_prompt: str | None,
    turn_num: int,
    faction_count: int = 1,
    now: float | None = None,
) -> bool:
    """Return True only when `state` is alive, fresh, consecutive, and within its provider's window."""
    if state is None:
        return False
    max_turns, idle_limit_s = rolling_window_for(agent, faction_count=faction_count)
    if max_turns <= 1 or state.turns_used >= max_turns:
        return False
    if state.turn_num != turn_num - 1:
        return False
    if (
        state.agent != agent
        or state.model != model
        or state.thinking != thinking
        or state.system_prompt != system_prompt
    ):
        return False
    sess = state.session
    if sess is None or not getattr(sess, "is_alive", False) or not getattr(sess, "uses_native_session", False):
        return False
    is_stale = getattr(sess, "is_stale", None)
    if callable(is_stale) and is_stale():
        return False
    ts = time.monotonic() if now is None else now
    if (ts - state.last_used_at) >= idle_limit_s:
        return False
    return True


# What the ruler can act on is repeated every turn. Recorded games up to 27 Dec 2026: it built in 20-41% of the cities
# whose `build_options` were listed, but in 4-5% of those that only said "same as last turn".
_REGION_CHOICE_FIELDS = ("build_options", "repair_options", "adjacent")
_REGION_STATIC_FIELDS = ("slots",)


def apply_rolling_diff(
    briefing: dict[str, Any],
    state: RollingSessionState,
) -> tuple[dict[str, Any], dict[str, int]]:
    """Return a copied diff briefing omitting only 100%-identical semi-static sections.

    All volatile state (treasury, armies, tactical enemies, diplomacy, events, combat, live region
    stats like public_order/threatened/garrison/repair_options) stays full. Inside each region,
    `slots` is omitted when identical to the previous turn in the same rolling session. An identical
    region is only named in `unchanged_regions`, plus its choices (`build_options`, `repair_options`, `adjacent`).
    """
    out = copy.deepcopy(briefing)
    own = out.get("our_faction")
    regions_total = 0
    regions_omitted = 0
    region_fields_omitted = 0
    if isinstance(own, dict) and isinstance(own.get("regions"), list):
        regions_total = len(own["regions"])
        changed_regions: list[dict[str, Any]] = []
        unchanged_keys: list[str] = []
        for reg in own["regions"]:
            rk = str(reg.get("key") or "") if isinstance(reg, dict) else ""
            prev_reg = state.prev_regions.get(rk) if rk else None
            if prev_reg is not None and reg == prev_reg:
                unchanged_keys.append(rk)
                choices = {name: reg[name] for name in _REGION_CHOICE_FIELDS if reg.get(name)}
                if choices:
                    changed_regions.append({"key": rk, **choices})
                continue
            if prev_reg is not None and isinstance(reg, dict):
                same_fields: list[str] = []
                for field_name in _REGION_STATIC_FIELDS:
                    if field_name in reg and reg.get(field_name) == prev_reg.get(field_name):
                        reg.pop(field_name, None)
                        same_fields.append(field_name)
                        region_fields_omitted += 1
                if same_fields:
                    reg["same_as_last_turn"] = same_fields
            changed_regions.append(reg)
        if unchanged_keys:
            own["regions"] = changed_regions
            own["unchanged_regions"] = unchanged_keys
            regions_omitted = len(unchanged_keys)

    distant_omitted = 0
    notable = out.get("notable_factions")
    if (
        isinstance(notable, dict)
        and isinstance(notable.get("distant"), list)
        and state.prev_distant is not None
        and notable["distant"] == state.prev_distant
    ):
        distant_omitted = len(notable["distant"])
        notable.pop("distant", None)
        notable["distant_unchanged"] = True

    map_omitted = 0
    cur_map = str(out.get("ascii_map") or "")
    if cur_map and cur_map == state.prev_ascii_map:
        map_omitted = 1
        out.pop("ascii_map", None)
        out["ascii_map_unchanged"] = True

    before_chars = len(json.dumps(briefing, ensure_ascii=True, separators=(",", ":")))
    after_chars = len(json.dumps(out, ensure_ascii=True, separators=(",", ":")))
    stats = {
        "regions_total": regions_total,
        "regions_omitted": regions_omitted,
        "region_fields_omitted": region_fields_omitted,
        "distant_omitted": distant_omitted,
        "map_omitted": map_omitted,
        "chars_saved": max(0, before_chars - after_chars),
    }
    return out, stats


def rolling_continuation_header(turn_num: int, *, prev_note: str = "") -> str:
    """Short prefix for continuation turns so the model knows unchanged sections stay as last turn."""
    parts: list[str] = []
    if prev_note and prev_note.strip():
        parts.append(prev_note.strip())
    parts.append(
        f"=== TURN {turn_num} CONTINUATION (same session; any `unchanged_regions`, `same_as_last_turn` region fields, "
        "`distant_unchanged`, or `ascii_map_unchanged` keep the exact values of the last briefing in this session that listed them) ==="
    )
    return "\n\n".join(parts) + "\n\n"
