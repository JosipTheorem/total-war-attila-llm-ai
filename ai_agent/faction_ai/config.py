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

# Model name passed to the CLI (e.g. "gemini-helium-low", "gpt-5.4-mini", or None for CLI default)
MODEL: str | None = "gemini-helium-low"

# Thinking / reasoning effort ("low", "medium", "high", or None for CLI default)
THINKING: str | None = "low"
# Optional thinking/model upgrade when at war (None keeps fast THINKING/MODEL defaults).
WAR_THINKING: str | None = None
WAR_MODEL: str | None = None
# Periodic grand strategy review cadence (Feature #34).
STRATEGIC_PLAN_INTERVAL: int = 3
STRATEGIC_PLAN_SHOCK_COOLDOWN: int = 2
STRATEGIC_THINKING: str | None = "low"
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
FACTION_PROMPTS: dict[str, str] = {}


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
MAX_RECRUITS_PER_ARMY_PER_TURN: int = 3
MAX_COMBAT_HISTORY: int = 8
MAX_DIPLOMACY_NOTES: int = 8
MAX_COURT_ROUNDS: int = 8
CHAT_HISTORY_TURNS: int = 2
# Letters between AI courts shown again in the prompt, in turns. 0 = only those since the court's last turn.
COURT_HISTORY_TURNS: int = 8

# Straight-line planning hint for field battles; the game decides who joins. MK 1212, 28 Dec 2026: an enemy army
# 7.3 tiles from the target joined, our own army at 8.6 did not.
REINFORCEMENT_CANDIDATE_RADIUS: float = 7.5
# Live probes (1 Dec 2026): ~37 open-ground tiles per turn at action_points_per_turn 3168.
TILE_AP_COST: float = 86.0
# At a city whose closest tile is not known yet: at Minas Morgul (Dawnless Days) armies 7.2 tiles away did not join.
DEFAULT_CITY_SUPPORT_RADIUS: float = 6.0
# How close a field army may stand to a hostile city differs per city, and an army on the closest tile the game
# accepts joins the assault (live 28 Dec 2026: 4.1 tiles at Isengard, 10.8 at Sinope). Learned from observed marches.
MAX_CITY_STAGING_TILES: float = 11.0
_CLOSEST_STAGING: dict[tuple[str, str], float] = {}


def closest_staging(campaign_name: str | None, region_key: str | None) -> float | None:
    """Distance at which an army stands as close to this city as the game allows, or None if not seen yet."""
    return _CLOSEST_STAGING.get((str(campaign_name or ""), str(region_key or "")))


def learn_closest_staging(campaign_name: str | None, region_key: str, distance: float) -> None:
    """Remember a refused further approach. Sides of a city differ, so the widest accepted one counts."""
    key = (str(campaign_name or ""), region_key)
    _CLOSEST_STAGING[key] = max(distance, _CLOSEST_STAGING.get(key, 0.0))


def settlement_support_radius(campaign_name: str | None, region_key: str | None) -> float:
    """How near a city an army must stand to count as support for an assault on it."""
    learned = closest_staging(campaign_name, region_key)
    return DEFAULT_CITY_SUPPORT_RADIUS if learned is None else learned + 0.1


def reset_closest_staging() -> None:
    _CLOSEST_STAGING.clear()


# Re-run the native trade-eligibility probe at most this often while trade inputs are unchanged.
TRADE_PROBE_INTERVAL_TURNS: int = 5
# Plan the turn early, then let the same session review the draft against the real turn start (plan_ahead.py):
#   "off"         -> plan only when the faction is held.
#   "early"       -> every LLM faction drafts its whole turn shortly before it: the first one during the player's turn,
#                    the others while the LLM faction before them plays, or from the End Turn click if that
#                    leaves too little time (draft_timing.py). At its own turn buildings and diplomacy are
#                    sent as drafted (impossible ones are skipped) and only army orders can still be changed (default).
PLAN_AHEAD_MODES = ("off", "early")
PLAN_AHEAD: str = "early"
# Model choice for parallel front-check agents in "early" mode:
#   "same"   -> use the faction's own model and thinking level (default).
#   "faster" -> step heavy frontier models down to a smaller/faster model of the same provider (low thinking).
FRONT_AGENT_MODES = ("same", "faster")
FRONT_AGENT_MODE: str = "same"


def resolve_front_agent_ai(
    agent: str,
    model: str | None,
    thinking: str | None,
    *,
    mode: str | None = None,
) -> tuple[str | None, str | None]:
    """Return (model, thinking) for parallel front-check agents."""
    chosen = (mode or FRONT_AGENT_MODE or "same").strip().lower()
    if chosen != "faster":
        return model, thinking
    ag = (agent or "").strip().lower()
    m = (model or "").strip()
    ml = m.lower()
    if ag == "claude":
        if "opus" in ml:
            return "sonnet", "low"
        if "sonnet" in ml:
            return "haiku", "low"
        return m or "haiku", "low"
    if ag == "codex":
        if any(k in ml for k in ("astra", "sol")) or not m:
            return "gpt-6.1-terra", "low"
        return m, "low"
    if ag == "agy":
        if "neon" in ml:
            return "gemini-4-carbon-low", "low"
        if "carbon" in ml or not m:
            return "gemini-helium-low", "low"
        return m, "low"
    return model, thinking
# Longest wait for one front agent. They answered in 2-18 s in the recorded runs; twice one hung until the full timeout.
# Then the question goes to a new process or to the drafting session. The limit is the time this turn's draft took, at
# least FRONT_AGENT_MIN_TIMEOUT_S, so that slow models and high thinking levels get more.
FRONT_AGENT_TIMEOUT_S: float = 60.0
FRONT_AGENT_MIN_TIMEOUT_S: float = 25.0
# "early" mode: a draft that takes three times as long as the faction's usual one, and at least this long, hangs. It is
# asked again in a new session with the normal timeout. (150 Terra drafts: one hung for 300 s, the others took up to 68 s.)
DRAFT_MIN_TIMEOUT_S: float = 75.0
# Instant (<1ms) policy fast-path for free routine trade/NAP/access offers without waking the LLM.
FAST_POLICY_DIPLOMACY_ENABLED: bool = True
# A refused deal is shown to the model for this many turns. Asking again sooner almost never works; waiting longer does not help.
DECLINED_DEAL_TURNS: int = 5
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

# Shorter text for the same facts (prompt_format.py) and shorter model answers ("count" for equal recruits).
# False gives the longer prompt from before 26 December 2026. Restart the app after a change.
COMPACT_PROMPT_TEXT: bool = True

# After orders, ask the game whether the armies are finished (settle.py) instead of always pausing 0.85-3.5 s.
# In any doubt the full pause stays. False: always the full pause. Restart the app after a change.
SETTLE_CHECKS: bool = True

# Rolling multi-turn main sessions (rolling_session.py): keep a faction's main planning session warm for up to
# K consecutive turns (with a safe diff briefing) to reuse provider prompt caches.
# Measured 27 Dec 2026: Antigravity needs about as many tokens either way, but drafts of turns 2-3 are 3-4 s faster. Codex
# gained neither: the same new input for a big faction, 27,000-51,000 re-read tokens on top, and drafts no faster.
# Claude (Sonnet, turns 2-3): 17 % cheaper drafts with a new conversation, the same speed.
# Automatically disabled (1) for Codex, Claude, Player2 (billed per resent token) and for multi-faction Ollama (KV-cache eviction).
# Set to 1 to disable rolling sessions everywhere.
ROLLING_SESSION_TURNS: int = 3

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
