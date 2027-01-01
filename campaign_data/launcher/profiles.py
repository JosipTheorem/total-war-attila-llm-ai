"""Local launcher profiles and campaign data paths."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import math
from pathlib import Path
import random
import re
import shutil
import tempfile
import time
import zlib
from typing import Any

import app_paths
from ai_agent.faction_ai import config
from . import campaign_slots
from .overlay import OVERLAY_HOTKEYS
from game_controler.start_game_continue.launch_continue import (
    DEFAULT_GAME_ROOT,
    STATE_READER_DIR,
    default_save_dir,
    parse_used_mods,
)

OPTION1_FACTIONS: tuple[str, ...] = (
    "mk_fact_venice",
    "mk_fact_milan",
    "mk_fact_austria",
    "mk_fact_bulgaria",
    "mk_fact_nicaea",
)

OPTION1_AI: dict[str, config.AISettings] = {
    "mk_fact_venice": config.AISettings("agy", "gemini-helium-low", "low"),
    "mk_fact_milan": config.AISettings("agy", "gemini-helium-low", "low"),
    "mk_fact_austria": config.AISettings("agy", "gemini-helium-low", "low"),
    "mk_fact_bulgaria": config.AISettings("agy", "gemini-helium-low", "low"),
    "mk_fact_nicaea": config.AISettings("agy", "gemini-helium-low", "low"),
}

DATA_DIR = app_paths.launcher_data_dir()
PROMPT_DIR = app_paths.prompt_dir()
STATE_FILE = STATE_READER_DIR / "state.json"
MODES = ("auto", "full", "hybrid", "council")
AGENTS = config.AGENTS
# Providers report their own levels (see ai_agent/model_catalog.py),
# so validation accepts any short lowercase level name.
_EFFORT_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,30}$")
MAX_FACTIONS = 100
# "Biggest rivals nearby": the AI always plays this many of the biggest factions around the player, and
# the next biggest takes over when one is destroyed. 0 = play the profile's own list instead.
AUTO_RIVALS = 3
AUTO_RIVAL_COUNTS = (1, 2, 3, 5)
NEARBY_POOL = 8  # factions without a shared border that still count as "around the player"
MAX_SAVE_BACKUPS = 5
RANDOM_PROMPT_POOL = (
    "archetype_legend_of_total_war.txt",
    "archetype_trickster_schemer.txt",
    "archetype_iron_bastion.txt",
    "archetype_grand_diplomat.txt",
    "archetype_relentless_warlord.txt",
)
PROTECTED_PROMPTS = frozenset({
    *RANDOM_PROMPT_POOL,
    config.PROMPT_NAME,
    config.UNIVERSAL_PROMPT_NAME,
    *config.FACTION_PROMPTS.values(),
})
_KEY = re.compile(r"[A-Za-z0-9_-]{1,96}")
_PROFILE_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}")
_PROMPT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\.txt")
_VANILLA_WORD_RE = re.compile(r"(?<![a-z0-9])(?:wre|ere)(?![a-z0-9])")
_MODS_CACHE: dict[Path, tuple[tuple[int, int] | None, dict[str, Any]]] = {}


# Faction memory / prompt-context limits a profile may override:
# key -> (config attribute, minimum, maximum, label, tooltip). Defaults come from config.py.
# Minimum is 1: memory.py trims with lst[-n:], and lst[-0:] would keep everything (no cap).
MEMORY_LIMITS: dict[str, tuple[str, int, int, str, str]] = {
    "max_history": ("MAX_HISTORY", 1, 30, "Turn history",
                    "How many recent turns of one-line summaries each faction remembers."),
    "max_milestones": ("MAX_MILESTONES", 3, 40, "Milestones",
                       "Key events kept long-term (captured cities, wars, peace, eliminations)."),
    "max_lessons": ("MAX_LESSONS", 1, 20, "Lessons",
                    "Short lessons the AI wrote for itself after failures."),
    "max_diplomacy_notes": ("MAX_DIPLOMACY_NOTES", 1, 20, "Diplomacy notes",
                            "Remembered promises and takeaways from diplomacy."),
    "max_combat_history": ("MAX_COMBAT_HISTORY", 1, 20, "Combat history",
                           "Recent battles and army moves the AI remembers."),
    "max_court_rounds": ("MAX_COURT_ROUNDS", 1, 12, "Court chat rounds",
                         "Max back-and-forth replies per diplomacy chat conversation."),
    "chat_history_turns": ("CHAT_HISTORY_TURNS", 1, 6, "Chat turns in prompt",
                           "How many turns of chat with you are included in each AI prompt."),
}


# Launcher choices for the one Ollama context size (tokens). Label -> num_ctx.
OLLAMA_CONTEXT_CHOICES: dict[str, int] = {"8K": 8192, "16K": 16384, "32K": 32768, "64K": 65536, "128K": 131072}


def default_memory_limits() -> dict[str, int]:
    return {key: int(getattr(config, attr)) for key, (attr, *_rest) in MEMORY_LIMITS.items()}


def _memory_limits(raw: Any) -> dict[str, int]:
    limits = default_memory_limits()
    if raw is None:
        return limits
    raw = _object(raw, "Memory limits")
    for key, value in raw.items():
        spec = MEMORY_LIMITS.get(key)
        if spec is None:
            raise ValueError(f"Unknown memory limit: {key!r}.")
        _attr, low, high, label, _tip = spec
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{label} must be a whole number between {low} and {high}.")
        limits[key] = value
    return limits


def _ollama_num_ctx(value: Any) -> int:
    if type(value) is not int or value not in OLLAMA_CONTEXT_CHOICES.values():
        allowed = ", ".join(str(v) for v in OLLAMA_CONTEXT_CHOICES.values())
        raise ValueError(f"Ollama context must be one of {allowed} tokens.")
    return value


@dataclass(frozen=True)
class Faction:
    key: str
    ai: config.AISettings
    prompt: Path


@dataclass(frozen=True)
class Profile:
    name: str
    preset: str
    game_root: Path
    save_dir: Path
    save_name: str | None
    campaign_folder: str
    backup: bool
    allow_vanilla: bool
    player: str | None
    factions: tuple[Faction, ...]
    imperial_mode: str
    interactive: bool
    auto_battle: str | None
    auto_diplomacy: str | None
    lock_native_diplomacy: bool
    include_faction_lore: bool = True
    directed_movement: bool = config.DIRECTED_MOVEMENT_ENABLED
    fast_policy_diplomacy: bool = True
    strategic_plan_interval: int = config.STRATEGIC_PLAN_INTERVAL
    strategic_thinking: str | None = config.STRATEGIC_THINKING
    strategic_plan_async: bool = config.STRATEGIC_PLAN_ASYNC
    max_steps: int = config.MAX_TURN_STEPS
    plan_ahead: str = config.PLAN_AHEAD
    front_agent_mode: str = config.FRONT_AGENT_MODE
    debug_order_reasons: bool = config.DEBUG_ORDER_REASONS
    debug_keep_bridge_results: bool = config.DEBUG_KEEP_BRIDGE_RESULTS
    overlay_hotkey: str = "F9"
    borderless_attila: bool = True
    memory_limits: dict[str, int] = field(default_factory=default_memory_limits)
    ollama_num_ctx: int = config.OLLAMA_NUM_CTX
    construction: str = config.CONSTRUCTION_MODE
    auto_rivals: int = 0

    def folder(self, base: Path = DATA_DIR) -> Path:
        return base / "sessions" / self.name


def _key(value: Any, label: str) -> str:
    if not isinstance(value, str) or _KEY.fullmatch(value) is None:
        raise ValueError(f"Invalid {label}: {value!r}")
    return value


def _profile_id(value: Any) -> str:
    if not isinstance(value, str) or _PROFILE_ID.fullmatch(value) is None:
        raise ValueError("Profile ID must use 1–48 lowercase letters, numbers, hyphens or underscores.")
    return value


def _object(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object.")
    return value


def _choice(value: Any, label: str, choices: tuple[Any, ...]) -> Any:
    if value not in choices:
        raise ValueError(f"Invalid {label}: {value!r}. Choose from {choices}.")
    return value


def _bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{label} must be true or false.")
    return value


def _path(value: Any, label: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} needs a path.")
    return Path(value).expanduser().resolve()


def _ai(values: dict[str, Any], inherited: config.AISettings) -> config.AISettings:
    agent = _choice(values.get("agent", inherited.agent), "provider", AGENTS)
    model = values.get("model", inherited.model if agent == inherited.agent else None)
    thinking = values.get("thinking", inherited.thinking if agent == inherited.agent else None)
    if model is not None and (not isinstance(model, str) or not model.strip() or len(model) > 200):
        raise ValueError("Model must be a nonempty name or null for the CLI default.")
    if thinking is not None and (not isinstance(thinking, str) or not _EFFORT_NAME.match(thinking)):
        raise ValueError(f"Invalid thinking effort: {thinking!r}. Use a level the provider lists, or null for the CLI default.")
    return config.AISettings(agent, model, thinking)


def builtin_profile(preset: str = "mk1212") -> dict[str, Any]:
    _choice(preset, "preset", ("mk1212", "custom"))
    mk = preset == "mk1212"
    return {
        "version": 1,
        "name": preset,
        "preset": preset,
        "game_root": str(DEFAULT_GAME_ROOT),
        "save_dir": str(default_save_dir()),
        "save_name": None,
        "campaign_folder": "main_attila",
        "backup": True,
        "allow_vanilla": False,
        "player": None,
        "watched": list(OPTION1_FACTIONS) if mk else [config.FACTION_KEY],
        "auto_rivals": 0,
        "ai": asdict(config.AISettings(config.AGENT, config.MODEL, config.THINKING)),
        "factions": {key: asdict(ai) for key, ai in (OPTION1_AI if mk else config.FACTION_AI).items()},
        "imperial_mode": config.IMPERIAL_MODE,
        "construction": config.CONSTRUCTION_MODE,
        "interactive": True,
        "auto_battle": None,
        "auto_diplomacy": None,
        "lock_native_diplomacy": True,
        "include_faction_lore": True,
        "directed_movement": config.DIRECTED_MOVEMENT_ENABLED,
        "fast_policy_diplomacy": config.FAST_POLICY_DIPLOMACY_ENABLED,
        "strategic_plan_interval": config.STRATEGIC_PLAN_INTERVAL,
        "strategic_thinking": config.STRATEGIC_THINKING,
        "strategic_plan_async": config.STRATEGIC_PLAN_ASYNC,
        "max_steps": config.MAX_TURN_STEPS,
        "plan_ahead": config.PLAN_AHEAD,
        "front_agent_mode": config.FRONT_AGENT_MODE,
        "debug_order_reasons": config.DEBUG_ORDER_REASONS,
        "debug_keep_bridge_results": config.DEBUG_KEEP_BRIDGE_RESULTS,
        "overlay_hotkey": "F9",
        "borderless_attila": True,
        "ollama_num_ctx": config.OLLAMA_NUM_CTX,
    }


def resolve_profile(raw: dict[str, Any]) -> Profile:
    raw = _object(raw, "Profile")
    if type(raw.get("version", 1)) is not int or raw.get("version", 1) != 1:
        raise ValueError("Unsupported profile version.")
    preset = _choice(raw.get("preset", "custom"), "preset", ("mk1212", "custom"))
    builtin = builtin_profile(preset)
    values = {**builtin, **raw}
    player = _key(values["player"], "human faction") if values["player"] is not None else None
    watched = values["watched"]
    auto_rivals = values["auto_rivals"]
    if type(auto_rivals) is not int or not 0 <= auto_rivals <= MAX_FACTIONS:
        raise ValueError(f"The number of automatic rivals must be between 0 (off) and {MAX_FACTIONS}.")
    if auto_rivals and not watched:
        watched = ["automatic_rivals"]  # placeholder: the real ones are chosen from the loaded campaign
    if not isinstance(watched, list) or not 1 <= len(watched) <= MAX_FACTIONS:
        raise ValueError(f"Choose between 1 and {MAX_FACTIONS} watched factions.")
    keys = [_key(key, "watched faction") for key in watched]
    if len(set(keys)) != len(keys):
        dup = next(k for i, k in enumerate(keys) if k in keys[:i])
        raise ValueError(f"Faction '{dup}' is already in the watched list.")
    if player in keys and not auto_rivals:  # automatic rivals never include the human player
        raise ValueError(
            f"Cannot watch '{player}' because this profile pins it as the human player "
            "(leave Player blank in Settings / Advanced to auto-detect)."
        )
    inherited = _ai(_object(values["ai"], "Global AI"), config.AISettings(config.AGENT, config.MODEL, config.THINKING))
    assignments = _object(values["factions"], "Faction settings")
    factions = []
    for key in keys:
        preset_ai = _object(builtin["factions"].get(key, {}), "Preset AI")
        override = _object(assignments.get(key, {}), f"AI settings for {key}")
        inherit_global = _bool(override.get("inherit_global", False), f"Global inheritance for {key}")
        ai = _ai(override, inherited if inherit_global else _ai(preset_ai, inherited))
        prompt_name = override.get("prompt", values.get("prompt"))
        if prompt_name is not None:
            if not isinstance(prompt_name, str) or not prompt_name.strip():
                raise ValueError(f"Invalid prompt for {key}.")
            prompt = (PROMPT_DIR / prompt_name).resolve()
            if not prompt.is_relative_to(PROMPT_DIR):
                raise ValueError(f"Choose a prompt inside {PROMPT_DIR}.")
        else:
            prompt = config.default_prompt_path(key)
        if not prompt.is_file():
            raise ValueError(f"Prompt for {key} is missing: {prompt}")
        factions.append(Faction(key, ai, prompt))
    save = values["save_name"]
    if save is not None and (
        not isinstance(save, str) or not save.lower().endswith(".save")
        or any(char in save for char in '/\\:*?"<>|') or Path(save).name != save
    ):
        raise ValueError("Choose a .save filename in the Attila saves folder.")
    strat_interval_raw = values.get("strategic_plan_interval", config.STRATEGIC_PLAN_INTERVAL)
    if type(strat_interval_raw) is not int or not 0 <= strat_interval_raw <= 20:
        raise ValueError("Strategic review interval must be an integer between 0 (Off) and 20.")
    strat_thinking_raw = values.get("strategic_thinking", config.STRATEGIC_THINKING)
    if strat_thinking_raw is not None and (
        not isinstance(strat_thinking_raw, str) or not _EFFORT_NAME.match(strat_thinking_raw)
    ):
        raise ValueError(f"Invalid strategic review thinking effort: {strat_thinking_raw!r}.")
    max_steps_raw = values.get("max_steps", config.MAX_TURN_STEPS)
    if type(max_steps_raw) is not int or not 1 <= max_steps_raw <= 5:
        raise ValueError("Max intra-turn steps must be an integer between 1 and 5.")
    plan_ahead_raw = values.get("plan_ahead", config.PLAN_AHEAD)
    if plan_ahead_raw not in config.PLAN_AHEAD_MODES:
        raise ValueError(f"Invalid plan-ahead mode: {plan_ahead_raw!r}.")
    front_mode_raw = values.get("front_agent_mode", config.FRONT_AGENT_MODE)
    if front_mode_raw not in config.FRONT_AGENT_MODES:
        raise ValueError(f"Invalid front-agent mode: {front_mode_raw!r}.")
    return Profile(
        _profile_id(values["name"]), preset, _path(values["game_root"], "Game root"),
        _path(values["save_dir"], "Save directory"), save, _key(values["campaign_folder"], "campaign folder"),
        _bool(values["backup"], "Save backup"), _bool(values["allow_vanilla"], "Vanilla"),
        player, tuple(factions), _choice(values["imperial_mode"], "imperial mode", MODES),
        _bool(values["interactive"], "Interactive"),
        _choice(values["auto_battle"], "automatic battle", (None, "autoresolve", "retreat")),
        _choice(values["auto_diplomacy"], "automatic diplomacy", (None, "accept", "decline")),
        _bool(values["lock_native_diplomacy"], "Native diplomacy lock"),
        _bool(values.get("include_faction_lore", True), "Include faction lore"),
        _bool(values["directed_movement"], "City and army movement goals"),
        _bool(values.get("fast_policy_diplomacy", config.FAST_POLICY_DIPLOMACY_ENABLED), "Fast policy diplomacy"),
        strat_interval_raw,
        strat_thinking_raw,
        _bool(values.get("strategic_plan_async", config.STRATEGIC_PLAN_ASYNC), "Async strategic review"),
        max_steps_raw,
        plan_ahead_raw,
        front_mode_raw,
        _bool(values.get("debug_order_reasons", config.DEBUG_ORDER_REASONS), "Debug order reasons"),
        _bool(values.get("debug_keep_bridge_results", config.DEBUG_KEEP_BRIDGE_RESULTS), "Debug keep bridge results"),
        _choice(values.get("overlay_hotkey", "F9"), "overlay hotkey", OVERLAY_HOTKEYS),
        _bool(values.get("borderless_attila", True), "Auto borderless fullscreen"),
        _memory_limits(values.get("memory_limits")),
        _ollama_num_ctx(values.get("ollama_num_ctx", config.OLLAMA_NUM_CTX)),
        construction=_choice(values.get("construction", config.CONSTRUCTION_MODE), "Construction",
                             config.CONSTRUCTION_MODES),
        auto_rivals=auto_rivals,
    )


def profile_path(name: str, base: Path = DATA_DIR) -> Path:
    return base / "profiles" / f"{_profile_id(name)}.json"


def save_profile(raw: dict[str, Any], base: Path = DATA_DIR) -> Path:
    path = profile_path(resolve_profile(raw).name, base)
    path.parent.mkdir(parents=True, exist_ok=True)
    # A unique sibling staging file also allows two windows to save different profiles.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as file:
        staged = Path(file.name)
        try:
            json.dump(raw, file, indent=2, ensure_ascii=False)
            file.write("\n")
        except BaseException:
            file.close()
            staged.unlink(missing_ok=True)
            raise
    try:
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)
    return path


def load_profile(name: str, base: Path = DATA_DIR) -> dict[str, Any]:
    path = profile_path(name, base)
    if not path.is_file() and name in ("mk1212", "custom"):
        return builtin_profile(name)
    raw = _object(json.loads(path.read_text(encoding="utf-8")), "Profile")
    if resolve_profile(raw).name != name:
        raise ValueError(f"Profile name does not match {path.name}.")
    raw.setdefault("auto_rivals", 0)  # saved before automatic rivals existed: keep the player's own list
    return raw


def discover_saves(folder: Path) -> list[str]:
    saves = [(item.stat().st_mtime_ns, item.name) for item in folder.glob("*.save") if item.is_file()]
    return [name for _, name in sorted(saves, reverse=True)]


def faction_choices(state: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in state.get("factions") or []:
        if not (
            isinstance(item, dict)
            and isinstance(item.get("key"), str)
            and _KEY.fullmatch(item["key"])
            and isinstance(item.get("is_human"), bool)
            and item.get("is_dead") is not True
        ):
            continue
        # When full region/force lists are present, treat 0-region 0-force AI entries as eliminated.
        regs = item.get("regions")
        forces = item.get("forces")
        if (
            item["is_human"] is False
            and isinstance(regs, list)
            and isinstance(forces, list)
            and len(regs) == 0
            and len(forces) == 0
        ):
            continue
        out.append({"key": item["key"], "is_human": item["is_human"]})
    return out


def cached_state(state_file: Path = STATE_FILE) -> dict[str, Any] | None:
    try:
        return _object(json.loads(state_file.read_text(encoding="utf-8")), "Campaign state")
    except (OSError, ValueError):
        return None


def _faction_points(faction: dict[str, Any], region_coords: dict[str, tuple[float, float]]) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for rkey in faction.get("regions") or []:
        coord = region_coords.get(str(rkey))
        if coord is not None:
            pts.append(coord)
    for ch in faction.get("characters") or []:
        if isinstance(ch, dict) and ch.get("x") is not None and ch.get("y") is not None:
            pts.append((float(ch["x"]), float(ch["y"])))
    return pts


def _faction_size(faction: dict[str, Any]) -> int:
    """Regions count most. Field units rank hordes and factions with equally many regions."""
    units = sum(
        len(force.get("units") or [])
        for force in faction.get("forces") or [] if isinstance(force, dict) and not force.get("is_garrison")
    )
    return 10 * len(faction.get("regions") or []) + units


def _bordering_factions(state: dict[str, Any], faction: dict[str, Any] | None) -> set[str]:
    """Owners of the regions next to this faction's regions."""
    regions = {r["key"]: r for r in state.get("regions") or [] if isinstance(r, dict) and isinstance(r.get("key"), str)}
    return {
        str((regions.get(near) or {}).get("owner"))
        for own in (faction or {}).get("regions") or [] for near in (regions.get(str(own)) or {}).get("adjacent") or []
    }


def select_ai_factions(
    state: dict[str, Any],
    count: int,
    mode: str = "random_nearby",
    *,
    exclude: set[str] | None = None,
    rng: random.Random | None = None,
) -> list[str]:
    """Select `count` AI factions from campaign `state`.

    Modes: 'nearest', 'biggest_nearby' (biggest of those that border the player or are nearest),
    'random_nearby' or 'random_world'.
    """
    if mode not in ("nearest", "biggest_nearby", "random_nearby", "random_world"):
        raise ValueError(f"Unsupported faction selection mode: {mode!r}")
    if count < 1:
        raise ValueError("Choose at least 1 faction.")
    excluded = set(exclude or ())
    factions_list = [f for f in (state.get("factions") or []) if isinstance(f, dict) and isinstance(f.get("key"), str)]
    region_coords: dict[str, tuple[float, float]] = {}
    for reg in state.get("regions") or []:
        if isinstance(reg, dict) and isinstance(reg.get("key"), str) and reg.get("x") is not None and reg.get("y") is not None:
            region_coords[reg["key"]] = (float(reg["x"]), float(reg["y"]))

    player_key = state.get("player_faction")
    player_fac = next((f for f in factions_list if f.get("key") == player_key or f.get("is_human") is True), None)
    player_pts = _faction_points(player_fac, region_coords) if player_fac else []

    candidates: list[tuple[float, str]] = []
    for fac in factions_list:
        key = fac["key"]
        if fac.get("is_human") is True or fac.get("is_dead") is True or key == player_key or key in excluded:
            continue
        if _KEY.fullmatch(key) is None or "rebel" in key.lower():
            continue
        # Same elimination rule as faction_choices(): no regions and no armies means the faction is gone.
        regs, forces = fac.get("regions"), fac.get("forces")
        if isinstance(regs, list) and isinstance(forces, list) and not regs and not forces:
            continue
        pts = _faction_points(fac, region_coords)
        if player_pts and pts:
            dist = min(math.hypot(px - fx, py - fy) for px, py in player_pts for fx, fy in pts)
        else:
            dist = 99999.0
        candidates.append((dist, key))

    if not candidates:
        return []
    rand = rng or random.Random()
    want = min(count, len(candidates))
    if mode == "nearest":
        candidates.sort(key=lambda item: (item[0], item[1]))
        return [key for _, key in candidates[:want]]
    if mode == "biggest_nearby":
        candidates.sort(key=lambda item: (item[0], item[1]))
        bordering = _bordering_factions(state, player_fac)
        size = {fac["key"]: _faction_size(fac) for fac in factions_list}
        pool_size = max(NEARBY_POOL, want)
        around = [item for i, item in enumerate(candidates) if i < pool_size or item[1] in bordering]
        around.sort(key=lambda item: (-size[item[1]], item[0], item[1]))
        return [key for _, key in around[:want]]
    if mode == "random_nearby":
        candidates.sort(key=lambda item: (item[0], item[1]))
        pool_size = min(len(candidates), max(want * 2, want + 6))
        pool = [key for _, key in candidates[:pool_size]]
        rand.shuffle(pool)
        return pool[:want]
    keys = [key for _, key in candidates]
    rand.shuffle(keys)
    return keys[:want]


def pick_random_prompts(
    faction_keys: list[str],
    *,
    prompt_dir: Path = PROMPT_DIR,
    include_custom: bool = False,
    rng: random.Random | None = None,
) -> dict[str, str]:
    """Assign varied random personality prompt filenames to each faction key."""
    available = [item["filename"] for item in list_prompts(prompt_dir)]
    if include_custom:
        pool = available
    else:
        pool = [fn for fn in RANDOM_PROMPT_POOL if fn in available]
        if not pool:
            pool = [fn for fn in available if fn.startswith("archetype_") or fn == "universal_strategist.txt"]
        if not pool:
            pool = available
    if not pool:
        return {}
    rand = rng or random.Random()
    deck: list[str] = []
    out: dict[str, str] = {}
    for key in faction_keys:
        if not deck:
            deck = list(pool)
            rand.shuffle(deck)
        out[key] = deck.pop()
    return out


# Simple mode: which built-in personalities the automatic rivals get.
RIVAL_STYLES: dict[str, tuple[str, ...]] = {
    "mixed": RANDOM_PROMPT_POOL,
    "conqueror": ("archetype_legend_of_total_war.txt",),
    "schemer": ("archetype_trickster_schemer.txt",),
    "bastion": ("archetype_iron_bastion.txt",),
    "diplomat": ("archetype_grand_diplomat.txt",),
    "warlord": ("archetype_relentless_warlord.txt",),
}


def campaign_key(campaign: Any, player: Any) -> str:
    """Identify a campaign well enough to give it back the rivals it had."""
    return f"{campaign or '?'}|{player or '?'}"


def automatic_roster(raw: dict[str, Any], state: dict[str, Any], rivals: dict[str, Any]) -> dict[str, Any]:
    """Return `raw` with AI rivals chosen from the loaded campaign.

    Hand-picked factions win. Otherwise the rivals this campaign already had (`current`) stay until they
    are destroyed, and the biggest factions around the player fill the free places. A faction always gets
    the same personality. Without a `style`, the profile's own prompts are kept. All use the profile's global AI.
    """
    living = {item["key"] for item in faction_choices(state) if item["is_human"] is False}
    watched = [key for key in rivals.get("picked") or [] if key in living]
    if not watched:
        count = max(1, min(MAX_FACTIONS, int(rivals.get("count") or 1)))
        keep = rivals.get("current") or []
        if not keep and state.get("turn") != 1:  # a new campaign starts with fresh rivals
            campaign = campaign_key(state.get("campaign_name"), state.get("player_faction"))
            keep = (rivals.get("remembered") or {}).get(campaign) or []
        watched = [key for key in keep if key in living][:count]
        if len(watched) < count:
            watched += select_ai_factions(state, count - len(watched), "biggest_nearby", exclude=set(watched))
    if not watched:
        raise ValueError("No AI factions were found in this campaign.")
    style = rivals.get("style")
    pool = RIVAL_STYLES.get(str(style), RANDOM_PROMPT_POOL)
    factions = {}
    for key in watched:
        saved = (raw.get("factions") or {}).get(key) or {}
        entry = {"inherit_global": True, **({"prompt": saved["prompt"]} if saved.get("prompt") else {})}
        if style or not (entry.get("prompt") or raw.get("prompt")):
            entry["prompt"] = pool[zlib.crc32(key.encode("utf-8")) % len(pool)]
        factions[key] = entry
    return {**raw, "watched": watched, "factions": factions}


def cached_factions(state_file: Path = STATE_FILE) -> list[dict[str, Any]]:
    try:
        return faction_choices(_object(json.loads(state_file.read_text(encoding="utf-8")), "Campaign state"))
    except (OSError, ValueError):
        return []


def faction_name(key: str) -> str:
    """Use a readable fallback for factions absent from the latest snapshot."""
    names = {"mk_fact_latinempire": "Latin Empire", "att_fact_axum": "Aksum",
             "att_fact_visigothi": "Visigoths"}
    if key in names:
        return names[key]
    return key.rsplit("_fact_", 1)[-1].replace("_", " ").replace("-", " ").title()


def cached_faction_names(state_file: Path = STATE_FILE) -> dict[str, str]:
    """Read localized names without adding fields to the worker's faction choices."""
    try:
        state = _object(json.loads(state_file.read_text(encoding="utf-8")), "Campaign state")
    except (OSError, ValueError):
        return {}
    return {
        item["key"]: item["name"].strip()
        for item in state.get("factions") or []
        if isinstance(item, dict) and isinstance(item.get("key"), str)
        and isinstance(item.get("name"), str) and item["name"].strip()
        and item["name"] not in (item["key"], f"factions_screen_name_{item['key']}")
    }


def confirmed_player(state: dict[str, Any]) -> str:
    player = state.get("player_faction")
    if not isinstance(player, str) or {"key": player, "is_human": True} not in faction_choices(state):
        raise ValueError("A fresh snapshot did not confirm a human player faction.")
    return player


def validate_roster(profile: Profile, state: dict[str, Any]) -> str:
    choices = {item["key"]: item["is_human"] for item in faction_choices(state)}
    player = confirmed_player(state)
    if profile.player is not None and profile.player != player:
        raise ValueError(f"Loaded human faction is {player}; the profile selects {profile.player}.")
    invalid = [faction.key for faction in profile.factions if choices.get(faction.key) is not False]
    if invalid:
        raise ValueError(f"Watched factions are human or unavailable in this campaign: {', '.join(invalid)}")
    return player


def _backup_sort_key(path: Path) -> tuple[int, str]:
    prefix = path.name.split("-", 1)[0]
    stamp = int(prefix) if prefix.isdigit() else path.stat().st_mtime_ns
    return (stamp, path.name)


def backup_selected_save(
    source: Path,
    folder: Path,
    *,
    keep: int = MAX_SAVE_BACKUPS,
) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder, prefix="save-") as staged_dir:
        staged = Path(staged_dir) / source.name
        before = source.stat()
        shutil.copy2(source, staged)
        after = source.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise OSError("The selected save changed during backup.")
        dest = folder / f"{time.time_ns()}-{source.name}"
        staged.replace(dest)
    if keep > 0:
        backups = sorted(
            (p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".save"),
            key=_backup_sort_key,
            reverse=True,
        )
        for old in backups[keep:]:
            if old != dest:
                try:
                    old.unlink()
                except OSError:
                    pass
    return dest


def delete_profile(name: str, base: Path = DATA_DIR) -> bool:
    """Delete a saved user profile JSON (built-in mk1212/custom cannot be removed)."""
    pid = _profile_id(name)
    if pid in ("mk1212", "custom"):
        raise ValueError(f"Built-in profile '{pid}' cannot be deleted.")
    path = profile_path(pid, base)
    if not path.is_file():
        return False
    path.unlink()
    return True


def sanitize_prompt_filename(name: str) -> str:
    """Normalize and validate a prompt filename inside PROMPT_DIR."""
    if not isinstance(name, str):
        raise ValueError("Prompt filename must be text.")
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("Enter a prompt name.")
    if cleaned.lower().endswith(".txt"):
        cleaned = cleaned[:-4] + ".txt"
    else:
        cleaned = f"{cleaned}.txt"
    if (
        ".." in cleaned
        or any(ch in cleaned for ch in '/\\:*?"<>|')
        or Path(cleaned).name != cleaned
        or _PROMPT_NAME.fullmatch(cleaned) is None
    ):
        raise ValueError("Prompt name must use letters, numbers, underscores, hyphens or dots (ending in .txt).")
    return cleaned


def _resolve_prompt_path(filename: str, prompt_dir: Path = PROMPT_DIR) -> Path:
    safe = sanitize_prompt_filename(filename)
    root = prompt_dir.resolve()
    target = (root / safe).resolve()
    if not target.is_relative_to(root):
        raise ValueError(f"Prompt path must stay inside {root}.")
    return target


def list_prompts(prompt_dir: Path = PROMPT_DIR) -> list[dict[str, Any]]:
    """Return metadata for all .txt prompts inside prompt_dir."""
    root = prompt_dir.resolve()
    if not root.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for path in sorted(root.glob("*.txt"), key=lambda p: p.name.casefold()):
        if not path.is_file():
            continue
        is_universal = path.name.startswith("archetype_") or path.name == "universal_strategist.txt"
        items.append({
            "filename": path.name,
            "path": path,
            "universal": is_universal,
            "protected": path.name in PROTECTED_PROMPTS,
            "size": path.stat().st_size,
        })
    items.sort(key=lambda item: (0 if item["universal"] else 1, item["filename"].casefold()))
    return items


def read_prompt(filename: str, prompt_dir: Path = PROMPT_DIR) -> str:
    target = _resolve_prompt_path(filename, prompt_dir)
    if not target.is_file():
        raise FileNotFoundError(f"Prompt not found: {target.name}")
    return target.read_text(encoding="utf-8")


def save_prompt(filename: str, content: str, prompt_dir: Path = PROMPT_DIR) -> Path:
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Prompt text cannot be empty.")
    target = _resolve_prompt_path(filename, prompt_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    normalized = content.replace("\r\n", "\n").rstrip() + "\n"
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False, mode="w", encoding="utf-8", newline="\n") as fh:
        staged = Path(fh.name)
        try:
            fh.write(normalized)
        except BaseException:
            fh.close()
            staged.unlink(missing_ok=True)
            raise
    try:
        staged.replace(target)
    finally:
        staged.unlink(missing_ok=True)
    return target


def delete_prompt(filename: str, prompt_dir: Path = PROMPT_DIR) -> bool:
    target = _resolve_prompt_path(filename, prompt_dir)
    if target.name in PROTECTED_PROMPTS:
        raise ValueError(f"Built-in core prompt '{target.name}' cannot be deleted (you can still edit or duplicate it).")
    if not target.is_file():
        return False
    target.unlink()
    return True


def _strip_prompt_refs(raw: dict[str, Any], filename: str) -> bool:
    """Remove `filename` as default/per-faction prompt from a raw profile dict. Returns True if changed."""
    changed = False
    if raw.get("prompt") == filename:
        raw.pop("prompt")
        changed = True
    factions = raw.get("factions")
    if isinstance(factions, dict):
        for entry in factions.values():
            if isinstance(entry, dict) and entry.get("prompt") == filename:
                entry.pop("prompt")
                changed = True
    return changed


def profiles_referencing_prompt(filename: str, base: Path = DATA_DIR, *, exclude: str | None = None) -> list[str]:
    """Return saved profile IDs whose default or per-faction prompt is `filename`."""
    names: list[str] = []
    for path in sorted((base / "profiles").glob("*.json")):
        if path.stem == exclude:
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(raw, dict) and _strip_prompt_refs(raw, filename):
            names.append(path.stem)
    return names


def remove_prompt_references(filename: str, base: Path = DATA_DIR, *, exclude: str | None = None) -> list[str]:
    """Reset saved profiles that use a deleted prompt back to Default, so they stay loadable."""
    updated: list[str] = []
    for path in sorted((base / "profiles").glob("*.json")):
        if path.stem == exclude:
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(raw, dict) or not _strip_prompt_refs(raw, filename):
            continue
        staged = path.with_name(path.name + ".tmp")
        staged.write_text(json.dumps(raw, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        staged.replace(path)
        updated.append(path.stem)
    return updated


def describe_active_mods(game_root: Path) -> dict[str, Any]:
    """Inspect used_mods.txt under game_root (cached by file mtime+size) and return a mod summary."""
    used_mods_path = Path(game_root) / "used_mods.txt"
    try:
        st = used_mods_path.stat()
        sig: tuple[int, int] | None = (st.st_mtime_ns, st.st_size)
    except OSError:
        sig = None
    cached = _MODS_CACHE.get(used_mods_path)
    if cached is not None and cached[0] == sig:
        return dict(cached[1])

    if sig is None:
        result: dict[str, Any] = {
            "exists": False,
            "is_vanilla": True,
            "packs": [],
            "mod_family": "vanilla",
            "summary": "Vanilla ATTILA (no active mods)",
        }
        _MODS_CACHE[used_mods_path] = (None, result)
        return dict(result)
    try:
        parsed = parse_used_mods(used_mods_path, Path(game_root))
    except OSError:
        result = {
            "exists": False,
            "is_vanilla": True,
            "packs": [],
            "mod_family": "vanilla",
            "summary": "Could not read used_mods.txt",
        }
        return result
    packs = list(parsed.get("mods") or [])
    lower_packs = [p.lower() for p in packs]
    if not packs:
        result = {
            "exists": True,
            "is_vanilla": True,
            "packs": [],
            "mod_family": "vanilla",
            "summary": "Vanilla ATTILA (empty used_mods.txt)",
        }
        _MODS_CACHE[used_mods_path] = (sig, result)
        return dict(result)
    if any("1212" in p for p in lower_packs):
        family = "mk1212"
        summary = f"MK 1212 AD ({len(packs)} packs)"
    elif any(tok in p for p in lower_packs for tok in ("dawnless", "lotr", "rise_of_mordor", "mordor")):
        family = "lotr"
        summary = f"Dawnless Days / LOTR ({len(packs)} packs)"
    elif any("ancient_empires" in p or "ae_" in p for p in lower_packs):
        family = "ancient_empires"
        summary = f"Ancient Empires ({len(packs)} packs)"
    else:
        family = "custom"
        preview = ", ".join(packs[:2]) + ("…" if len(packs) > 2 else "")
        summary = f"Custom mod list ({len(packs)} packs: {preview})"
    result = {
        "exists": True,
        "is_vanilla": False,
        "packs": packs,
        "mod_family": family,
        "summary": summary,
    }
    _MODS_CACHE[used_mods_path] = (sig, result)
    return dict(result)


def save_mod_mismatch_warning(save_name: str | None, mod_family: str, profile_name: str = "") -> str | None:
    """Return a non-blocking warning when the selected save name looks unrelated to active mods/profile."""
    if not save_name:
        return None
    low = save_name.lower()
    save_family: str | None = None
    if any(tok in low for tok in ("1212", "england", "sicily", "france", "milan", "venice", "bosphorus", "europe40")):
        save_family = "mk1212"
    elif any(tok in low for tok in ("lotr", "gondor", "mordor", "rohan", "erebor", "dawnless")):
        save_family = "lotr"
    elif any(tok in low for tok in ("vanilla", "aksum", "western_roman", "eastern_roman")) or _VANILLA_WORD_RE.search(low):
        save_family = "vanilla"
    if save_family and mod_family in ("mk1212", "lotr", "vanilla") and save_family != mod_family:
        labels = {"mk1212": "MK 1212 AD", "lotr": "LOTR / Dawnless Days", "vanilla": "Vanilla ATTILA"}
        return (
            f"Warning: '{save_name}' looks like {labels[save_family]}, "
            f"but active used_mods.txt is {labels[mod_family]}. "
            "Launch may fail unless you switch mods first or use Attach."
        )
    if profile_name == "mk1212" and save_family in ("lotr", "vanilla"):
        return f"Warning: '{save_name}' may not match profile '{profile_name}' (different factions)."
    if profile_name.startswith("vanilla-") and save_family in ("mk1212", "lotr"):
        return f"Warning: '{save_name}' looks modded, but profile is Vanilla ATTILA."
    return None


def memory_dir(profile_name: str, base: Path = DATA_DIR) -> Path:
    return base / "sessions" / _profile_id(profile_name) / "memory"


def memory_factions(raw: dict[str, Any], profile_name: str, active: list[str], base: Path = DATA_DIR) -> list[str]:
    """Factions whose memory the player can view: the ones the AI plays, or played last in this campaign."""
    if not raw.get("auto_rivals"):
        return list(raw.get("watched") or [])
    return list(active) or campaign_slots.load_rivals(memory_dir(profile_name, base).parent)


def read_faction_memory(profile_name: str, faction_key: str, base: Path = DATA_DIR) -> dict[str, Any] | None:
    path = memory_dir(profile_name, base) / f"{_key(faction_key, 'faction')}.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def reset_faction_memory(profile_name: str, faction_key: str | None = None, base: Path = DATA_DIR) -> int:
    folder = memory_dir(profile_name, base)
    removed = 0
    if faction_key is not None:
        if not folder.is_dir():
            return 0
        target = folder / f"{_key(faction_key, 'faction')}.json"
        if target.is_file():
            target.unlink()
            return 1
        return 0
    if folder.is_dir():
        for path in folder.glob("*.json"):
            if path.is_file():
                path.unlink()
                removed += 1
    session_dir = base / "sessions" / _profile_id(profile_name)
    for slot_file in ("campaign_slots.json", "campaign_slot_swap.json", "fingerprints.json"):
        p = session_dir / slot_file
        if p.is_file():
            try:
                p.unlink()
            except OSError:
                pass
    for sub_dir in ("chat", "campaigns"):
        d = session_dir / sub_dir
        if d.is_dir():
            shutil.rmtree(d, ignore_errors=True)
    return removed
