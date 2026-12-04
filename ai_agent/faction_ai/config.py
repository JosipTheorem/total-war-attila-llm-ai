"""User-editable defaults for the LLM faction AI (`run_turn` and `watch_turns`).

Edit the settings below to choose which AI CLI, model, thinking effort,
personality prompt, and memory window. CLI model options set the
defaults for factions without their own AI settings.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# Which official local AI app/CLI to use: "agy", "codex" or "claude" (Claude Code)
AGENT: str = "agy"

# Model name passed to the CLI (e.g. "gemini-3.8-flash-low", "gpt-5.4-mini", or None for CLI default)
MODEL: str | None = "gemini-3.8-flash-low"

# Thinking / reasoning effort ("low", "medium", "high", or None for CLI default)
THINKING: str | None = "low"
# Optional thinking/model upgrade when at war (None keeps fast THINKING/MODEL defaults).
WAR_THINKING: str | None = None
WAR_MODEL: str | None = None
# Periodic higher-thinking grand strategy review cadence (Feature #34).
STRATEGIC_PLAN_INTERVAL: int = 3
STRATEGIC_PLAN_SHOCK_COOLDOWN: int = 2
STRATEGIC_THINKING: str | None = "high"
# None auto-aligns agy -low/-medium/-high suffix from active MODEL to STRATEGIC_THINKING.
# You can also pin an explicit model here (e.g. "gemini-4-argon-high" or "gemini-3.8-flash-high").
STRATEGIC_MODEL: str | None = None
STRATEGIC_TIMEOUT_S: float = 90.0
# True (recommended): inside watch_turns, compute the high-thinking strategic review
# asynchronously between turns so AI factions think while the human player takes their turn.
STRATEGIC_PLAN_ASYNC: bool = True

# Controlled AI faction and human player faction keys
FACTION_KEY: str = "mk_fact_scotland"
PLAYER_FACTION_KEY: str = "mk_fact_england"
# Optional protection for campaign test observers.
PEACEFUL_OBSERVER_FACTION: str | None = None

# Personality prompt filename inside `ai_agent/faction_ai/prompts/` (or an absolute path)
PROMPT_NAME: str = "scotland.txt"
UNIVERSAL_PROMPT_NAME: str = "universal_strategist.txt"
# Append the official in-game faction selection description (from active .pack startpos.esf + .loc)
INCLUDE_FACTION_LORE: bool = True

# Additional factions are opt-in. Use --also-watch mk_fact_wales with the watcher.
FACTION_PROMPTS: dict[str, str] = {
    "mk_fact_wales": "wales.txt",
    "mk_fact_venice": "venice_competitive.txt",
    "mk_fact_milan": "milan_diplomat_siege.txt",
    "mk_fact_austria": "austria_alpine_survivor.txt",
    "mk_fact_latinempire": "latinempire_crusader_pragmatist.txt",
    "mk_fact_nicaea": "nicaea_imperial_restorer.txt",
    "mk_fact_bulgaria": "bulgaria_balkan_warlord.txt",
    "mk_fact_castile": "iberia_castile.txt",
    "mk_fact_aragon": "iberia_aragon.txt",
    "mk_fact_almohads": "iberia_almohads.txt",
    "att_fact_western_roman_empire": "wre_imperial_survivor.txt",
    "att_fact_eastern_roman_empire": "ere_eastern_hegemon.txt",
    "att_fact_sassanid_empire": "sassanids_eastern_hegemon.txt",
    "att_fact_visigothi": "visigoths_horde_conqueror.txt",
    "rom_fact_woodland_realm": "lotr_woodland_realm.txt",
    "rom_fact_erebor": "lotr_erebor.txt",
    "rom_fact_lothlorien": "lotr_lothlorien.txt",
}


# Every supported official CLI provider.
AGENTS: tuple[str, ...] = ("agy", "codex", "claude")

# agy (Antigravity) token savers, off by default.
# AGY_GAME_AGENT: run agy as a custom "tw_game" agent (written into the run's empty temp
# folder) with no tools and a short game-AI system prompt instead of agy's coding agent.
# Only used when `agy --help` lists --agent. On by default since 30 Nov 2026: on agy 1.5.20
# with its Claude models a tiny prompt went from ~15.8k to ~3.3k tokens of context, turns ended
# cleanly and sessions kept context. agy's Gemini models were not tested (no quota then).
AGY_GAME_AGENT: bool = True
# AGY_JSON_SCHEMA: pass `--json-schema {"type":"object"}` and prefer agy's `structured_output`.
# Measured on agy 1.5.20 (30 Nov 2026): this made agy take extra turns and return an empty
# structured_output, costing more tokens. Keep it off unless a newer agy fixes that.
AGY_JSON_SCHEMA: bool = False


@dataclass(frozen=True)
class AISettings:
    agent: str
    model: str | None = None
    thinking: str | None = None


# Optional per-faction assignments. Add any faction key watched by this campaign.
# Omit a faction to use the session defaults. In an assignment, None uses the
# selected CLI's default model or reasoning effort.
FACTION_AI: dict[str, AISettings] = {
    # "mk_fact_scotland": AISettings("agy", "gemini-3.8-flash-low", "low"),
    # "mk_fact_wales": AISettings("codex", "gpt-6-luna", "medium"),
    # "mk_fact_milan": AISettings("claude", "sonnet", "medium"),
}

# How many turns of 1-line history summaries to keep in memory/<faction>.json
MAX_HISTORY: int = 10
MAX_MILESTONES: int = 15
MAX_LESSONS: int = 8
MAX_TURN_STEPS: int = 3
TURN_PLANNING_MODES = ("current", "building_shortlist", "split_turn")
MAX_RECRUITS_PER_ARMY_PER_TURN: int = 3
MAX_COMBAT_HISTORY: int = 8
MAX_DIPLOMACY_NOTES: int = 8
MAX_COURT_ROUNDS: int = 8
CHAT_HISTORY_TURNS: int = 2

# Straight-line planning hint only. The game decides battle reinforcement eligibility (~5-6 tiles in Attila).
REINFORCEMENT_CANDIDATE_RADIUS: float = 6.0
# Hostile settlements (live probes, MK 1212 Philippopolis, 1 Dec 2026): the game refuses move_to within
# ~7.1 tiles of the city (7.07 refused, 7.28 reached). A supporter 7.3 tiles from the city joined the
# assault; one 10 tiles away did not. Staging therefore uses a 7.3-7.6 tile ring and settlement attacks
# accept support out to 7.6 tiles. Measured on one walled city; other settlement types may differ.
HOSTILE_SETTLEMENT_STAGING_RING: tuple[float, float] = (7.28, 7.62)
SETTLEMENT_SUPPORT_RADIUS: float = 7.62
# Re-run the native trade-eligibility probe at most this often while trade inputs are unchanged.
TRADE_PROBE_INTERVAL_TURNS: int = 5
# Speculative Step-1 pre-planning & warm replan while earlier factions take their turns.
SPECULATIVE_PREPLAN_ENABLED: bool = True
# Instant (<1ms) policy fast-path for free routine trade/NAP/access offers without waking the LLM.
FAST_POLICY_DIPLOMACY_ENABLED: bool = True
# Named multi-turn land movement goals (enter_settlement, rally_with, stage_near_settlement).
DIRECTED_MOVEMENT_ENABLED: bool = True
# Straight-line screening radius for potential relief. Terrain and movement determine actual reach.
THREAT_1TURN_RADIUS: float = 30.0

# Timeout in seconds for each AI CLI call, including a follow-up call.
TIMEOUT_S: float = 60.0

# Map distance radius for nearby enemy/neutral regions & armies included in the briefing
NEARBY_RADIUS: float = 65.0
# Extended scouting radius for factions we are actively at war with (shows reserves behind border towns)
WAR_NEARBY_RADIUS: float = 90.0

# Compact prompt representations (set False to revert to full uncompacted JSON).
COMPACT_NOTABLE_FACTIONS: bool = True
COMPACT_OUR_FACTION: bool = True

# Campaign & tactical map rendering mode ("standard" = clean sea/land Map 1 + larger target-aware 1:1 Map 2).
TERRAIN_MAP_MODE: str = "standard"

# Wider distance radius for strategic/diplomatic-only neighbors (no regions/armies included)
DIPLOMACY_RADIUS: float = 180.0
MAX_DIPLOMACY_FACTIONS: int = 8

# False (recommended): omit per-order "reason" fields to save tokens.
# True: ask the AI to include a short "reason" on every order for debugging.
DEBUG_ORDER_REASONS: bool = False

# False (recommended): when the launcher starts, delete per-command bridge results
# (state_writer/results/*.json) older than 10 minutes so they don't pile up.
# True: keep every result file for debugging / research.
DEBUG_KEEP_BRIDGE_RESULTS: bool = False

# Mega-empire scaling (easy toggles + automatic scaling as empires expand):
#   IMPERIAL_SCALING_ENABLED = False  -> turn off both Hybrid and Council (always single-agent "full")
#   IMPERIAL_MODE = "auto"            -> scale smoothly with empire size:
#       < IMPERIAL_REGION_THRESHOLD   -> "full"    (1 agent sees every region)
#       >= IMPERIAL_REGION_THRESHOLD  -> "hybrid"  (1 agent manages crisis/border cities; native AI handles calm interior)
#       >= IMPERIAL_COUNCIL_THRESHOLD -> "council" (Emperor + dynamically scaled parallel Regional Governors)
#   You can also pin IMPERIAL_MODE to "hybrid", "council", or "full", or toggle either subsystem below.
IMPERIAL_SCALING_ENABLED: bool = True
IMPERIAL_MODE: str = "auto"  # "auto" | "hybrid" | "council" | "full"
IMPERIAL_HYBRID_ENABLED: bool = True
IMPERIAL_COUNCIL_ENABLED: bool = False  # Hybrid is default for mega-empires; set True or pick "council" to enable.
IMPERIAL_REGION_THRESHOLD: int = 12
IMPERIAL_COUNCIL_THRESHOLD: int = 42
# Dynamic scaling knobs: Governors scale as ceil(regions / IMPERIAL_REGIONS_PER_GOVERNOR) + war/army pressure.
IMPERIAL_REGIONS_PER_GOVERNOR: int = 14
IMPERIAL_MIN_THEATERS: int = 2
IMPERIAL_MAX_THEATERS: int = 6
# Dynamic Hybrid cap on detailed regions before quiet neutral-border towns roll into interior_summary.
IMPERIAL_HYBRID_MAX_DETAILED_REGIONS: int = 26
# Optional per-faction overrides, e.g. {"att_fact_eastern_roman_empire": "hybrid", "att_fact_western_roman_empire": "council"}
IMPERIAL_MODE_BY_FACTION: dict[str, str] = {}
# Optional Emperor AI override for Council mode (supports faction_key or "*" for all Council factions).
IMPERIAL_COUNCIL_EMPEROR_AI: dict[str, "AISettings"] = {}


def ai_for_faction(faction_key: str, defaults: AISettings) -> AISettings:
    settings = FACTION_AI.get(faction_key, defaults)
    if settings.agent not in AGENTS:
        raise ValueError(f"Invalid AI agent {settings.agent!r} for {faction_key}. Choose 'agy', 'codex' or 'claude'.")
    return settings


def cli_ai_defaults(agent: str | None, model: str | None, thinking: str | None) -> AISettings:
    if agent is None or agent == AGENT:
        return AISettings(AGENT, MODEL if model is None else model, THINKING if thinking is None else thinking)
    return AISettings(agent, model, thinking)


def default_prompt_path(faction_key: str | None = None) -> Path:
    """Resolve the configured personality for a controlled faction, falling back universally."""
    if faction_key is None or faction_key == FACTION_KEY:
        name = PROMPT_NAME
    else:
        name = FACTION_PROMPTS.get(faction_key, UNIVERSAL_PROMPT_NAME)
    p = Path(name)
    if p.is_absolute():
        return p
    import app_paths

    return app_paths.prompt_dir() / p
