"""User-editable defaults for the LLM faction AI (`run_turn` and `watch_turns`).

Edit the settings below to choose which AI CLI, model, thinking effort,
personality prompt, and memory window. CLI model options set the
defaults for factions without their own AI settings.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# Which AI app runs the factions: "agy", "codex", "claude" (Claude Code), "ollama" (local models)
# or "player2" (free Player2 desktop app)
AGENT: str = "agy"

# Model name passed to the CLI (e.g. "gemini-4-hydrogen-low", "gpt-5.4-mini", or None for CLI default)
MODEL: str | None = "gemini-4-hydrogen-low"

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
STRATEGIC_TIMEOUT_S: float = 300.0
# True (recommended): inside watch_turns, compute the high-thinking strategic review
# asynchronously between turns so AI factions think while the human player takes their turn.
STRATEGIC_PLAN_ASYNC: bool = True

# Controlled AI faction and human player faction keys
FACTION_KEY: str = "mk_fact_scotland"
PLAYER_FACTION_KEY: str = "mk_fact_england"
# Optional protection for campaign test observers.
PEACEFUL_OBSERVER_FACTION: str | None = None

# Personality prompt filename inside the prompts folder (or an absolute path)
PROMPT_NAME: str = "archetype_legend_of_total_war.txt"
UNIVERSAL_PROMPT_NAME: str = "archetype_legend_of_total_war.txt"
# Append the official in-game faction selection description (from active .pack startpos.esf + .loc)
INCLUDE_FACTION_LORE: bool = True

# Additional factions are opt-in. Use --also-watch mk_fact_wales with the watcher.
FACTION_PROMPTS: dict[str, str] = {
    "mk_fact_austria": "austria_alpine_survivor.txt",
    "rom_fact_erebor": "lotr_erebor.txt",
}


# Every supported provider: three official CLIs, a local Ollama server and the Player2 app.
AGENTS: tuple[str, ...] = ("agy", "codex", "claude", "ollama", "player2")

# Player2 (free desktop app, each player signs in with their own account). See
# ai_agent/player2_agent/client.py. The Game Client ID identifies this project (not a secret).
PLAYER2_GAME_CLIENT_ID: str = "01a27ad6-0f1a-75ac-a99e-839e0a9c3a4e"
# Feature name sent as `player2-resource` (only effective once Player2 registers it for this game).
PLAYER2_RESOURCE: str | None = "campaign-planning"
# Ping /health this often while the AI plays; stop after this long without a Player2 call.
PLAYER2_HEARTBEAT_S: float = 60.0
PLAYER2_HEARTBEAT_IDLE_S: float = 1800.0
# Estimated tokens of conversation resent per call; older steps are dropped beyond it (credits).
PLAYER2_HISTORY_TOKENS: int = 48000
# Waits before retrying a busy Player2 AI service (HTTP 429/500/502/503), within the call's timeout.
PLAYER2_RETRY_DELAYS_S: tuple[float, ...] = (10.0, 30.0, 60.0)
# Retry only failures that came back within this many seconds (slow failures were likely billed).
PLAYER2_RETRY_MAX_FAILED_S: float = 30.0
# A retry is only sent when at least this much of the call's timeout is left after the wait.
PLAYER2_RETRY_MIN_ATTEMPT_S: float = 120.0

# Ollama (local models, free, no login). See ai_agent/ollama_agent/client.py.
# None = the OLLAMA_HOST environment variable, else http://127.0.0.1:11434.
OLLAMA_HOST: str | None = None
# Ollama loads models with only 4096 tokens of context by default and silently cuts longer prompts.
# Turn prompts measured up to 17.6k tokens (MK1212 Ayyubids, 4 Dec 2026). Every call uses this one
# context size per model (capped by the model's own limit): changing it would reload the model.
# More context = more VRAM; 32768 ran fine for qwen3.5:9b on a 12 GB RTX 5070 (6.6 GB loaded).
# The launcher's "Ollama context" setting overrides this per profile.
OLLAMA_NUM_CTX: int = 32768
# How long Ollama keeps the model loaded after a call, so the next faction turn starts instantly.
OLLAMA_KEEP_ALIVE: str = "30m"
# Local models are slower than cloud CLIs and the first call also loads the model: minimum timeout.
OLLAMA_MIN_TIMEOUT_S: float = 300.0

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
# Hostile settlement staging uses a 2-tier adaptive ring so it works across mods with different ZoC sizes:
# - Inner ring (default): 5.10-5.80 tiles (verified on Dawnless Days Minas Morgul, 7 Dec 2026: 5.10 reached and
#   joined the assault for a 4.16x decisive victory, whereas 7.21/7.28 failed to join).
# - Outer ring (auto-promoted on blocked/refused inner moves): 7.28-7.62 tiles (verified on MK 1212 Philippopolis,
#   1 Dec 2026: 7.07 refused, 7.28 reached and joined the assault).
HOSTILE_SETTLEMENT_STAGING_RING: tuple[float, float] = (5.10, 5.80)
HOSTILE_SETTLEMENT_STAGING_RING_OUTER: tuple[float, float] = (7.28, 7.62)
SETTLEMENT_SUPPORT_RADIUS: float = 6.0
SETTLEMENT_SUPPORT_RADIUS_OUTER: float = 7.62
_OUTER_STAGING_CAMPAIGNS: set[str] = set()


def _staging_campaign_key(campaign_name: str | None) -> str:
    return str(campaign_name or "default").strip().lower() or "default"


def active_hostile_staging_ring(campaign_name: str | None = None) -> tuple[float, float]:
    """Return the active (low, high) staging ring for this campaign (inner by default, outer if promoted)."""
    if _staging_campaign_key(campaign_name) in _OUTER_STAGING_CAMPAIGNS:
        return HOSTILE_SETTLEMENT_STAGING_RING_OUTER
    return HOSTILE_SETTLEMENT_STAGING_RING


def active_settlement_support_radius(campaign_name: str | None = None) -> float:
    """Return the active settlement support radius matching the campaign's staging ring."""
    if _staging_campaign_key(campaign_name) in _OUTER_STAGING_CAMPAIGNS:
        return SETTLEMENT_SUPPORT_RADIUS_OUTER
    return SETTLEMENT_SUPPORT_RADIUS


def promote_hostile_staging_ring(campaign_name: str | None = None) -> tuple[float, float]:
    """Promote a campaign from the inner ring to the outer ring after the engine refuses an inner-ring move."""
    _OUTER_STAGING_CAMPAIGNS.add(_staging_campaign_key(campaign_name))
    return HOSTILE_SETTLEMENT_STAGING_RING_OUTER


def reset_hostile_staging_ring(campaign_name: str | None = None) -> None:
    """Reset adaptive staging-ring promotion (for tests or fresh campaigns)."""
    if campaign_name is None:
        _OUTER_STAGING_CAMPAIGNS.clear()
    else:
        _OUTER_STAGING_CAMPAIGNS.discard(_staging_campaign_key(campaign_name))
# Re-run the native trade-eligibility probe at most this often while trade inputs are unchanged.
TRADE_PROBE_INTERVAL_TURNS: int = 5
# Speculative Step-1 pre-planning & warm replan while earlier factions take their turns.
# Off by default: the speculative draft rarely matches the final turn state, so it mostly adds tokens.
SPECULATIVE_PREPLAN_ENABLED: bool = False
# Plan the turn early, then let the same session review the draft against the real turn start (plan_ahead.py):
#   "off"         -> plan only when the faction is held.
#   "next"        -> while one LLM faction plays, the ones that play after it draft their turn.
#   "click"       -> every LLM faction drafts from the End Turn click. Faster, but the drafts are older and scored
#                    about one point of ten lower in blind tests (docs/agents/reports/faster-end-turns.md).
#   "economy"     -> two-part turn (two_part_turn.py): from the End Turn click every LLM faction decides buildings and
#                    diplomacy; at its own turn those orders are sent and it plans only its armies.
#   "early"       -> every LLM faction drafts its whole turn shortly before it: the first one during the player's turn,
#                    the others while the LLM faction before them plays, or from the End Turn click if that
#                    leaves too little time (draft_timing.py). At its own turn buildings and diplomacy are
#                    sent as drafted (impossible ones are skipped) and only army orders can still be changed (default).
PLAN_AHEAD_MODES = ("off", "next", "click", "economy", "early")
PLAN_AHEAD: str = "early"
# "early" mode: start the army check when the faction's turn starts, while Attila still runs its own start of that turn.
# Python compares the map again before anything is sent. False = start the check after that phase, as before.
EARLY_ARMY_CHECK: bool = True
# With EARLY_ARMY_CHECK: small agents correct the drafted army orders, one per front where something changed, all at the
# same time (front_checks.py). They see their front, not the whole briefing. False = the drafting session checks everything.
FRONT_AGENTS: bool = True
# Longest wait for one front agent. They answered in 2-18 s in the recorded runs; twice one hung until the full timeout.
# Then the question goes to a new process or to the drafting session.
FRONT_AGENT_TIMEOUT_S: float = 60.0
# After the first orders of such a turn: only the agents of fronts where something happened (battle, refused order, stuck
# or new army, new enemy) decide what to do next. False = the drafting session decides for the whole faction.
FRONT_FOLLOWUPS: bool = True
# "early" mode: the army check lists only changes near the faction's armies and cities, changes to armies and cities its
# plans name, and big armies coming closer (change_filter.py). Off: 4 replayed checks were not faster with the short list.
PLAN_AHEAD_SHORT_CHANGES: bool = False
# Two-part turn: share of the treasury that buildings and diplomacy may use. The rest stays for armies.
ECONOMY_GOLD_SHARE: float = 0.75
# Testing only: write and review drafts, log them (audit event "shadow_review"), but play a freshly planned turn.
PLAN_AHEAD_SHADOW: bool = False
# Instant (<1ms) policy fast-path for free routine trade/NAP/access offers without waking the LLM.
FAST_POLICY_DIPLOMACY_ENABLED: bool = True
# When a free peace offer is refused, Python sends one paid peace offer of this size without another model
# call (0 = off). It is skipped if the treasury would fall below the reserve, if the model already offered
# gold to that faction this turn, or if a paid offer of at least this size was refused in the last few turns.
AUTO_PEACE_FALLBACK_GOLD: int = 1000
AUTO_PEACE_FALLBACK_RESERVE: int = 500
AUTO_PEACE_FALLBACK_MAX_PER_TURN: int = 2
AUTO_PEACE_FALLBACK_COOLDOWN_TURNS: int = 3
# Skip the extra same-turn model call when its ONLY reason is a refused deal (results reach memory anyway).
SKIP_DEAL_ONLY_FOLLOWUP: bool = True
# Neutral-army warning: native-AI factions are flagged only below this attitude toward us. LLM-controlled and
# human factions are flagged at any attitude (attitude is the native AI's disposition and does not bind them).
NEUTRAL_THREAT_MAX_ATTITUDE: int = 5
# Runtime only: filled by watch_turns with the factions it controls (not a user setting).
LLM_CONTROLLED_FACTIONS: set[str] = set()
# Named multi-turn land movement goals (enter_settlement, rally_with, stage_near_settlement).
DIRECTED_MOVEMENT_ENABLED: bool = True
# Straight-line radius within which an army counts as one turn away: a full turn on open ground (action points 3168,
# about 86 per tile). In the 100-turn WRE/ERE run 82% of 354 attacks on us came from within it, 68% from within 30.
THREAT_1TURN_RADIUS: float = 37.0

# Timeout in seconds for each AI call, including a follow-up call. 300 s since 15 Dec 2026: Player2's
# default model needed 113 s for one real turn prompt (9k tokens in), and 60-180 s limits timed out.
TIMEOUT_S: float = 300.0

# Map distance radius for nearby enemy/neutral regions & armies included in the briefing
NEARBY_RADIUS: float = 65.0
# Extended scouting radius for factions we are actively at war with (shows reserves behind border towns)
WAR_NEARBY_RADIUS: float = 90.0

# Compact prompt representations (set False to revert to full uncompacted JSON).
COMPACT_NOTABLE_FACTIONS: bool = True
COMPACT_OUR_FACTION: bool = True
# Shorter text for the same facts (prompt_format.py) and shorter model answers ("count" for equal recruits).
# False gives the longer prompt from before 26 December 2026. Restart the app after a change.
COMPACT_PROMPT_TEXT: bool = True

# After orders, ask the game whether the armies are finished (settle.py) instead of always pausing 0.85-3.5 s.
# In any doubt the full pause stays. False: always the full pause. Restart the app after a change.
SETTLE_CHECKS: bool = True

# Rolling multi-turn main sessions (rolling_session.py): keep a faction's main planning session warm for up to
# K consecutive turns (with a safe diff briefing) to reuse provider prompt caches and save ~40-55% input tokens.
# Automatically disabled (1) for Player2 (billed per resent token) and for multi-faction Ollama (KV-cache eviction).
# Set to 1 to disable rolling sessions everywhere.
ROLLING_SESSION_TURNS: int = 3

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
#   IMPERIAL_MODE = "auto"            -> scale with empire size, never council:
#       < IMPERIAL_REGION_THRESHOLD   -> "full"    (1 agent sees every region)
#       >= IMPERIAL_REGION_THRESHOLD  -> "hybrid"  (1 agent manages crisis/border cities; native AI handles calm interior)
#   "council" (Emperor + parallel Regional Governors) runs only when picked explicitly: it costs
#   several model calls per turn and burns far more tokens.
IMPERIAL_SCALING_ENABLED: bool = True
IMPERIAL_MODE: str = "auto"  # "auto" | "hybrid" | "council" | "full"
IMPERIAL_HYBRID_ENABLED: bool = True
IMPERIAL_COUNCIL_ENABLED: bool = False  # Hybrid is default for mega-empires; set True or pick "council" to enable.
IMPERIAL_REGION_THRESHOLD: int = 12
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

# Who builds in LLM-controlled cities (independent of IMPERIAL_MODE):
#   "llm"    -> the LLM chooses construction, repairs and demolition (default).
#   "native" -> the LLM never sees build/repair options and its building orders are refused; Attila's own AI
#               keeps building at the start of the faction's turn, as it already does before the LLM hold.
CONSTRUCTION_MODES = ("llm", "native")
CONSTRUCTION_MODE: str = "llm"


def ai_for_faction(faction_key: str, defaults: AISettings) -> AISettings:
    settings = FACTION_AI.get(faction_key, defaults)
    if settings.agent not in AGENTS:
        raise ValueError(f"Invalid AI agent {settings.agent!r} for {faction_key}. Choose one of {', '.join(AGENTS)}.")
    return settings


def provider_timeout(agent: str | None, timeout: float) -> float:
    """Timeout a provider really uses: Ollama raises it to OLLAMA_MIN_TIMEOUT_S (callers waiting on
    a future must use the same value, or they give up while the local model is still answering)."""
    return max(float(timeout), float(OLLAMA_MIN_TIMEOUT_S)) if agent == "ollama" else float(timeout)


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
