"""Simple mode: one screen, three choices and one button that always does the next needed step.

It drives the same profile, checks and worker commands as Advanced. The settings live in an ordinary
profile called "simple-mode", and the few choices plus the last rivals per campaign in `simple_mode.json`.
"""

from __future__ import annotations

import json
from pathlib import Path
import threading
from typing import Any

from ai_agent import model_catalog

from . import app as tk_app
from . import profiles

PROFILE_ID = "simple-mode"
MODES = ("simple", "advanced")
RIVAL_COUNTS = profiles.AUTO_RIVAL_COUNTS
MAX_PICKED = 10
MAX_AUTO_RIVALS = 20
MAX_REMEMBERED_CAMPAIGNS = 20

AI_NAMES = {
    "agy": ("Gemini", "Antigravity"),
    "codex": ("ChatGPT", "Codex"),
    "claude": ("Claude", "Claude Code"),
    "ollama": ("Local AI", "Ollama, free"),
    "player2": ("Player2", "Player2 app"),
}
STYLE_NAMES = {
    "mixed": ("Mixed", "Variety of styles"),
    "conqueror": ("Conquerors", "Relentless domination"),
    "schemer": ("Tricksters", "Cunning and treacherous"),
    "bastion": ("Bastions", "Wealthy and fortified"),
    "diplomat": ("Diplomats", "Alliances and vassals"),
    "warlord": ("Warlords", "Audacious and battle-hungry"),
}
# Checks a player can fix, in plain words. Anything else shows the check's own name and detail.
CHECK_HELP = {
    "Steam client": "Start Steam, then press Refresh.",
    "Compatible game engine": "This version of Attila is not supported. Verify the game files in Steam, then press Refresh.",
    "Attila and Steam App ID": "The game folder looks incomplete. Choose the folder that contains Attila.exe.",
    "Active mod list": "The mod list could not be read. Start Attila once from its launcher, then press Refresh.",
    "Selected save": "That save is gone. Pick another one.",
    "Attila save directory": "Open Attila yourself, load your campaign, then press Start.",
    "Player2 app": "Start the Player2 app and sign in, then press Refresh.",
}


NO_AI_HELP = (
    "You need one AI app. Install Codex, Claude Code, Antigravity or Player2 and sign in with your account, "
    "or use Ollama for free. Then press Refresh."
)
WRONG_MODS_HELP = (
    "This save seems to need other mods than the ones you used last time. If it does not load, "
    "open Attila yourself with the right mods, load the save, then press Start here."
)


def _prefs_file() -> Path:
    return profiles.DATA_DIR / "simple_mode.json"


def _valid_rival_count(value: Any) -> int | None:
    if type(value) is int and 1 <= value <= MAX_AUTO_RIVALS:
        return value
    return None


def load_prefs() -> dict[str, Any]:
    try:
        raw = json.loads(_prefs_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    raw = raw if isinstance(raw, dict) else {}
    picked, last = raw.get("picked"), raw.get("last_rivals")
    saved_count = _valid_rival_count(raw.get("count"))
    return {
        "mode": raw.get("mode") if raw.get("mode") in MODES else "simple",
        "ai": raw.get("ai") if raw.get("ai") in AI_NAMES else None,
        "count": saved_count if saved_count is not None else profiles.AUTO_RIVALS,
        "style": raw.get("style") if raw.get("style") in STYLE_NAMES else "mixed",
        "picked": [key for key in picked if isinstance(key, str)][:MAX_PICKED] if isinstance(picked, list) else [],
        "last_rivals": {
            key: [item for item in keys if isinstance(item, str)]
            for key, keys in last.items() if isinstance(keys, list)
        } if isinstance(last, dict) else {},
    }


def save_prefs(prefs: dict[str, Any]) -> None:
    path = _prefs_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(prefs, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


class SimpleModeMixin:
    """Simple-mode half of `WebLauncherController` (uses its lock, vars, raw profile and worker client)."""

    def _init_simple(self, ui_mode: str) -> None:
        self.ui_mode = "advanced"
        self.prefs = load_prefs()
        self.scanned_turn: int | None = None
        self._scan_after_check = False
        self._scan_from_simple = False
        self._save_picked = False  # until the player picks a save, the newest one is used
        self._advanced_profile = self.profile_name
        if ui_mode == "simple":
            self._enter_simple_unlocked()

    def _simple(self) -> bool:
        return self.ui_mode == "simple"

    def _save_prefs_unlocked(self) -> None:
        try:
            save_prefs(self.prefs)
        except OSError as exc:
            self._set_status_unlocked(f"Could not save your choices: {exc}", tone="warn")

    # ---- Switching ----

    def set_ui_mode(self, mode: str) -> dict[str, Any]:
        if mode not in MODES:
            return {"ok": False, "error": "Unknown mode."}
        with self._lock:
            if mode != self.ui_mode:
                if self.phase != "idle" and not (self.phase == "checking" and self.setup_request in ("check", "scan")):
                    return {"ok": False, "error": "Stop the AI before switching between Simple and Advanced."}
                try:
                    if mode == "simple":
                        self._advanced_profile = self.profile_name
                        self._enter_simple_unlocked()
                    else:
                        self.ui_mode = "advanced"
                        self._load_profile_unlocked(self._advanced_profile)
                except (OSError, ValueError, TypeError) as exc:
                    self._set_status_unlocked(str(exc), tone="error")
                    self._notify_change()
                    return {"ok": False, "error": str(exc)}
                self._scan_after_check = False
                self._set_status_unlocked("")
                self.prefs["mode"] = mode
                self._save_prefs_unlocked()
            if self._simple() and self.active_tab == "prompts":
                self.active_tab = "play"
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "state": state}

    def _enter_simple_unlocked(self) -> None:
        folders = {key: self.vars[key] for key in ("game_root", "save_dir") if str(self.vars[key]).strip()}
        try:
            raw = profiles.load_profile(PROFILE_ID)
        except (OSError, ValueError):
            raw = {**profiles.builtin_profile("custom"), **folders}
        self.ui_mode = "simple"
        self._save_picked = False
        rivals = self._remembered_rivals_unlocked()
        placeholder = rivals or list(raw.get("watched") or [])[:1] or ["att_fact_western_roman_empire"]
        self._fill_profile_unlocked({
            **raw,
            "name": PROFILE_ID, "preset": "custom", "player": None, "allow_vanilla": True, "prompt": None,
            "save_name": None,
            "ai": self._simple_ai_unlocked(),
            "watched": placeholder,
            "factions": {key: {"inherit_global": True} for key in placeholder},
        })
        self._default_save_unlocked()

    def _default_save_unlocked(self) -> None:
        """The newest save is the campaign the player wants to continue, unless they picked another one."""
        if not self.vars["save_name"]:
            self._save_picked = False
        if self._simple() and self.saves and not self._save_picked and self.vars["save_name"] != self.saves[0]:
            self.vars["save_name"] = self.saves[0]
            self._refresh_env_indicators_unlocked()
            self._request_check_unlocked()

    def _persist_simple_unlocked(self) -> None:
        try:
            profiles.save_profile({**self._profile_unlocked(), "save_name": None})
            self._refresh_profile_names()
        except (OSError, ValueError, TypeError) as exc:
            self._set_status_unlocked(str(exc), tone="error")

    # ---- Choices ----

    def _ai_ready(self, agent: str) -> bool:
        return bool((((self.model_catalog or {}).get("providers") or {}).get(agent) or {}).get("ok"))

    def _simple_agent_unlocked(self) -> str:
        """The player's pick, else the first AI app that answers."""
        return self.prefs["ai"] or next((a for a in profiles.AGENTS if self._ai_ready(a)), profiles.AGENTS[0])

    def _simple_ai_unlocked(self) -> dict[str, Any]:
        agent = self._simple_agent_unlocked()
        model, thinking = model_catalog.newest_medium(self.model_catalog, agent)
        return {"agent": agent, "model": model, "thinking": thinking}

    def _sync_simple_ai_unlocked(self) -> None:
        ai = self._simple_ai_unlocked()
        self.vars["agent"] = ai["agent"]
        self.vars["model"] = ai["model"] or ""
        self.vars["thinking"] = ai["thinking"] or tk_app.CLI_DEFAULT
        self._request_check_unlocked()

    def set_simple_options(self, patch: dict[str, Any]) -> dict[str, Any]:
        """Apply `ai`, `count`, `style`, `picked` or `save_name` and remember them."""
        if not isinstance(patch, dict):
            return {"ok": False, "error": "Invalid choice."}
        with self._lock:
            if not self._simple():
                return {"ok": False, "error": "These choices belong to Simple mode."}
            if "ai" in patch and patch["ai"] in AI_NAMES:
                self.prefs["ai"] = patch["ai"]
                self._sync_simple_ai_unlocked()
            if "count" in patch:
                valid_count = _valid_rival_count(patch["count"])
                if valid_count is not None:
                    self.prefs["count"], self.prefs["picked"] = valid_count, []
            if "style" in patch and patch["style"] in STYLE_NAMES:
                self.prefs["style"] = patch["style"]
            if isinstance(patch.get("picked"), list):
                self.prefs["picked"] = [key for key in patch["picked"] if isinstance(key, str)][:MAX_PICKED]
            if "save_name" in patch and patch["save_name"] in self.saves:
                self.vars["save_name"] = patch["save_name"]
                self._save_picked = True
                self._refresh_env_indicators_unlocked()
                self._request_check_unlocked()
            self._save_prefs_unlocked()
            self._persist_simple_unlocked()
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "state": state}

    def get_rival_choices(self) -> dict[str, Any]:
        """Living AI factions, nearest to the player first.

        They come from the open campaign, or from the last one the launcher read while Attila is closed.
        """
        with self._lock:
            if self.attila_running and not self.choices_live_scanned:
                return {
                    "ok": False, "needs_scan": self.phase == "idle", "checking": self.phase == "checking",
                    "error": "Load your campaign in Attila first. Then its factions can be shown here.",
                }
            state = profiles.cached_state()
            keys = profiles.select_ai_factions(state, profiles.MAX_FACTIONS, "nearest") if state else []
            if not keys:
                return {"ok": False, "error": "Open Attila and load your campaign first. Then its factions can be shown here."}
            picked = set(self.prefs["picked"] or self._remembered_rivals_unlocked())
            player = state.get("player_faction")
            return {
                "ok": True, "max": MAX_PICKED,
                "note": "" if self.choices_live_scanned else (
                    "These are the factions of the last campaign that was open"
                    + (f" ({self._faction_name(player)})" if player else "")
                    + ". Any that are not in your save are skipped."
                ),
                "items": [{"key": key, "name": self._faction_name(key), "picked": key in picked} for key in keys],
            }

    # ---- Rivals remembered per campaign ----

    def _remembered_rivals_unlocked(self) -> list[str]:
        if not self.scanned_player:
            return []
        return list(self.prefs["last_rivals"].get(profiles.campaign_key(self.scanned_campaign, self.scanned_player)) or [])

    def _rivals_chosen_unlocked(self, record: dict[str, Any]) -> None:
        keys = [key for key in record.get("factions") or [] if isinstance(key, str)]
        if not keys:
            return
        if not set(keys) & set(self.prefs["picked"]):  # hand-picked ones must not come back as automatic rivals
            campaign = profiles.campaign_key(record.get("campaign"), record.get("player"))
            last = self.prefs["last_rivals"]
            last.pop(campaign, None)
            last[campaign] = keys
            for old in list(last)[:-MAX_REMEMBERED_CAMPAIGNS]:
                del last[old]
        self.raw["watched"] = keys
        self.raw["factions"] = {key: {"inherit_global": True} for key in keys}
        self._save_prefs_unlocked()
        self._persist_simple_unlocked()

    # ---- Actions ----

    def simple_start(self) -> dict[str, Any]:
        """Attach when Attila is open, otherwise launch it with the chosen save."""
        with self._lock:
            self._refresh_env_indicators_unlocked()
            self._persist_simple_unlocked()
            running = self.attila_running
        return self.setup_action("attach" if running else "start")

    def refresh_all(self) -> dict[str, Any]:
        """Re-read everything that can change outside the launcher: game, mods, saves, bridge and AI apps.

        In Simple mode an open campaign is scanned too, once the check is done.
        """
        with self._lock:
            if self.phase == "idle":
                self._refresh_saves_unlocked()
                self._refresh_env_indicators_unlocked()
                self._default_save_unlocked()
                self._request_check_unlocked(force=True)
            if self.phase in ("idle", "checking"):  # at startup the first check may already be running
                self._scan_after_check = self._simple() and self.attila_running
            self._set_status_unlocked("")
        self.refresh_models()
        with self._lock:
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "state": state}

    def _run_pending_scan(self) -> None:
        with self._lock:
            due = (
                self._scan_after_check and self.phase == "idle" and not self.closing
                and self._check_timer is None and self.attila_running
            )
            if due or not self.attila_running:
                self._scan_after_check = False
        if due:
            threading.Thread(target=self.setup_action, args=("scan",), name="simple-scan", daemon=True).start()

    # ---- What the page shows ----

    def _simple_state_unlocked(self) -> dict[str, Any]:
        refreshing = self._models_refreshing or self.phase == "checking" or self._check_timer is not None
        agent = str(self.vars["agent"])
        root = str(self.vars["game_root"]).strip()
        game_found = bool(root) and (Path(root) / "Attila.exe").is_file()
        checks_current = bool(self.raw and self.checked_profile == self._check_signature_unlocked())
        failed = [c for c in self.checks if not c.get("ok")] if checks_current else []
        needs_setup = any(c.get("label") in tk_app.BRIDGE_CHECKS for c in failed)
        installing = self.setup_request == "install"
        problem = next((c for c in failed if c.get("label") not in tk_app.BRIDGE_CHECKS), None)
        ai_ready, ai_name = self._ai_ready(agent), AI_NAMES[agent][0]
        any_ai = any(self._ai_ready(key) for key in profiles.AGENTS)

        def row(key: str, tone: str, text: str) -> dict[str, str]:
            return {"id": key, "tone": tone, "text": text}

        rows = [
            row("game", "good", "Attila is installed") if game_found
            else row("game", "warning", "Attila was not found on this PC"),
        ]
        if game_found:
            if installing:
                rows.append(row("setup", "busy", "Connecting the AI to the game…"))
            elif needs_setup:
                rows.append(row("setup", "warning", "One-time setup needed"))
            elif checks_current and not self.check_error:
                rows.append(row("setup", "good", "The AI is connected to the game"))
            else:
                rows.append(row("setup", "busy" if refreshing else "neutral", "Checking the connection to the game…"))
        if ai_ready:
            rows.append(row("ai", "good", f"{ai_name} is ready"))
        elif self._models_refreshing:
            rows.append(row("ai", "busy", "Looking for AI apps on this PC…"))
        else:
            rows.append(row("ai", "warning", f"{ai_name} is not answering" if any_ai else "No AI app was found on this PC"))
        if self.attila_running and self.choices_live_scanned and self.scanned_player:
            turn = f", turn {self.scanned_turn}" if self.scanned_turn is not None else ""
            rows.append(row("campaign", "good", f"Your campaign is open: {self._faction_name(self.scanned_player)}{turn}"))
        elif self.attila_running:
            rows.append(row("campaign", "good", "Attila is open. Load your campaign before you start"))
        else:
            rows.append(row("campaign", "neutral", "Attila is closed"))

        def step(label: str, action: str | None, hint: str = "") -> dict[str, Any]:
            return {"label": label, "action": action, "hint": hint}

        if not game_found:
            primary = step("Find Attila", "find_game", "Choose the folder that contains Attila.exe.")
        elif installing:
            primary = step("Setting up…", None, "This takes a few seconds.")
        elif needs_setup and self.attila_running:
            primary = step("Set up", None, "Close Attila first, then press Refresh. The setup is usually needed only once.")
        elif needs_setup:
            primary = step("Set up", "install", "Adds the files that connect the AI to Attila, including the TWASE script extender. Usually needed only once.")
        elif not ai_ready and not self._models_refreshing:
            primary = step(
                "Start", None,
                NO_AI_HELP if not any_ai and not self.prefs["ai"]
                else "Start the Ollama app and download a model, then press Refresh." if agent == "ollama"
                else "Start the Player2 app and sign in, then press Refresh. Or choose another AI above." if agent == "player2"
                else f"Install {AI_NAMES[agent][1]} and sign in, then press Refresh. Or choose another AI above.",
            )
        elif problem is not None:
            primary = step("Start", None, CHECK_HELP.get(str(problem["label"]), f"{problem['label']}: {problem.get('detail') or ''}"))
        elif checks_current and self.check_error:
            primary = step("Start", None, self.check_error[:200])
        elif self.setup_request == "scan":
            primary = step("Reading your campaign…", None)
        elif not ai_ready or not checks_current or self.phase == "checking":
            primary = step("Checking…", None)
        elif self.attila_running:
            primary = step("Start", "start", "The AI takes over its factions when you end your turn.")
        elif self.vars["save_name"]:
            primary = step("Open Attila and start", "start", "Loads your save with the mods you used last time.")
        else:
            primary = step("Start", None, "Open Attila and load a campaign, then come back here.")

        return {
            "rows": rows,
            "primary": primary,
            "refreshing": refreshing,
            "ai": [
                {"id": key, "name": name, "detail": detail, "ready": self._ai_ready(key),
                 "selected": key == agent and (any_ai or bool(self.prefs["ai"]))}
                for key, (name, detail) in ((a, AI_NAMES[a]) for a in profiles.AGENTS)
            ],
            "ai_note": (
                "Plays with the model selected in the Player2 app. Uses your Player2 account credits."
                if agent == "player2" and not self.vars["model"]
                else (
                    (f"Plays with {self.vars['model']}" if self.vars["model"] else "Plays with the app's default model")
                    + (f", {self.vars['thinking']} thinking" if self.vars["thinking"] not in ("none", tk_app.CLI_DEFAULT) else "")
                    + (". Free, runs on your PC." if agent == "ollama" else ". Uses your own account and its limits.")
                )
            ) if ai_ready else "",
            "counts": list(RIVAL_COUNTS),
            "max_count": MAX_AUTO_RIVALS,
            "count": None if self.prefs["picked"] else self.prefs["count"],
            "picked": [self._faction_name(key) for key in self.prefs["picked"]],
            "styles": [{"id": key, "name": name, "detail": detail} for key, (name, detail) in STYLE_NAMES.items()],
            "style": self.prefs["style"],
            "warning": WRONG_MODS_HELP if self.mismatch_warning and not self.attila_running else "",
            "show_save": not self.attila_running and bool(self.saves),
            "rivals": [self._faction_name(key) for key in self.active_courts],
        }
