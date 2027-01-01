"""Modern pywebview (HTML/CSS/JS) desktop launcher and F9 overlay for ATTILA LLM AI.

Reuses all backend logic, WorkerClient, profiles, model discovery, and Win32
overlay helpers from the existing launcher while rendering a modern web UI
inside a native Windows Edge WebView2 window.
"""

from __future__ import annotations

import ctypes
from datetime import datetime
import json
import os
from pathlib import Path
import queue
import sys
import threading
import time
from typing import Any, Callable

try:
    import winsound
except ImportError:  # pragma: no cover - non-Windows
    winsound = None  # type: ignore[assignment]

import app_paths
from ai_agent import doctor, model_catalog
from ai_agent.faction_ai import config
from ai_agent.faction_ai.faction_lore import get_faction_description
from game_controler.start_game_continue.launch_continue import is_attila_running

from . import app as tk_app
from . import overlay as overlay_mod
from . import profiles
from . import simple_mode
from .worker import MAX_CHAT_TEXT

BRIDGE_CHECKS = tk_app.BRIDGE_CHECKS
BUILTIN_PROFILES = tk_app.BUILTIN_PROFILES
CLI_DEFAULT = tk_app.CLI_DEFAULT
COUNCIL_WARNING = tk_app.COUNCIL_WARNING
DEFAULT_PROFILE = tk_app.DEFAULT_PROFILE
INHERIT = tk_app.INHERIT
PHASE_LABELS = tk_app.PHASE_LABELS
PRESET_HINTS = tk_app.PRESET_HINTS
PROFILE_LABELS = tk_app.PROFILE_LABELS
PROMPT_STARTER_TEMPLATE = tk_app.PROMPT_STARTER_TEMPLATE
SETTING_HELP = tk_app.SETTING_HELP

STRING_SETTING_KEYS: tuple[str, ...] = (
    "game_root",
    "save_dir",
    "save_name",
    "campaign_folder",
    "player",
    "agent",
    "model",
    "thinking",
    "imperial_mode",
    "construction",
    "auto_battle",
    "auto_diplomacy",
    "prompt",
    "strategic_plan_interval",
    "strategic_thinking",
    "max_steps",
    "plan_ahead",
    "front_agent_mode",
    "overlay_hotkey",
    "ollama_num_ctx",
)

BOOL_SETTING_KEYS: tuple[str, ...] = (
    "backup",
    "interactive",
    "allow_vanilla",
    "lock_native_diplomacy",
    "include_faction_lore",
    "directed_movement",
    "fast_policy_diplomacy",
    "strategic_plan_async",
    "debug_order_reasons",
    "debug_keep_bridge_results",
    "borderless_attila",
)


def _model_cache_file() -> Path:
    return app_paths.launcher_data_dir() / "model_cache.json"


def _web_assets_dir() -> Path:
    return app_paths.bundle_root() / "campaign_data" / "launcher" / "web"


def _app_icon_path() -> Path:
    return app_paths.bundle_root() / "campaign_data" / "launcher" / "assets" / "app_icon.ico"


def _apply_win32_dark_titlebar(hwnd: int) -> None:
    """Enable Windows 10/11 dark titlebar on a Win32 HWND when supported."""
    if os.name != "nt" or not hwnd:
        return
    try:
        dwmapi = ctypes.windll.dwmapi
        value = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (Win11 / older Win10)
            res = dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_uint(attr),
                ctypes.byref(value),
                ctypes.sizeof(value),
            )
            if res == 0:
                break
    except Exception:  # noqa: BLE001
        pass


def _flash_hwnd_non_intrusive(hwnd: int) -> None:
    """Flash the Windows taskbar icon subtly without stealing focus."""
    if os.name != "nt" or not hwnd:
        return
    try:
        user32 = ctypes.windll.user32

        class _FLASHWINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", ctypes.c_uint),
                ("hwnd", ctypes.c_void_p),
                ("dwFlags", ctypes.c_uint),
                ("uCount", ctypes.c_uint),
                ("dwTimeout", ctypes.c_uint),
            ]

        info = _FLASHWINFO(ctypes.sizeof(_FLASHWINFO), hwnd, 0x00000002 | 0x0000000C, 3, 0)
        user32.FlashWindowEx(ctypes.byref(info))
    except Exception:  # noqa: BLE001
        pass


def _format_memory_text(faction_name: str, fkey: str, mem: dict[str, Any] | None) -> str:
    """Format a faction's saved memory dict identically to the classic launcher."""
    if not mem:
        return f"No saved memory yet for {faction_name} ({fkey}).\nIt will start fresh on Turn 1."
    lines = [
        f"Faction: {faction_name} ({fkey})",
        f"Last saved turn: {mem.get('last_turn', '—')}",
        f"Current goal: {mem.get('current_goal') or '—'}",
        f"Plan notes: {mem.get('plan_notes') or '—'}",
    ]
    sp = mem.get("strategic_plan")
    if isinstance(sp, dict) and sp:
        lines.append("")
        lines.append("=== Strategic Plan ===")
        lines.append(f"Focus: {sp.get('focus') or '—'}")
        for ad in sp.get("army_directives") or []:
            if isinstance(ad, dict):
                tgt = f" -> {ad['target_region_key']}" if ad.get("target_region_key") else ""
                lnk = f" (link:{ad['link_with_cqis']})" if ad.get("link_with_cqis") else ""
                lines.append(
                    f"Army cqi:{ad.get('cqi')} [{ad.get('role')}{tgt}{lnk}]: {ad.get('plan') or ''}".rstrip(": ")
                )
        for dm in sp.get("diplomacy_moves") or []:
            if isinstance(dm, dict):
                lines.append(
                    f"Diplomacy {dm.get('target_faction_key')} [{dm.get('intent')}]: {dm.get('plan') or ''}".rstrip(
                        ": "
                    )
                )
        for rf in sp.get("region_focus") or []:
            if isinstance(rf, dict):
                lines.append(
                    f"Region {rf.get('region_key')} [{rf.get('priority')}]: {rf.get('plan') or ''}".rstrip(": ")
                )
        if sp.get("priorities"):
            lines.append("Priorities: " + "; ".join(str(x) for x in sp["priorities"]))
    lessons = mem.get("lessons") or []
    if lessons:
        lines.append("")
        lines.append("=== Learned Lessons ===")
        for item in lessons:
            lines.append(f"- {item}")
    history = (mem.get("turn_history") or [])[-8:]
    if history:
        lines.append("")
        lines.append("=== Recent Turn Notes ===")
        for h in history:
            if isinstance(h, dict):
                lines.append(f"T{h.get('turn', '?')}: {h.get('note') or h.get('summary') or ''}")
            else:
                lines.append(f"- {h}")
    return "\n".join(lines)


class WebLauncherController(simple_mode.SimpleModeMixin):
    """Stateful launcher controller decoupled from pywebview for direct unit testing."""

    def __init__(
        self,
        *,
        auto_poll: bool = True,
        client: tk_app.WorkerClient | None = None,
        on_state_change: Callable[[], None] | None = None,
        on_toggle_overlay: Callable[[], None] | None = None,
        on_hide_overlay: Callable[[], None] | None = None,
        on_flash_window: Callable[[], None] | None = None,
        browse_folder_fn: Callable[[str], str | None] | None = None,
        on_shutdown_complete: Callable[[], None] | None = None,
        ui_mode: str = "advanced",
    ) -> None:
        self.ui_mode = "advanced"
        self._lock = threading.RLock()
        self.auto_poll = auto_poll
        self.client = client if client is not None else tk_app.WorkerClient()
        self._on_state_change = on_state_change
        self._on_toggle_overlay = on_toggle_overlay
        self._on_hide_overlay = on_hide_overlay
        self._on_flash_window = on_flash_window
        self._browse_folder_fn = browse_folder_fn
        self._on_shutdown_complete = on_shutdown_complete

        self.phase = "idle"
        self.closing = False
        self.active_tab = "play"
        self.overlay_visible = False
        self.prompt_dirty = False
        self.selected_faction: str | None = None

        self.raw: dict[str, Any] = {}
        self.saved_snapshot: str = ""
        self.vars: dict[str, Any] = {
            **{k: "" for k in STRING_SETTING_KEYS},
            **{k: False for k in BOOL_SETTING_KEYS},
        }
        self.profile_labels: dict[str, str] = {}
        self.profile_name = ""
        self.profile_display = ""
        self.profile_hint = ""
        self.status = ""
        self.status_tone = "muted"
        self.choice_status = (
            "Tip: Open Attila (any mod!) and click 'Scan Running Game' to load its exact faction list."
        )
        self.readiness = "Checking setup…"
        self.readiness_tone = "neutral"
        self.settings_detail = ""
        self.attila_running = False
        self.active_mod_info: dict[str, Any] = {
            "mod_family": "custom",
            "is_vanilla": False,
            "packs": [],
            "summary": "—",
        }
        self.mismatch_warning = ""
        self._env_poll_inflight = False

        self.choices = profiles.cached_factions()
        self.choices_live_scanned = False
        self.scanned_player: str | None = None
        self.scanned_campaign: str | None = None
        self.faction_names = profiles.cached_faction_names()
        self.faction_labels: dict[str, str] = {}
        self.saves: list[str] = []
        self.current_save_dir = ""

        self.model_catalog: dict[str, Any] = model_catalog.load_cache(_model_cache_file())
        tk_app.rebuild_ai_levels(self.model_catalog)
        self.model_status = self._model_status_text()
        self._models_refreshing = False
        self.doctor_report: dict[str, Any] | None = None
        self._doctor_running = False

        self.active_courts: list[str] = []
        self.histories: dict[str, list[dict[str, Any]]] = {}
        self.unread: dict[str, int] = {}
        self.awaiting_reply: set[str] = set()
        self.dead_courts: set[str] = set()
        self.chat_sound_enabled = True
        self.pending_message: str | None = None
        self._chat_sent_seq = 0
        self.chat_poll_index = 0
        self.court = ""
        self._overlay_notice = ""
        self._overlay_notice_until = 0.0

        self.turn_display = "Turn —"
        self.turn_faction: str | None = None
        self.thinking_faction: str | None = None
        self.popup_waiting = False
        self.ai_pause = ""  # shown while Attila plays for an AI app that is unavailable
        self._ai_pauses: dict[str, str] = {}
        self.session_error = False
        self.show_technical = False
        self.feed_events: list[dict[str, Any]] = []
        self._feed_seq = 0

        self.setup_request: str | None = None
        self.check_profile: str | None = None
        self.checked_profile: str | None = None
        self.checks: list[dict[str, Any]] = []
        self.check_error = ""
        self._check_timer: threading.Timer | None = None
        self._state_version = 0

        self._hotkey_event = threading.Event()
        self.hotkey = overlay_mod.GlobalHotkey(self._hotkey_event.set)

        self._refresh_profile_names()
        try:
            self._load_profile_unlocked(DEFAULT_PROFILE)
        except (OSError, ValueError, TypeError) as exc:
            self._fill_profile_unlocked(profiles.builtin_profile())
            self._set_status_unlocked(str(exc), tone="error")
        self._refresh_env_indicators_unlocked()
        self._init_simple(ui_mode)

    # ---- Notifications & Versioning ----

    def _notify_change(self) -> None:
        with self._lock:
            self._state_version += 1
        cb = self._on_state_change
        if cb is not None:
            try:
                cb()
            except Exception:  # noqa: BLE001
                pass

    def state_version(self) -> int:
        with self._lock:
            return self._state_version

    # ---- Model discovery ----

    def _model_status_text(self) -> str:
        providers = (self.model_catalog or {}).get("providers") or {}
        if not providers:
            return "Models: not loaded yet. Click Refresh models."
        parts = []
        for agent in profiles.AGENTS:
            info = providers.get(agent) or {}
            count = len(info.get("models") or [])
            if info.get("ok"):
                parts.append(f"{agent}: {count}")
            elif count:
                parts.append(f"{agent}: {count} (cached, check failed)")
            else:
                parts.append(f"{agent}: unavailable")
        return "Models · " + " · ".join(parts)

    def _model_errors(self) -> str:
        providers = (self.model_catalog or {}).get("providers") or {}
        return "\n".join(f"{a}: {i.get('error')}" for a, i in providers.items() if i and i.get("error"))

    def refresh_models(self) -> dict[str, Any]:
        with self._lock:
            if self._models_refreshing:
                return {"ok": True, "already_running": True}
            self._models_refreshing = True
            self.model_status = "Models · checking " + ", ".join(profiles.AGENTS) + "…"
        self._notify_change()

        def work() -> None:
            fresh = model_catalog.discover_all()
            with self._lock:
                if self.closing:
                    self._models_refreshing = False
                    return
                self.model_catalog = model_catalog.merge_catalog(self.model_catalog, fresh)
                try:
                    model_catalog.save_cache(_model_cache_file(), self.model_catalog)
                except OSError:
                    pass
                tk_app.rebuild_ai_levels(self.model_catalog)
                # Auto-select the first installed Ollama model when Ollama was picked before models loaded.
                if self.vars.get("agent") == "ollama" and not str(self.vars.get("model") or "").strip():
                    first_ol = self._first_model("ollama")
                    if first_ol:
                        self.vars["model"] = first_ol
                        efforts = model_catalog.efforts_for(self.model_catalog, "ollama", first_ol)
                        self.vars["thinking"] = "none" if "none" in efforts else CLI_DEFAULT
                self.model_status = self._model_status_text()
                self._models_refreshing = False
                if self._simple() and self.phase in ("idle", "checking"):
                    self._sync_simple_ai_unlocked()
            self._notify_change()

        threading.Thread(target=work, name="refresh-models", daemon=True).start()
        return {"ok": True}

    def run_doctor(self, refresh_models: bool = True) -> dict[str, Any]:
        """Run one-click AI + game/bridge diagnostics in the background (uses zero model quota)."""
        with self._lock:
            if self._doctor_running:
                return {"ok": True, "already_running": True}
            self._doctor_running = True
            if refresh_models:
                self._models_refreshing = True
                self.model_status = "Models · checking " + ", ".join(profiles.AGENTS) + "…"
            checks_snapshot = (
                list(self.checks)
                if bool(self.raw and self.checked_profile == self._check_signature_unlocked())
                else []
            )
            cached_catalog = self.model_catalog
        self._notify_change()

        def work() -> None:
            fresh_catalog = cached_catalog
            if refresh_models:
                fresh = model_catalog.discover_all()
                with self._lock:
                    if not self.closing:
                        self.model_catalog = model_catalog.merge_catalog(self.model_catalog, fresh)
                        try:
                            model_catalog.save_cache(_model_cache_file(), self.model_catalog)
                        except OSError:
                            pass
                        tk_app.rebuild_ai_levels(self.model_catalog)
                        self.model_status = self._model_status_text()
                        if self._simple() and self.phase in ("idle", "checking"):
                            self._sync_simple_ai_unlocked()
                        fresh_catalog = self.model_catalog
            report = doctor.run_doctor(
                catalog=fresh_catalog,
                preflight_checks=checks_snapshot,
            )
            with self._lock:
                self._doctor_running = False
                if refresh_models:
                    self._models_refreshing = False
                if self.closing:
                    return
                self.doctor_report = report
            self._notify_change()

        threading.Thread(target=work, name="run-doctor", daemon=True).start()
        return {"ok": True}

    def _doctor_state_unlocked(self, current_checks: bool) -> dict[str, Any] | None:
        if self.doctor_report is None:
            return None
        report = dict(self.doctor_report)
        game_checks = doctor.diagnose_preflight_checks(list(self.checks) if current_checks else [])
        report["game_checks"] = game_checks
        ready_ai = int(report.get("ready_ai_count") or 0)
        total_ai = int(report.get("total_ai_count") or len(doctor.AGENTS))
        failed_game = [item for item in game_checks if item["status"] != "ok"]
        bridge_failed = any(item.get("action") == "install_bridge" for item in failed_game)
        if ready_ai == 0:
            report["ok"] = False
            report["headline"] = "No AI app is ready yet — set up at least one provider below."
            report["headline_tone"] = "error"
        elif failed_game:
            report["ok"] = False
            if bridge_failed:
                report["headline"] = f"{ready_ai} of {total_ai} AI apps ready · Game bridge needs installation."
            else:
                report["headline"] = f"{ready_ai} of {total_ai} AI apps ready · {len(failed_game)} game check(s) need attention."
            report["headline_tone"] = "warn"
        else:
            report["ok"] = True
            report["headline"] = f"All systems ready · {ready_ai} of {total_ai} AI apps available."
            report["headline_tone"] = "good"
        return report

    def _first_model(self, agent: str) -> str | None:
        names = [m["model"] for m in model_catalog.models_for(self.model_catalog, agent) if m.get("model")]
        return names[0] if names else None

    # ---- Status & Helpers ----

    def _set_status_unlocked(self, message: str, *, tone: str = "muted") -> None:
        self.status = message
        self.status_tone = tone

    def _faction_name(self, key: str) -> str:
        return self.faction_names.get(key) or profiles.faction_name(key)

    def _faction_label(self, key: str) -> str:
        return f"{self._faction_name(key)} ({key})"

    def _court_open(self, key: str) -> bool:
        return key in self.active_courts and key not in self.dead_courts

    def _court_label(self, key: str) -> str:
        name = self._faction_name(key)
        return f"{name} († eliminated)" if key in self.dead_courts else name

    def _chat_visible(self) -> bool:
        return self.active_tab == "chat" or self.overlay_visible

    def _overlay_hotkey_label(self) -> str:
        return str(self.vars.get("overlay_hotkey") or "Off")

    def _sync_overlay_hotkey_unlocked(self) -> None:
        if self.closing or not self.auto_poll:
            return
        spec = self._overlay_hotkey_label()
        try:
            ok = self.hotkey.start(spec)
        except ValueError:
            ok = False
        if not ok and spec != "Off":
            self._set_status_unlocked(
                f"Overlay hotkey '{spec}' is in use by another app — pick another in Settings.",
                tone="warn",
            )

    @staticmethod
    def _prompt_options(current: str = "") -> list[dict[str, str]]:
        mapping = tk_app.Launcher._prompt_options(current)
        return [{"label": label, "filename": fn} for label, fn in mapping.items()]

    # ---- Profile Management ----

    def _refresh_profile_names(self) -> None:
        saved = {path.stem for path in (profiles.DATA_DIR / "profiles").glob("*.json")}
        labels = dict(PROFILE_LABELS)
        for name in sorted(saved - labels.keys()):
            label = tk_app._title(name)
            labels[name] = f"{label} ({name})" if label in labels.values() else label
        self.profile_labels = labels

    def _profile_unlocked(self) -> dict[str, Any]:
        values = dict(self.vars)
        ai = {key: values.pop(key) for key in ("agent", "model", "thinking")}
        ai["model"] = None if str(ai["model"]).strip() in ("", CLI_DEFAULT) else str(ai["model"]).strip()
        ai["thinking"] = None if ai["thinking"] == CLI_DEFAULT else (str(ai["thinking"]).strip() or None)
        for key in ("player", "save_name", "prompt"):
            values[key] = str(values[key]).strip() or None
        if self._simple() and self.attila_running:
            values["save_name"] = None  # attaching needs no save, so its checks must not block
        for key in ("auto_battle", "auto_diplomacy"):
            values[key] = None if values[key] == "Off" else values[key]
        spi_raw = str(values.get("strategic_plan_interval") or "").strip()
        if spi_raw in ("", "Off", "0"):
            values["strategic_plan_interval"] = 0
        else:
            digits = "".join(ch for ch in spi_raw if ch.isdigit())
            values["strategic_plan_interval"] = int(digits) if digits else config.STRATEGIC_PLAN_INTERVAL
        st_raw = str(values.get("strategic_thinking") or "").strip()
        values["strategic_thinking"] = None if st_raw in ("", "Match faction") else st_raw
        ms_raw = str(values.get("max_steps") or "").strip()
        values["max_steps"] = int(ms_raw) if ms_raw.isdigit() else config.MAX_TURN_STEPS
        ctx_raw = str(values.get("ollama_num_ctx") or "").strip()
        values["ollama_num_ctx"] = profiles.OLLAMA_CONTEXT_CHOICES.get(
            ctx_raw, int(ctx_raw) if ctx_raw.isdigit() else config.OLLAMA_NUM_CTX
        )
        out = {**self.raw, **values, "name": self.profile_name.strip(), "ai": ai}
        return out

    def _check_signature_unlocked(self) -> str:
        return json.dumps(self._profile_unlocked(), sort_keys=True)

    def _profile_is_dirty_unlocked(self) -> bool:
        if self._simple():
            return False  # Simple saves every choice at once
        return bool(self.saved_snapshot and self._check_signature_unlocked() != self.saved_snapshot)

    def _load_profile_unlocked(self, name: str) -> None:
        if name in BUILTIN_PROFILES and not profiles.profile_path(name).is_file():
            raw = tk_app._profile_template(name)
        else:
            raw = profiles.load_profile(name)
        self._fill_profile_unlocked(raw)

    def _fill_profile_unlocked(self, raw: dict[str, Any]) -> None:
        self.raw = {**profiles.builtin_profile(raw.get("preset", "custom")), **raw}
        self.raw["watched"] = list(self.raw.get("watched") or [])
        self.raw["factions"] = dict(self.raw.get("factions") or {})
        name = self.raw["name"]
        self.profile_name = name
        self.profile_display = self.profile_labels.get(name, name)
        self.profile_hint = PRESET_HINTS.get(
            name, "Custom profile · Configure factions, prompts, and models below."
        )
        ai = self.raw["ai"]
        for key in STRING_SETTING_KEYS:
            if key in ("agent", "model", "thinking"):
                self.vars[key] = ai.get(key) or (CLI_DEFAULT if key == "thinking" else "")
            elif key == "strategic_plan_interval":
                iv = self.raw.get(key, config.STRATEGIC_PLAN_INTERVAL)
                self.vars[key] = "Off" if not iv else f"Every {int(iv)} turns"
            elif key == "strategic_thinking":
                st = self.raw.get(key, config.STRATEGIC_THINKING)
                self.vars[key] = "Match faction" if not st else str(st)
            elif key == "max_steps":
                self.vars[key] = str(self.raw.get(key, config.MAX_TURN_STEPS))
            elif key == "plan_ahead":
                self.vars[key] = str(self.raw.get(key, config.PLAN_AHEAD))
            elif key == "front_agent_mode":
                self.vars[key] = str(self.raw.get(key, config.FRONT_AGENT_MODE))
            elif key == "ollama_num_ctx":
                size = self.raw.get(key, config.OLLAMA_NUM_CTX)
                self.vars[key] = next(
                    (lbl for lbl, n in profiles.OLLAMA_CONTEXT_CHOICES.items() if n == size), str(size)
                )
            else:
                value = self.raw.get(key)
                self.vars[key] = (
                    str(value) if value is not None else ("Off" if key.startswith("auto_") else "")
                )
        for key in BOOL_SETTING_KEYS:
            self.vars[key] = bool(self.raw.get(key, False))

        watched = self.raw.get("watched") or []
        if self.selected_faction not in watched:
            self.selected_faction = watched[0] if watched else None

        self._update_choices_unlocked()
        self._refresh_saves_unlocked()
        self.saved_snapshot = self._check_signature_unlocked()
        self._ensure_valid_court_unlocked()
        self._refresh_env_indicators_unlocked()
        self._sync_overlay_hotkey_unlocked()
        self._request_check_unlocked()

    def load_profile(self, name: str) -> dict[str, Any]:
        target = str(name or "").strip()
        with self._lock:
            if self.phase != "idle":
                return {"ok": False, "error": "Stop the current session before switching profiles."}
            if target == self.profile_name:
                return {"ok": True, "state": self._build_state_unlocked()}
            try:
                self._load_profile_unlocked(target)
                self._set_status_unlocked("")
            except (OSError, ValueError, TypeError) as exc:
                self._set_status_unlocked(str(exc), tone="error")
                self._notify_change()
                return {"ok": False, "error": str(exc)}
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "state": state}

    def check_profile_exists(self, name: str) -> dict[str, Any]:
        target = str(name or "").strip()
        with self._lock:
            current_id = self.profile_name.strip()
        try:
            exists = target != current_id and profiles.profile_path(target).is_file()
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "exists": False}
        return {"ok": True, "exists": exists}

    def save_profile(
        self,
        name: str | None = None,
        save_as: bool = False,
        force_overwrite: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            self._sync_settings_unlocked()
            draft = self._profile_unlocked()
            current_id = self.profile_name.strip()
            target_id = name.strip() if name is not None else current_id
            draft["name"] = target_id
            watched = draft.get("watched") or []
            is_mk_setup = target_id == "mk1212" or (
                self.active_mod_info.get("mod_family") == "mk1212"
                and bool(watched)
                and all(str(k).startswith("mk_fact_") for k in watched)
            )
            if (save_as or target_id != current_id) and not is_mk_setup:
                draft["preset"] = "custom"
            if target_id != current_id and not force_overwrite:
                try:
                    existing = profiles.profile_path(target_id).is_file()
                except ValueError:
                    existing = False
                if existing:
                    return {
                        "ok": False,
                        "needs_overwrite": True,
                        "target_id": target_id,
                        "message": f"Profile '{target_id}' already exists. Overwrite it?",
                    }
            try:
                path = profiles.save_profile(draft)
                self._refresh_profile_names()
                self.raw = {**draft, "name": path.stem}
                self.profile_name = path.stem
                self.profile_display = self.profile_labels[path.stem]
                self.profile_hint = PRESET_HINTS.get(
                    path.stem, "Custom profile · Configure factions, prompts, and models below."
                )
                self.saved_snapshot = self._check_signature_unlocked()
                self.settings_detail = "Profile saved."
                self._set_status_unlocked(f"Saved profile '{self.profile_display}'.")
                state = self._build_state_unlocked()
            except (OSError, ValueError, TypeError) as exc:
                self._set_status_unlocked(str(exc), tone="error")
                self._notify_change()
                return {"ok": False, "error": str(exc)}
        self._notify_change()
        return {"ok": True, "state": state}

    def delete_profile(self, name: str | None = None) -> dict[str, Any]:
        with self._lock:
            if self.phase != "idle":
                return {"ok": False, "error": "Stop the current session before deleting a profile."}
            pid = (name or self.profile_name).strip()
            if pid in ("mk1212", "custom"):
                return {"ok": False, "error": f"Profile '{pid}' cannot be deleted."}
            try:
                deleted = profiles.delete_profile(pid)
            except (OSError, ValueError) as exc:
                return {"ok": False, "error": str(exc)}
            if not deleted:
                self._set_status_unlocked(
                    f"'{pid}' is a built-in template with no saved file — nothing to delete.",
                    tone="warn",
                )
                self._notify_change()
                return {"ok": False, "error": f"'{pid}' has no saved file on disk."}
            self._refresh_profile_names()
            self.saved_snapshot = ""
            try:
                self._load_profile_unlocked(DEFAULT_PROFILE)
            except (OSError, ValueError, TypeError):
                self._apply_profile_unlocked(tk_app._profile_template(DEFAULT_PROFILE))
            self._set_status_unlocked(f"Deleted profile '{pid}'.")
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "state": state}

    # ---- Settings & Environment ----

    def _sync_settings_unlocked(self) -> None:
        if self.vars["save_dir"] != self.current_save_dir:
            self._refresh_saves_unlocked()
        self._sync_overlay_hotkey_unlocked()

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, dict):
            return {"ok": False, "error": "Invalid settings payload."}
        with self._lock:
            prev_agent = self.vars["agent"]
            prev_save_dir = self.vars["save_dir"]
            prev_game_root = self.vars["game_root"]
            prev_lore = self.vars["include_faction_lore"]
            prev_hotkey = self.vars["overlay_hotkey"]
            quick_pick = patch.get("_quick_pick")

            if isinstance(quick_pick, str) and quick_pick in tk_app.AI_LEVELS:
                ag, mod, thk = tk_app.AI_LEVELS[quick_pick]
                self.vars["agent"] = ag
                self.vars["model"] = mod or ""
                self.vars["thinking"] = thk or CLI_DEFAULT
            else:
                for key, val in patch.items():
                    if key in STRING_SETTING_KEYS:
                        self.vars[key] = "" if val is None else str(val)
                    elif key in BOOL_SETTING_KEYS:
                        self.vars[key] = bool(val)

                # Mirror provider change logic from app.py (_change_provider + _bind_model_pickers)
                if "agent" in patch and self.vars["agent"] != prev_agent:
                    agent = self.vars["agent"]
                    first = self._first_model(agent) if agent == "ollama" else None
                    self.vars["model"] = first or ""
                    efforts = model_catalog.efforts_for(self.model_catalog, agent, first) if first else []
                    self.vars["thinking"] = "none" if "none" in efforts else CLI_DEFAULT
                elif "model" in patch:
                    agent = self.vars["agent"]
                    cur_model = None if self.vars["model"].strip() in ("", CLI_DEFAULT) else self.vars["model"].strip()
                    efforts = model_catalog.efforts_for(self.model_catalog, agent, cur_model)
                    if len(efforts) == 1:
                        self.vars["thinking"] = efforts[0]
                    elif cur_model and efforts and self.vars["thinking"] not in (CLI_DEFAULT, *efforts):
                        self.vars["thinking"] = CLI_DEFAULT

            if self.vars["save_dir"] != prev_save_dir:
                self._refresh_saves_unlocked()
            if self.vars["game_root"] != prev_game_root or "save_name" in patch:
                self._refresh_env_indicators_unlocked()
            if self.vars["overlay_hotkey"] != prev_hotkey:
                self._sync_overlay_hotkey_unlocked()
            if "include_faction_lore" in patch and self.vars["include_faction_lore"] != prev_lore and len(patch) == 1:
                lbl = "enabled" if self.vars["include_faction_lore"] else "disabled"
                self._set_status_unlocked(f"Faction lore & ruler profile injection {lbl}.")
            if self._simple():
                self._default_save_unlocked()
                self._persist_simple_unlocked()
            self._request_check_unlocked()
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "state": state}

    def browse_folder(self, key: str) -> dict[str, Any]:
        if key not in ("game_root", "save_dir"):
            return {"ok": False, "error": "Unsupported folder key."}
        with self._lock:
            initial = str(self.vars.get(key) or "")
        if self._browse_folder_fn is None:
            return {"ok": False, "error": "Folder dialog unavailable."}
        selected = self._browse_folder_fn(initial)
        if not selected:
            return {"ok": True, "cancelled": True}
        return self.update_settings({key: selected})

    def enable_vanilla_quick(self) -> dict[str, Any]:
        with self._lock:
            self.vars["allow_vanilla"] = True
            self._request_check_unlocked(force=True)
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "state": state}

    def refresh_saves_and_check(self) -> dict[str, Any]:
        with self._lock:
            self._refresh_saves_unlocked()
            self._refresh_env_indicators_unlocked()
            self._request_check_unlocked(force=True)
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "state": state}

    def get_memory_limits(self) -> dict[str, Any]:
        defaults = profiles.default_memory_limits()
        with self._lock:
            current = {**defaults, **(self.raw.get("memory_limits") or {})}
        items = []
        for key, (_attr, low, high, label, tip) in profiles.MEMORY_LIMITS.items():
            items.append(
                {
                    "key": key,
                    "label": label,
                    "tip": tip,
                    "low": low,
                    "high": high,
                    "default": defaults[key],
                    "value": int(current[key]),
                }
            )
        return {"ok": True, "items": items}

    def apply_memory_limits(self, values: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(values, dict):
            return {"ok": False, "error": "Invalid memory limits."}
        defaults = profiles.default_memory_limits()
        chosen: dict[str, int] = {}
        for key, (_attr, low, high, label, _tip) in profiles.MEMORY_LIMITS.items():
            raw_val = values.get(key, defaults[key])
            text = str(raw_val).strip()
            if not text.isdigit() or not low <= int(text) <= high:
                return {"ok": False, "error": f"{label} must be between {low} and {high}."}
            chosen[key] = int(text)
        overrides = {k: v for k, v in chosen.items() if v != defaults[k]}
        with self._lock:
            if overrides:
                self.raw["memory_limits"] = overrides
            else:
                self.raw.pop("memory_limits", None)
            self._set_status_unlocked("Memory limits updated — save the profile to keep them.")
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "state": state}

    def _refresh_saves_unlocked(self) -> None:
        self.current_save_dir = self.vars["save_dir"]
        try:
            saves = profiles.discover_saves(Path(self.current_save_dir)) if self.current_save_dir.strip() else []
            self.saves = saves
            if self.vars["save_name"] not in saves:
                self.vars["save_name"] = ""
        except OSError as exc:
            self.saves = []
            self._set_status_unlocked(str(exc), tone="error")

    def _apply_env_indicators_unlocked(
        self, running: bool, mod_info: dict[str, Any] | None = None
    ) -> bool:
        prev_running = self.attila_running
        prev_summary = self.active_mod_info.get("summary")
        prev_warn = self.mismatch_warning
        self.attila_running = running
        if mod_info is not None:
            self.active_mod_info = mod_info
        if prev_running and not running and self.choices_live_scanned:
            self.choices_live_scanned = False
            self.scanned_player = None
            self.scanned_campaign = None
            self.choice_status = (
                "Attila closed. Open a campaign and click 'Scan Running Game' to inspect live factions."
            )
        warn = profiles.save_mod_mismatch_warning(
            self.vars["save_name"].strip() or None,
            str(self.active_mod_info.get("mod_family") or "custom"),
            self.profile_name.strip(),
        )
        self.mismatch_warning = warn if (warn and not self.attila_running) else ""
        changed = (
            prev_running != self.attila_running
            or prev_summary != self.active_mod_info.get("summary")
            or prev_warn != self.mismatch_warning
        )
        if prev_running != self.attila_running:
            if self._simple():
                if not running:  # the player may have saved a new turn
                    self._refresh_saves_unlocked()
                    self._default_save_unlocked()
                self._request_check_unlocked()
            self._recompute_readiness_unlocked()
        return changed

    def _refresh_env_indicators_unlocked(self, *, attila_running: bool | None = None) -> None:
        if attila_running is None:
            try:
                running = bool(is_attila_running())
            except Exception:  # noqa: BLE001
                running = False
        else:
            running = bool(attila_running)
        root_str = self.vars["game_root"].strip()
        mod_info = profiles.describe_active_mods(Path(root_str)) if root_str else None
        self._apply_env_indicators_unlocked(running, mod_info)

    def poll_attila_status_once(self) -> None:
        with self._lock:
            if self.closing or self.phase != "idle" or self._env_poll_inflight:
                return
            self._env_poll_inflight = True
            root_str = self.vars["game_root"].strip()
        try:
            try:
                running = bool(is_attila_running())
            except Exception:  # noqa: BLE001
                running = False
            mod_info = profiles.describe_active_mods(Path(root_str)) if root_str else None
            with self._lock:
                self._env_poll_inflight = False
                if self.closing:
                    return
                changed = self._apply_env_indicators_unlocked(running, mod_info)
            if changed:
                self._notify_change()
        except Exception:  # noqa: BLE001
            with self._lock:
                self._env_poll_inflight = False

    # ---- Faction Choices & Roster ----

    def _update_choices_unlocked(self) -> None:
        self.faction_labels = {
            self._faction_label(item["key"]): item["key"]
            for item in self.choices
            if not item.get("is_human")
        }

    def _roster_match_status_unlocked(self, key: str) -> tuple[str, str]:
        if not self.choices_live_scanned:
            return ("Not scanned", "")
        choice_map = {item["key"]: item["is_human"] for item in self.choices}
        if key not in choice_map:
            return ("✕ Not in open game", "invalid")
        if choice_map[key] is True:
            return ("✕ Human player", "invalid")
        return ("✓ In open game", "ok")

    def _invalid_roster_keys_unlocked(self) -> list[str]:
        if not self.choices_live_scanned or self.raw.get("auto_rivals"):  # automatic rivals: the list is not used
            return []
        choice_map = {item["key"]: item["is_human"] for item in self.choices}
        return [key for key in self.raw.get("watched", []) if choice_map.get(key) is not False]

    def _resolve_faction_input_unlocked(self, value: str) -> str:
        if not value:
            return ""
        if value in self.faction_labels:
            return self.faction_labels[value]
        low = value.casefold()
        for label, fkey in self.faction_labels.items():
            if label.casefold() == low or fkey.casefold() == low:
                return fkey
        name_matches = [
            fkey
            for fkey in self.faction_labels.values()
            if self._faction_name(fkey).casefold() == low or fkey.rsplit("_fact_", 1)[-1].casefold() == low
        ]
        if len(name_matches) == 1:
            return name_matches[0]
        sub_matches = [
            fkey
            for label, fkey in self.faction_labels.items()
            if low in label.casefold() or low in fkey.casefold()
        ]
        if len(sub_matches) == 1:
            return sub_matches[0]
        return value

    def set_selected_faction(self, key: str | None) -> dict[str, Any]:
        with self._lock:
            self.selected_faction = key if key in (self.raw.get("watched") or []) else None
        self._notify_change()
        return {"ok": True}

    def set_auto_rivals(self, count: Any) -> dict[str, Any]:
        """Let the AI play the `count` biggest factions near the player (0 = the profile's own list)."""
        if type(count) is not int or not 0 <= count <= profiles.MAX_FACTIONS:
            return {"ok": False, "error": "Choose how many factions the AI should play."}
        with self._lock:
            if self.phase not in ("idle", "checking"):
                return {"ok": False, "error": "Stop the AI before changing who it plays."}
            self.raw["auto_rivals"] = count
            self._ensure_valid_court_unlocked()
            self._request_check_unlocked()
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "state": state}

    def add_faction(self, raw_input: str) -> dict[str, Any]:
        value = str(raw_input or "").strip()
        with self._lock:
            if not value:
                self._set_status_unlocked("Choose a faction to add.", tone="error")
                self._notify_change()
                return {"ok": False, "error": "Choose a faction to add."}
            key = self._resolve_faction_input_unlocked(value)
            known_keys = set(self.faction_labels.values())
            if key not in known_keys:
                strict = self.choices_live_scanned
                if strict or "_fact_" not in key:
                    q = value.casefold()
                    matching = [
                        lbl
                        for lbl, fk in self.faction_labels.items()
                        if q in lbl.casefold() or q in fk.casefold()
                    ]
                    if known_keys and len(matching) > 1:
                        msg = f"'{value}' matches several factions — pick one from the list."
                    elif strict:
                        msg = f"No faction matches '{value}' in the open campaign."
                    else:
                        msg = (
                            f"No faction matches '{value}'. Type a full faction key (e.g. mk_fact_venice) "
                            "or click 'Scan Running Game' to load the campaign's factions."
                        )
                    self._set_status_unlocked(msg, tone="error")
                    self._notify_change()
                    return {"ok": False, "error": msg}
            try:
                profiles.resolve_profile({**self._profile_unlocked(), "watched": [*self.raw["watched"], key]})
            except (OSError, ValueError, TypeError) as exc:
                self._set_status_unlocked(str(exc), tone="error")
                self._notify_change()
                return {"ok": False, "error": str(exc)}
            self.raw["watched"].append(key)
            self.selected_faction = key
            self._ensure_valid_court_unlocked()
            self._request_check_unlocked()
            self._set_status_unlocked(f"Added {self._faction_name(key)} ({key}).")
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "added_key": key, "state": state}

    def remove_faction(self, key: str | None = None) -> dict[str, Any]:
        with self._lock:
            target = key or self.selected_faction
            watched = self.raw.get("watched") or []
            if not target or target not in watched:
                return {"ok": False, "error": "Select a faction in the roster first."}
            idx = watched.index(target)
            watched.remove(target)
            if watched:
                self.selected_faction = watched[min(idx, len(watched) - 1)]
            else:
                self.selected_faction = None
            self._ensure_valid_court_unlocked()
            self._request_check_unlocked()
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "state": state}

    def remove_invalid_factions(self) -> dict[str, Any]:
        with self._lock:
            invalid = set(self._invalid_roster_keys_unlocked())
            if not invalid:
                return {"ok": True, "removed": 0}
            self.raw["watched"] = [key for key in self.raw["watched"] if key not in invalid]
            if self.selected_faction in invalid:
                self.selected_faction = self.raw["watched"][0] if self.raw["watched"] else None
            self._ensure_valid_court_unlocked()
            self._request_check_unlocked()
            self._set_status_unlocked(f"Removed {len(invalid)} faction(s) not present in the open campaign.")
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "removed": len(invalid), "state": state}

    def move_faction(self, key: str | None, direction: int) -> dict[str, Any]:
        with self._lock:
            target = key or self.selected_faction
            watched = self.raw.get("watched") or []
            if not target or target not in watched:
                return {"ok": False, "error": "Select a faction in the roster first."}
            index = watched.index(target)
            new_index = index + int(direction)
            if 0 <= new_index < len(watched):
                watched[index], watched[new_index] = watched[new_index], watched[index]
                self.selected_faction = target
                self._request_check_unlocked()
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "state": state}

    def randomize_roster_prompts(self, include_custom: bool = False) -> dict[str, Any]:
        with self._lock:
            watched = list(self.raw.get("watched") or [])
            if not watched:
                self._set_status_unlocked("Add at least one faction first before randomizing prompts.", tone="warn")
                self._notify_change()
                return {"ok": False, "error": "Add at least one faction first."}
            assigned = profiles.pick_random_prompts(watched, include_custom=bool(include_custom))
            if not assigned:
                self._set_status_unlocked("No prompt files available to assign.", tone="error")
                self._notify_change()
                return {"ok": False, "error": "No prompt files available to assign."}
            factions_cfg = self.raw.setdefault("factions", {})
            for key, prompt_fn in assigned.items():
                entry = dict(factions_cfg.get(key) or {})
                entry["prompt"] = prompt_fn
                factions_cfg[key] = entry
            self._request_check_unlocked()
            self._set_status_unlocked(f"Assigned random personality prompts to {len(assigned)} faction(s).")
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "state": state}

    def get_random_factions_context(self) -> dict[str, Any]:
        state = profiles.cached_state()
        if not state or not (state.get("factions") or []):
            return {
                "ok": False,
                "error": (
                    "Open a campaign in Attila and click 'Scan Running Game' first so the launcher "
                    "can see the map and factions."
                ),
            }
        with self._lock:
            player_key = self.scanned_player or state.get("player_faction")
            player_note = f"around {self._faction_name(player_key)}" if player_key else "around the player"
            max_count = max(1, min(profiles.MAX_FACTIONS, len(self.faction_labels) or 20))
            default_count = min(5, max(1, len(self.faction_labels) or 5))
        return {
            "ok": True,
            "player_note": player_note,
            "max_count": max_count,
            "default_count": default_count,
            "modes": [
                {"value": "random_nearby", "label": "Random around player (nearby)"},
                {"value": "nearest", "label": "Nearest around player"},
                {"value": "random_world", "label": "Random across the world"},
            ],
        }

    def apply_random_factions(
        self, count: Any, mode: str, random_prompts: bool = True, replace: bool = True
    ) -> dict[str, Any]:
        state_snap = profiles.cached_state()
        if not state_snap or not (state_snap.get("factions") or []):
            return {"ok": False, "error": "No campaign snapshot available."}
        try:
            n = int(str(count).strip())
        except ValueError:
            return {"ok": False, "error": "Enter a valid number of factions."}
        mode_labels = {
            "random_nearby": "random around player (nearby)",
            "nearest": "nearest around player",
            "random_world": "random across the world",
        }
        with self._lock:
            existing = set(self.raw.get("watched") or [])
            exclude = set() if replace else existing
            try:
                picked = profiles.select_ai_factions(state_snap, n, mode, exclude=exclude)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            if not picked:
                return {"ok": False, "error": "No eligible AI factions found in the current snapshot."}
            if replace:
                self.raw["watched"] = list(picked)
            else:
                self.raw["watched"] = [*self.raw.get("watched", []), *picked]
            player_key = self.scanned_player or state_snap.get("player_faction")
            if player_key and self.vars["player"].strip() and self.vars["player"].strip() != player_key:
                self.vars["player"] = ""
            if random_prompts:
                assigned = profiles.pick_random_prompts(picked)
                factions_cfg = self.raw.setdefault("factions", {})
                for key, prompt_fn in assigned.items():
                    entry = dict(factions_cfg.get(key) or {})
                    entry["prompt"] = prompt_fn
                    factions_cfg[key] = entry
            self.selected_faction = picked[0]
            self._ensure_valid_court_unlocked()
            self._request_check_unlocked()
            self._set_status_unlocked(
                f"Selected {len(picked)} AI faction(s) ({mode_labels.get(mode, mode)})."
            )
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "state": state}

    # ---- Faction Editor ----

    def get_faction_edit_data(self, key: str) -> dict[str, Any]:
        with self._lock:
            if key not in (self.raw.get("watched") or []):
                return {"ok": False, "error": "Faction is not in the roster."}
            settings = dict(self.raw.get("factions", {}).get(key) or {})
            provider = settings.get("agent", INHERIT)
            model = (settings["model"] or CLI_DEFAULT) if "model" in settings else ""
            thinking = (settings["thinking"] or CLI_DEFAULT) if "thinking" in settings else INHERIT
            use_global = bool(settings.get("inherit_global", False))
            current = (provider, model, thinking)
            has_custom = use_global or any(field in settings for field in ("agent", "model", "thinking"))
            level = next(
                (name for name, values in tk_app.AI_LEVELS.items() if values == current),
                "Custom model…" if has_custom else "Profile default",
            )
            prompt_fn = settings.get("prompt") or ""
            options = self._prompt_options(prompt_fn)
            effective_fn = self._effective_prompt_filename_unlocked(key, prompt_fn)
            try:
                preview_content = profiles.read_prompt(effective_fn)
            except (OSError, ValueError) as exc:
                preview_content = f"(Could not read {effective_fn}: {exc})"
            return {
                "ok": True,
                "key": key,
                "name": self._faction_name(key),
                "level": level,
                "provider": provider,
                "model": model,
                "thinking": thinking,
                "use_global": use_global,
                "prompt": prompt_fn,
                "prompt_options": options,
                "effective_prompt": effective_fn,
                "preview": f"[{effective_fn}]\n\n{preview_content}",
            }

    def _effective_prompt_filename_unlocked(self, faction_key: str, chosen_filename: str) -> str:
        if chosen_filename:
            return chosen_filename
        profile_default = self.vars["prompt"].strip()
        if profile_default:
            return profile_default
        return config.default_prompt_path(faction_key).name

    def preview_faction_prompt(self, faction_key: str, prompt_filename: str) -> dict[str, Any]:
        with self._lock:
            fn = self._effective_prompt_filename_unlocked(faction_key, str(prompt_filename or ""))
        try:
            content = profiles.read_prompt(fn)
        except (OSError, ValueError) as exc:
            content = f"(Could not read {fn}: {exc})"
        return {"ok": True, "filename": fn, "preview": f"[{fn}]\n\n{content}"}

    def apply_faction_edit(self, key: str, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if key not in (self.raw.get("watched") or []):
                return {"ok": False, "error": "Faction is not in the roster."}
            selected = str(payload.get("level") or "Profile default")
            assignment: dict[str, Any] = {}
            if selected in tk_app.AI_LEVELS:
                assignment.update(zip(("agent", "model", "thinking"), tk_app.AI_LEVELS[selected]))
            elif selected == "Custom model…":
                assignment["inherit_global"] = bool(payload.get("use_global", False))
                for field, raw_val in (
                    ("agent", str(payload.get("provider") or "")),
                    ("model", str(payload.get("model") or "").strip()),
                    ("thinking", str(payload.get("thinking") or "")),
                ):
                    if raw_val and raw_val != INHERIT:
                        assignment[field] = None if raw_val == CLI_DEFAULT else raw_val
            prompt_fn = str(payload.get("prompt") or "").strip()
            if prompt_fn:
                assignment["prompt"] = prompt_fn
            draft = self._profile_unlocked()
            draft["factions"] = {**draft["factions"], key: assignment}
            try:
                profiles.resolve_profile({**draft, "watched": [key], "player": None})
            except (OSError, ValueError, TypeError) as exc:
                return {"ok": False, "error": str(exc)}
            self.raw.setdefault("factions", {})[key] = assignment
            self.selected_faction = key
            self._request_check_unlocked()
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "state": state}

    def duplicate_prompt_for_faction(self, key: str, base_filename: str, new_name: str, force_overwrite: bool = False) -> dict[str, Any]:
        try:
            base_text = profiles.read_prompt(base_filename)
        except (OSError, ValueError):
            base_text = PROMPT_STARTER_TEMPLATE
        res = self.create_prompt(new_name, base_text, force_overwrite=force_overwrite)
        if not res.get("ok"):
            return res
        created = res["filename"]
        with self._lock:
            entry = dict(self.raw.get("factions", {}).get(key) or {})
            entry["prompt"] = created
            self.raw.setdefault("factions", {})[key] = entry
            self.selected_faction = key
            self._request_check_unlocked()
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "filename": created, "state": state}

    def get_faction_lore(self, key: str) -> dict[str, Any]:
        with self._lock:
            root_str = self.vars["game_root"].strip()
            camp = self.scanned_campaign or self.vars["campaign_folder"].strip() or "main_attila"
            lore_enabled = bool(self.vars["include_faction_lore"])
            name = self._faction_name(key)
        desc = get_faction_description(
            key,
            game_root=Path(root_str) if root_str else profiles.DEFAULT_GAME_ROOT,
            campaign_folder=camp,
            max_chars=2400,
        )
        if not desc:
            return {
                "ok": False,
                "error": f"No official startpos description found for '{key}' in active packs ({camp}).",
            }
        status_note = (
            "Currently ENABLED — automatically appended with ruler profile to this faction's prompt."
            if lore_enabled
            else "Currently DISABLED — enable 'Include faction lore & ruler profile' to inject automatically."
        )
        return {
            "ok": True,
            "title": f"{name} ({key})",
            "status_note": status_note,
            "description": desc,
        }

    # ---- Prompt Library ----

    def read_prompt(self, filename: str) -> dict[str, Any]:
        try:
            text = profiles.read_prompt(filename).replace("\r\n", "\n")
        except (OSError, ValueError) as exc:
            with self._lock:
                self._set_status_unlocked(str(exc), tone="error")
            self._notify_change()
            return {"ok": False, "error": str(exc)}
        kind = (
            "Protected Built-In Prompt"
            if filename in profiles.PROTECTED_PROMPTS
            else (
                "Universal Prompt"
                if filename.startswith("archetype_")
                else "Custom / Campaign Prompt"
            )
        )
        return {
            "ok": True,
            "filename": filename,
            "title": tk_app._personality(filename),
            "kind": kind,
            "protected": filename in profiles.PROTECTED_PROMPTS,
            "content": text,
        }

    def save_prompt(self, filename: str, content: str) -> dict[str, Any]:
        try:
            path = profiles.save_prompt(filename, content)
            saved_text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}
        with self._lock:
            self.prompt_dirty = False
            self._set_status_unlocked(f"Saved prompt '{path.name}'.")
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "filename": path.name, "content": saved_text, "state": state}

    def create_prompt(
        self,
        name: str,
        initial_text: str | None = None,
        force_overwrite: bool = False,
    ) -> dict[str, Any]:
        raw_name = str(name or "").strip()
        if not raw_name:
            return {"ok": False, "error": "Enter a prompt filename."}
        try:
            filename = profiles.sanitize_prompt_filename(raw_name)
            if (profiles.PROMPT_DIR / filename).exists() and not force_overwrite:
                return {
                    "ok": False,
                    "needs_overwrite": True,
                    "filename": filename,
                    "message": f"'{filename}' already exists. Overwrite?",
                }
            profiles.save_prompt(
                filename, initial_text if initial_text is not None else PROMPT_STARTER_TEMPLATE
            )
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}
        with self._lock:
            self.prompt_dirty = False
            self._set_status_unlocked(f"Created prompt '{filename}'.")
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "filename": filename, "state": state}

    def get_prompt_delete_info(self, filename: str) -> dict[str, Any]:
        with self._lock:
            if self.phase != "idle":
                return {"ok": False, "error": "Stop ATTILA LLM AI before deleting prompt files."}
            if filename in profiles.PROTECTED_PROMPTS:
                return {"ok": False, "error": f"'{filename}' is a built-in prompt and cannot be deleted."}
            referenced = [
                key
                for key, fcfg in (self.raw.get("factions") or {}).items()
                if isinstance(fcfg, dict) and fcfg.get("prompt") == filename
            ]
            default_ref = self.vars["prompt"].strip() == filename
            current_id = self.profile_name.strip()
            other_profiles = profiles.profiles_referencing_prompt(filename, exclude=current_id)
            other_note = (
                f"\n\nIt is also used by saved profile(s): {', '.join(other_profiles)}. "
                "They will be switched to Default so they still open."
                if other_profiles
                else ""
            )
            warn_extra = other_note
            if referenced or default_ref:
                names = ", ".join(self._faction_name(k) for k in referenced)
                parts = []
                if names:
                    parts.append(f"assigned to {names}")
                if default_ref:
                    parts.append("set as this profile's default prompt")
                warn_extra = (
                    "\n\nIt is currently "
                    + " and ".join(parts)
                    + ". Those slots will revert to Default."
                    + other_note
                )
        return {"ok": True, "message": f"Permanently delete '{filename}'?{warn_extra}"}

    def delete_prompt(self, filename: str) -> dict[str, Any]:
        with self._lock:
            if self.phase != "idle":
                return {"ok": False, "error": "Stop ATTILA LLM AI before deleting prompt files."}
            if filename in profiles.PROTECTED_PROMPTS:
                return {"ok": False, "error": f"'{filename}' is a built-in prompt and cannot be deleted."}
            referenced = [
                key
                for key, fcfg in (self.raw.get("factions") or {}).items()
                if isinstance(fcfg, dict) and fcfg.get("prompt") == filename
            ]
            default_ref = self.vars["prompt"].strip() == filename
            try:
                profiles.delete_prompt(filename)
                profiles.remove_prompt_references(filename)
            except (OSError, ValueError) as exc:
                return {"ok": False, "error": str(exc)}
            for key in referenced:
                self.raw["factions"][key].pop("prompt", None)
            if default_ref:
                self.vars["prompt"] = ""
            self.prompt_dirty = False
            self._request_check_unlocked(force=True)
            self._set_status_unlocked(f"Deleted prompt '{filename}'.")
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "state": state}

    def assign_prompt_to_faction(self, filename: str, faction_key: str | None = None) -> dict[str, Any]:
        with self._lock:
            selected = faction_key or self.selected_faction
            watched = self.raw.get("watched") or []
            if not selected or selected not in watched:
                if len(watched) == 1:
                    selected = watched[0]
                else:
                    return {
                        "ok": False,
                        "error": "Select a faction in the Play tab's roster first, then click Assign.",
                    }
            entry = dict(self.raw.get("factions", {}).get(selected) or {})
            entry["prompt"] = filename
            self.raw.setdefault("factions", {})[selected] = entry
            self.selected_faction = selected
            self._request_check_unlocked()
            self._set_status_unlocked(f"Assigned '{filename}' to {self._faction_name(selected)}.")
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "state": state}

    def set_prompt_dirty(self, dirty: bool) -> dict[str, Any]:
        with self._lock:
            self.prompt_dirty = bool(dirty)
        return {"ok": True}

    # ---- AI Memory Viewer & Reset ----

    def get_memory_overview(self) -> dict[str, Any]:
        with self._lock:
            profile_id = self.profile_name.strip()
            profile_display = self.profile_display
            watched = profiles.memory_factions(self.raw, profile_id, self.active_courts) if profile_id else []
            selected = self.selected_faction if self.selected_faction in watched else (watched[0] if watched else "")
            can_reset = self.phase == "idle"
            if not profile_id or not watched:
                reason = (
                    "No AI memory yet. The AI factions are chosen when your campaign opens."
                    if self.raw.get("auto_rivals") else "Add at least one watched faction first."
                )
                self._set_status_unlocked(reason)
                self._notify_change()
                return {"ok": False, "error": reason}
            items = []
            for k in watched:
                mem = profiles.read_faction_memory(profile_id, k)
                tag = f"Turn {mem.get('last_turn', '?')}" if mem else "Fresh"
                items.append(
                    {
                        "key": k,
                        "label": f"{self._faction_name(k)} · {tag} ({k})",
                        "text": _format_memory_text(self._faction_name(k), k, mem),
                    }
                )
        return {
            "ok": True,
            "profile_display": profile_display,
            "selected_key": selected,
            "can_reset": can_reset,
            "items": items,
        }

    def reset_faction_memory(self, faction_key: str | None = None) -> dict[str, Any]:
        with self._lock:
            if self.phase != "idle":
                return {"ok": False, "error": "Stop AI to reset memory."}
            profile_id = self.profile_name.strip()
            removed = profiles.reset_faction_memory(profile_id, faction_key)
            if faction_key:
                msg = (
                    f"Cleared memory for {self._faction_name(faction_key)}."
                    if removed
                    else "No memory file to clear."
                )
            else:
                msg = f"Reset {removed} memory file(s) for {self.profile_display}."
            self._set_status_unlocked(msg)
        self._notify_change()
        return self.get_memory_overview()

    # ---- Preflight & Setup Actions ----

    def _cancel_check_unlocked(self) -> None:
        if self._check_timer is not None:
            self._check_timer.cancel()
            self._check_timer = None

    def _request_check_unlocked(self, *, force: bool = False) -> None:
        self._cancel_check_unlocked()
        if self.closing or not self.auto_poll:
            self._recompute_readiness_unlocked()
            return
        if force:
            self.checked_profile = None
        if self.phase == "idle" and self.checked_profile != self._check_signature_unlocked():
            timer = threading.Timer(0.35, self._automatic_check)
            timer.daemon = True
            self._check_timer = timer
            timer.start()
        self._recompute_readiness_unlocked()

    def _automatic_check(self) -> None:
        with self._lock:
            self._check_timer = None
            if self.phase != "idle" or self.closing:
                return
        self.setup_action("check")

    def _recompute_readiness_unlocked(self) -> tuple[bool, bool]:
        checking = self._check_timer is not None or self.setup_request in ("check", "install", "uninstall")
        failed = [check for check in self.checks if not check.get("ok")]
        current = bool(self.raw and self.checked_profile == self._check_signature_unlocked())
        bridge_missing = bool(current and any(check.get("label") in BRIDGE_CHECKS for check in failed))
        empty_mod_fail = bool(
            current
            and self.raw.get("preset") != "mk1212"
            and any(check.get("label") == "Active mod list" for check in failed)
            and self.active_mod_info.get("is_vanilla")
            and not self.vars["allow_vanilla"]
        )
        if checking:
            label, tone = "Checking setup…", "busy"
        elif not current:
            label, tone = "Setup not checked", "neutral"
        elif bridge_missing:
            label, tone = "Bridge needs install", "warning"
        elif failed:
            label, tone = f"Fix needed: {failed[0]['label']}", "warning"
        elif self.check_error:
            label, tone = f"Check error: {self.check_error[:48]}", "warning"
        elif self.attila_running:
            label, tone = "Ready to attach (Attila open)", "good"
        elif not self.vars["save_name"]:
            label, tone = "Pick a save (or open Attila to attach)", "neutral"
        else:
            label, tone = "Ready to launch", "good"
        self.readiness = label
        self.readiness_tone = tone
        if self.setup_request == "install":
            self.settings_detail = "Installing bridge…"
        elif self.setup_request == "uninstall":
            self.settings_detail = "Removing bridge…"
        else:
            self.settings_detail = label
        show_fix = bridge_missing and self.phase == "idle" and not checking
        show_vanilla = empty_mod_fail and self.phase == "idle" and not checking
        return show_fix, show_vanilla

    def get_bridge_confirm_info(self, action: str) -> dict[str, Any]:
        with self._lock:
            # Cancel any pending 350ms auto-check from Settings text edits so it doesn't
            # start and block Install/Uninstall while the user reads the confirmation dialog.
            self._cancel_check_unlocked()
            profile = self._profile_unlocked()
        try:
            raw_root = str(profile.get("game_root") or "").strip()
            if not raw_root:
                raise ValueError("Choose your Total War: ATTILA folder in Settings first.")
            bridge_root = Path(raw_root).expanduser().resolve()
        except (OSError, ValueError, TypeError) as exc:
            return {"ok": False, "error": str(exc)}
        if action == "install":
            return {
                "ok": True,
                "title": "Install bridge",
                "message": (
                    f"Install/sync the reader, writer and writer DLL for all detected campaigns "
                    f"(vanilla, DLCs, and active mods) under\n{bridge_root}? Attila must be closed."
                ),
            }
        return {
            "ok": True,
            "title": "Uninstall bridge",
            "message": (
                f"Remove the LLM AI bridge scripts and state_writer.dll from\n"
                f"{bridge_root}?\n(TWASE is kept so other mods keep working. Attila must be closed.)"
            ),
        }

    def setup_action(self, name: str) -> dict[str, Any]:
        with self._lock:
            if self.phase != "idle" or self.closing:
                return {"ok": False, "error": "Another session or check is currently active."}
            if name in ("start", "attach"):
                self._refresh_env_indicators_unlocked()
                if name == "start" and self.attila_running:
                    msg = "Attila is already running — click 'Attach to Running Game' instead (or close Attila first)."
                    self._set_status_unlocked(msg, tone="warn")
                    self._notify_change()
                    return {"ok": False, "error": msg}
                if name == "attach" and not self.attila_running:
                    msg = (
                        "Attila is not running — open a campaign in Attila first, "
                        "or pick a save and click 'Play (Launch Attila)'."
                    )
                    self._set_status_unlocked(msg, tone="warn")
                    self._notify_change()
                    return {"ok": False, "error": msg}
            action_profile = None
            try:
                if name == "scan":
                    self._scan_from_simple = self._simple()
                    command: dict[str, Any] = {"cmd": name, "game_root": self.vars["game_root"]}
                else:
                    self._sync_settings_unlocked()
                    profile = self._profile_unlocked()
                    action_profile = self._check_signature_unlocked()
                    if name in ("install", "uninstall"):
                        raw_root = str(profile.get("game_root") or "").strip()
                        if not raw_root:
                            raise ValueError("Choose your Total War: ATTILA folder in Settings first.")
                        Path(raw_root).expanduser().resolve()
                    else:
                        resolved = profiles.resolve_profile(profile)
                        if name == "start" and not resolved.save_name:
                            raise ValueError(
                                "Select a Save game before launching Attila (or open Attila and use Attach)."
                            )
                    command = {"cmd": name, "profile": profile}
                    if name in ("start", "attach") and self._simple():
                        command["rivals"] = {
                            **{key: self.prefs[key] for key in ("count", "style", "picked")},
                            "remembered": self.prefs["last_rivals"],
                        }
                self.client.send(command)
            except (OSError, ValueError, TypeError) as exc:
                self._set_status_unlocked(str(exc), tone="error")
                if name == "check":
                    self.checked_profile = action_profile
                    self.checks = []
                    self.check_error = str(exc)
                self._recompute_readiness_unlocked()
                self._notify_change()
                return {"ok": False, "error": str(exc)}

            self._cancel_check_unlocked()
            self.check_profile = action_profile
            self.setup_request = name
            self.phase = "starting" if name in ("start", "attach") else "checking"
            stay = self._simple()
            if name in ("start", "attach"):
                self.session_error = False
                self.turn_display = "Turn —"
                self.feed_events.clear()
                if not stay:
                    self.active_tab = "live"
            elif name == "scan":
                self.choice_status = "Reading factions from the running Attila campaign…"
            self._set_status_unlocked("")
            self._recompute_readiness_unlocked()
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "switch_tab": "live" if name in ("start", "attach") and not stay else None, "state": state}

    def control_action(self, name: str) -> dict[str, Any]:
        with self._lock:
            cmd = "resume" if name == "pause" and self.phase == "paused" else name
            pending_ctrl = getattr(self, "_pending_control", None)
            if cmd in ("pause", "resume", "recover") and pending_ctrl == (cmd, self.phase):
                return {"ok": True, "deduped": True}
            try:
                self.client.send({"cmd": cmd})
            except (OSError, ValueError) as exc:
                self._set_status_unlocked(str(exc), tone="error")
                self._notify_change()
                return {"ok": False, "error": str(exc)}
            if cmd in ("pause", "resume", "recover"):
                self._pending_control = (cmd, self.phase)
        return {"ok": True}

    # ---- Feed & Chat & Overlay ----

    def set_active_tab(self, tab: str) -> dict[str, Any]:
        if tab not in ("play", "prompts", "live", "chat"):
            return {"ok": False, "error": "Invalid tab."}
        with self._lock:
            self.active_tab = tab
            if self._chat_visible():
                self._read_court_unlocked()
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "state": state}

    def set_show_technical(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            self.show_technical = bool(enabled)
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "state": state}

    def clear_feed(self) -> dict[str, Any]:
        with self._lock:
            self.feed_events.clear()
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "state": state}

    def set_chat_sound(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            self.chat_sound_enabled = bool(enabled)
        self._notify_change()
        return {"ok": True}

    def set_overlay_visible(self, visible: bool) -> None:
        with self._lock:
            self.overlay_visible = bool(visible)
            if self.overlay_visible:
                self._read_court_unlocked()
        self._notify_change()

    def toggle_overlay(self) -> dict[str, Any]:
        cb = self._on_toggle_overlay
        if cb is not None:
            cb()
        return {"ok": True}

    def hide_overlay(self) -> dict[str, Any]:
        cb = self._on_hide_overlay
        if cb is not None:
            cb()
        return {"ok": True}

    def apply_borderless(self, *, quiet: bool = False) -> dict[str, Any]:
        ok, msg = overlay_mod.apply_borderless_attila()
        if ok or not quiet:
            with self._lock:
                self._set_status_unlocked(msg, tone="muted" if ok else "warn")
                if self.overlay_visible:
                    self._overlay_notice = msg
                    self._overlay_notice_until = time.monotonic() + 5.0
            self._notify_change()
        return {"ok": ok, "message": msg}

    def _court_keys_unlocked(self) -> list[str]:
        """Before a session with automatic rivals starts, they are not known yet."""
        automatic = self._simple() or self.raw.get("auto_rivals")
        return self.active_courts or ([] if automatic else list(self.raw.get("watched") or []))

    def _ensure_valid_court_unlocked(self) -> None:
        keys = self._court_keys_unlocked()
        if self.court not in keys:
            self.court = keys[0] if keys else ""

    def select_court(self, key: str) -> dict[str, Any]:
        with self._lock:
            keys = self._court_keys_unlocked()
            if key not in keys:
                return {"ok": False, "error": "Unknown court."}
            self.court = key
            self._read_court_unlocked()
            state = self._build_state_unlocked()
        self._notify_change()
        return {"ok": True, "state": state}

    def _read_court_unlocked(self) -> None:
        key = self.court
        if key:
            self.unread.pop(key, None)
        if key in self.active_courts:
            self._control_court_unlocked("chat_history")

    def _control_court_unlocked(self, name: str, *, key: str | None = None, **fields: Any) -> bool:
        try:
            self.client.send({"cmd": name, "faction_key": key or self.court, **fields})
        except (OSError, ValueError) as exc:
            self._set_status_unlocked(str(exc), tone="error")
            return False
        return True

    def send_chat(self, text: str) -> dict[str, Any]:
        clean = str(text or "").strip()
        with self._lock:
            if self.phase != "watching" or not self._court_open(self.court) or self.pending_message is not None:
                return {"ok": False, "error": "Cannot send a message right now."}
            if not clean or len(clean) > MAX_CHAT_TEXT:
                msg = f"Enter a message up to {MAX_CHAT_TEXT} characters."
                self._set_status_unlocked(msg, tone="warn")
                self._notify_change()
                return {"ok": False, "error": msg}
            if self._control_court_unlocked("send_chat", text=clean):
                self.pending_message = clean
                state = self._build_state_unlocked()
            else:
                self._notify_change()
                return {"ok": False, "error": self.status}
        self._notify_change()
        return {"ok": True, "state": state}

    def poll_chat_once(self) -> None:
        with self._lock:
            if self.closing or self.phase not in ("watching", "paused") or not self.active_courts:
                return
            selected = self.court if self._chat_visible() else ""
            if selected in self.active_courts:
                self._control_court_unlocked("chat_history", key=selected)
            others = [key for key in self.active_courts if key != selected]
            if others:
                self._control_court_unlocked(
                    "chat_history", key=others[self.chat_poll_index % len(others)]
                )
                self.chat_poll_index += 1

    # ---- Worker Event Handling ----

    def _notify_incoming_message(self, key: str, count: int) -> None:
        name = self._faction_name(key)
        plural = "messages" if count > 1 else "message"
        self._set_status_unlocked(f"New diplomatic {plural} from {name} — check Diplomacy Chat.", tone="warn")
        if self.chat_sound_enabled and winsound is not None:
            try:
                winsound.MessageBeep(winsound.MB_ICONASTERISK)
            except Exception:  # noqa: BLE001
                pass
        cb = self._on_flash_window
        if cb is not None:
            try:
                cb()
            except Exception:  # noqa: BLE001
                pass

    def _receive_history_unlocked(self, key: str | None, messages: list[dict[str, Any]]) -> None:
        if not key or key not in self.active_courts:
            return
        previous = self.histories.get(key)
        if previous == messages:
            return
        self.histories[key] = messages
        if previous:
            identity = lambda msg: (
                msg.get("sender"),
                msg.get("recipient"),
                msg.get("text"),
                msg.get("turn") if msg.get("sender") == key else None,
            )
            before = [identity(m) for m in previous]
            after = [identity(m) for m in messages]
            overlap = next(
                (n for n in range(min(len(before), len(after)), 0, -1) if before[-n:] == after[:n]),
                0,
            )
            additions = messages[overlap:]
        else:
            additions = messages
        replies = sum(m.get("sender") == key for m in additions)
        viewing = self._chat_visible() and key == self.court
        was_awaiting = key in self.awaiting_reply
        if replies:
            self.awaiting_reply.discard(key)
            if not viewing:
                self.unread[key] = self.unread.get(key, 0) + replies
            if previous is not None or was_awaiting:
                self._notify_incoming_message(key, replies)

    def _reset_chat_unlocked(self) -> None:
        self.active_courts = []
        self.histories.clear()
        self.unread.clear()
        self.awaiting_reply.clear()
        self.dead_courts.clear()
        self.pending_message = None
        self.chat_poll_index = 0

    def _turn_skipped_text_unlocked(self, record: dict[str, Any]) -> str:
        name = self._faction_name(str(record.get("faction_key") or ""))
        return f"Attila did not answer in time, so {name} gave no orders this turn. It plays again next turn."

    def _ai_pause_text_unlocked(self, record: dict[str, Any]) -> str:
        app_name = simple_mode.AI_NAMES.get(str(record.get("agent")), (str(record.get("agent")),))[0]
        try:
            until = datetime.fromisoformat(str(record.get("until")))
        except ValueError:
            until = datetime.now()
        when = f"{until:%H:%M}" if until.date() == datetime.now().date() else f"{until:%d %b, %H:%M}"
        names = ", ".join(self._faction_name(key) for key in record.get("factions") or [])
        why = "has reached its usage limit" if record.get("limit") else "is not answering"
        return f"{app_name} {why}. Attila's own AI plays {names} until {when}. Then the AI takes over again by itself."

    def _rivals_changed_text_unlocked(self, record: dict[str, Any]) -> str:
        lost, joined = (", ".join(self._faction_name(k) for k in record.get(name) or []) for name in ("lost", "joined"))
        return " ".join((
            *((f"Destroyed: {lost}.",) if lost else ()),
            *((f"The AI now plays: {joined}.",) if joined else ()),
        ))

    def _feed_copy_unlocked(self, record: dict[str, Any]) -> tuple[str, str]:
        event = record["event"]
        turn, key = record.get("turn"), record.get("faction_key")
        title = " · ".join(
            part
            for part in (
                f"Turn {turn}" if turn is not None else "",
                self._faction_name(key) if key else "",
            )
            if part
        )
        if event == "turn_report":
            details = record.get("summary") or ""
            receipts, separator, plan = details.partition(" Model plan — ")
            if not separator and not details.startswith(("Recruitment", "Construction", "Repair")):
                receipts, plan = "", details
            body = []
            held = record.get("held_seconds")
            elapsed = f" ({held:.1f}s)" if isinstance(held, (int, float)) else ""
            if record.get("error"):
                body.append(f"The court could not finish its turn{elapsed}: {record['error']}")
            else:
                orders = record.get("orders") or []
                accepted = record.get("valid_count", 0)
                actions = []
                labels = {
                    "move_army": "army movement",
                    "recruit_unit": "recruitment",
                    "construct_building": "construction",
                    "repair_building": "repairs",
                    "propose_deal": "a diplomatic offer",
                    "declare_war": "a declaration of war",
                    "attack_settlement": "an attack on a settlement",
                    "attack_army": "an attack on an army",
                }
                for order in orders[: min(accepted, 16)]:
                    label = labels.get(order.get("type"))
                    if label and label not in actions:
                        actions.append(label)
                main = "Turn complete"
                if actions:
                    main += " · Orders included " + ", ".join(actions)
                body.append(f"{main}{elapsed}.")
            if receipts:
                body.append(receipts)
            if plan:
                body.append(f"AI plan — {plan}")
            return title or "Turn completed", "\n".join(body)
        if event == "diplomacy_decision":
            verdict = "accepted" if record.get("accepted") else "declined"
            payments = []
            for field, who in (("offer_gold", "Proposer"), ("demand_gold", "Recipient")):
                amount = record.get(field)
                if type(amount) is int and amount > 0:
                    payments.append(f"{who} pays {amount:,} gold.")
            return title or "Diplomacy", " ".join(
                (f"Treaty offer {verdict}.", *payments, str(record.get("reason") or ""))
            ).strip()
        if event == "popup_wait":
            return title or "Attila needs your input", "Respond to the open prompt in Attila to continue."
        if event == "session":
            phase = record.get("phase")
            if phase == "idle" and record.get("status") == "error":
                return "Session ended", "LLM AI stopped after a problem."
            if phase == "idle" and record.get("release_status"):
                return "Session ended", "LLM AI detached from the campaign."
            if record.get("restarted"):  # only the rivals changed, which has its own entry
                return "", ""
            return {
                "watching": ("LLM AI connected", "Your watched courts are ready."),
                "paused": ("LLM AI paused", "Resume when you want LLM AI to take turns again."),
                "recovery": ("Controls need recovery", "Use Recover Controls to release game controls."),
            }.get(phase, ("", ""))
        if event == "ai_unavailable":
            return "Attila plays for now", self._ai_pause_text_unlocked(record)
        if event == "turn_skipped":
            return "Turn skipped", self._turn_skipped_text_unlocked(record)
        if event == "ai_available":
            return "AI is back", ", ".join(self._faction_name(k) for k in record.get("factions") or [])
        if event == "rivals_changed":
            return title or "New AI rival", self._rivals_changed_text_unlocked(record)
        if event == "error":
            err_text = str(record.get("error") or "Unknown error").strip()
            return title or "LLM AI needs attention", err_text[:500]
        return {
            "save_backed_up": ("Save backed up", "A backup was made before launching Attila."),
            "install_complete": ("Bridge installed", "The launcher is checking your setup again."),
            "uninstall_complete": ("Bridge removed", "Bridge scripts and DLL were removed cleanly."),
            "recovered": ("Controls restored", "LLM AI released the controls it held."),
            "worker_exit": ("Companion disconnected", "Check Attila before starting another session."),
        }.get(event, ("", ""))

    def _record_feed_unlocked(self, record: dict[str, Any]) -> None:
        if record["event"] in ("chat_history", "chat_sent", "factions", "preflight"):
            return
        if len(self.feed_events) >= 400:
            del self.feed_events[:50]
        title, body = self._feed_copy_unlocked(record)
        is_err = record.get("event") in ("error", "worker_exit") or bool(record.get("error"))
        technical = record.get("text") if record["event"] == "diagnostic" else tk_app.describe_event(record)
        if not title and not technical:
            return
        self._feed_seq += 1
        self.feed_events.append(
            {
                "id": self._feed_seq,
                "title": title,
                "body": body,
                "is_error": is_err,
                "technical": technical or "",
            }
        )

    def _handle_session_unlocked(self, record: dict[str, Any]) -> bool:
        previous = self.phase
        self.phase = record.get("phase", "idle")
        self._pending_control = None
        if self.phase != "watching":
            self._ai_pauses.clear()
            self.ai_pause = ""
            self.turn_faction = None
            self.thinking_faction = None
            self.popup_waiting = False
        if "faction_keys" in record:
            self.active_courts = list(record["faction_keys"])
            self.dead_courts.clear()
            self._ai_pauses.clear()  # a (re)started watcher tries every AI again
            self.ai_pause = ""
            if previous == "starting" and not self.session_error:
                self._set_status_unlocked("")
        elif self.phase == "idle" and previous not in ("idle", "checking"):
            self._reset_chat_unlocked()
        if self.phase == "recovery":
            self.session_error = True
            self._set_status_unlocked(
                "LLM AI could not confirm that all game controls were released.", tone="error"
            )
        elif self.phase == "paused" and record.get("reason"):
            reason_text = str(record["reason"]).strip()
            reason_low = reason_text.lower()
            if any(
                tok in reason_low
                for tok in ("popup", "battle", "dilemma", "diplomacy", "prompt", "warning")
            ):
                self._set_status_unlocked("Check Attila for a prompt before resuming.", tone="warn")
            else:
                self._set_status_unlocked(f"Paused: {reason_text}", tone="warn")
        elif record.get("status") == "error" and previous != "checking":
            self.session_error = True
        elif self.phase == "idle" and record.get("release_status") and not self.session_error:
            self._set_status_unlocked("LLM AI disconnected.")
        if self.phase == "idle":
            self.setup_request = None
            self.check_profile = None
            self._request_check_unlocked()
        self._ensure_valid_court_unlocked()
        self._recompute_readiness_unlocked()
        return bool(
            self.phase == "watching" and previous != "watching" and self.vars.get("borderless_attila")
        )

    def handle_event(self, record: dict[str, Any]) -> None:
        should_apply_borderless = False
        with self._lock:
            event = record.get("event")
            if not event:
                return
            if event == "worker_exit":
                if record.get("process") is not self.client.process:
                    return
                self.client.process = None
                if self.closing:
                    return
                was_active = self.phase not in ("idle", "checking")
                self.session_error = was_active
                self._set_status_unlocked(
                    "Companion disconnected. Game controls could not be confirmed."
                    if was_active
                    else "Companion disconnected. Try the action again.",
                    tone="error",
                )
                if not was_active:
                    self.checked_profile = self._check_signature_unlocked()
                    self.checks = []
                    self.check_error = "The companion worker exited."
                self._reset_chat_unlocked()
                self._handle_session_unlocked({"phase": "idle"})
                if was_active:
                    self._record_feed_unlocked({"event": "worker_exit"})
                self._notify_change()
                return
            if event == "session":
                should_apply_borderless = self._handle_session_unlocked(record)
            elif event == "factions":
                self.choices = record["choices"]
                self.choices_live_scanned = True
                self.scanned_player = record.get("player")
                self.scanned_campaign = record.get("campaign")
                self.scanned_turn = record.get("turn")
                pinned_player = self.vars["player"].strip()
                if self.scanned_player and pinned_player and pinned_player != self.scanned_player:
                    self.vars["player"] = ""
                    self._set_status_unlocked(
                        f"Cleared pinned player '{pinned_player}' "
                        f"(open game player is {self._faction_name(self.scanned_player)}).",
                        tone="warn",
                    )
                self.faction_names.update(profiles.cached_faction_names())
                self._update_choices_unlocked()
                watched_before = list(self.raw.get("watched", []))
                inv_before = self._invalid_roster_keys_unlocked()
                pruned_human: list[str] = []
                pruned_dead: list[str] = []
                # Only auto-prune the editable roster during idle Scan; during active Play/Attach/Resume
                # let the worker exclude dead/human factions for this session without dirtying the saved profile.
                if not self._scan_from_simple and self.phase in ("idle", "checking") and inv_before and len(inv_before) < len(watched_before):
                    inv_set = set(inv_before)
                    for k in watched_before:
                        if k in inv_set:
                            if self.scanned_player and k == self.scanned_player:
                                pruned_human.append(k)
                            else:
                                pruned_dead.append(k)
                    self.raw["watched"] = [k for k in watched_before if k not in inv_set]
                if self.selected_faction not in self.raw.get("watched", []):
                    self.selected_faction = self.raw["watched"][0] if self.raw["watched"] else None
                count = len(self.faction_labels)
                turn = record.get("turn")
                player_str = f" · Player: {self._faction_name(self.scanned_player)}" if self.scanned_player else ""
                inv = self._invalid_roster_keys_unlocked()
                pruned_notes: list[str] = []
                if pruned_human:
                    pruned_notes.append(f"Excluded your faction ({self._faction_name(pruned_human[0])})")
                if pruned_dead:
                    pruned_notes.append(
                        f"Cleared {len(pruned_dead)} dead/unavailable ("
                        + ", ".join(self._faction_name(k) for k in pruned_dead[:4])
                        + ("…" if len(pruned_dead) > 4 else "")
                        + ")"
                    )
                pruned_str = (" · " + "; ".join(pruned_notes)) if pruned_notes else ""
                inv_str = f" · ⚠ {len(inv)} roster entry invalid (click Remove Invalid)" if inv else ""
                self.choice_status = (
                    f"Scanned open campaign ({self.scanned_campaign or 'live'}): {count} AI factions"
                    + (f" · Turn {turn}" if turn is not None else "")
                    + player_str
                    + pruned_str
                    + inv_str
                    + "."
                )
                if pruned_notes:
                    self._set_status_unlocked(
                        "Updated selection from open campaign: " + "; ".join(pruned_notes) + ".",
                        tone="warn",
                    )
                self._ensure_valid_court_unlocked()
            elif event == "preflight":
                self.checked_profile = self.check_profile or self._check_signature_unlocked()
                self.checks = record["checks"]
                self.check_error = ""
                if "attila_running" in record:
                    self._refresh_env_indicators_unlocked(attila_running=bool(record["attila_running"]))
                self._recompute_readiness_unlocked()
            elif event == "rivals_chosen":
                if self._simple():
                    self._rivals_chosen_unlocked(record)
            elif event == "rivals_changed":
                if self._simple():
                    self._rivals_chosen_unlocked(record)
                self._set_status_unlocked(self._rivals_changed_text_unlocked(record))
            elif event == "pruned_dead_factions":
                dead = [k for k in record.get("factions") or [] if isinstance(k, str)]
                if dead:
                    self._set_status_unlocked(
                        "Skipped eliminated faction(s) for this session: "
                        + ", ".join(self._faction_name(k) for k in dead)
                        + ".",
                        tone="warn",
                    )
            elif event == "courts_eliminated":
                dead = [k for k in record.get("factions") or [] if isinstance(k, str)]
                self.dead_courts.update(dead)
                self.awaiting_reply.difference_update(dead)
                if record.get("all_eliminated"):
                    self._set_status_unlocked(
                        "All LLM factions have been eliminated — stopping ATTILA LLM AI.", tone="warn"
                    )
                elif dead:
                    self._set_status_unlocked(
                        "Eliminated: "
                        + ", ".join(self._faction_name(k) for k in dead)
                        + " — their diplomacy courts are now closed.",
                        tone="warn",
                    )
            elif event == "chat_history":
                self._receive_history_unlocked(record.get("faction_key"), record["messages"])
            elif event == "chat_sent":
                key = record.get("faction_key")
                if key in self.active_courts:
                    self.awaiting_reply.add(key)
                self.pending_message = None
                self._chat_sent_seq += 1
            elif event == "error":
                self._pending_control = None
                was_sending = self.pending_message is not None
                self.pending_message = None
                err_msg = str(record.get("error") or "Unknown error").strip()
                if self.setup_request == "scan":
                    self.choice_status = "Open a campaign in Attila, then click 'Scan Running Game' again."
                    if not self._scan_from_simple:  # Simple already asks for a loaded campaign
                        self._set_status_unlocked(f"Scan failed: {err_msg[:140]}", tone="error")
                elif self.setup_request in ("check", "install", "uninstall"):
                    if self.setup_request == "check" or self.checked_profile != self.check_profile:
                        self.checks = []
                    self.checked_profile = self.check_profile
                    self.check_error = err_msg or "The setup check failed."
                    self._set_status_unlocked(f"Setup check: {err_msg[:140]}", tone="error")
                    self._recompute_readiness_unlocked()
                elif self.phase == "starting" and any(not c.get("ok") for c in self.checks):
                    self._set_status_unlocked(f"Cannot start: {err_msg[:140]}", tone="error")
                elif self._simple() and self.phase == "starting":
                    self.session_error = True
                    self._set_status_unlocked(
                        f"Could not start. Check that your campaign is loaded in Attila, then try again. ({err_msg[:140]})",
                        tone="error",
                    )
                elif was_sending:
                    self._set_status_unlocked(f"Your message could not be sent: {err_msg[:140]}", tone="error")
                else:
                    self._set_status_unlocked(f"LLM AI issue: {err_msg[:140]}", tone="error")
                    self.session_error = self.phase in ("starting", "watching", "pausing", "paused", "recovery")
            elif event == "ai_unavailable":
                text = self._ai_pause_text_unlocked(record)
                for fkey in record.get("factions") or [""]:
                    self._ai_pauses[str(fkey)] = text
                self.ai_pause = " ".join(dict.fromkeys(self._ai_pauses.values()))
                self._set_status_unlocked(text, tone="warn")
            elif event == "turn_skipped":
                self._set_status_unlocked(self._turn_skipped_text_unlocked(record), tone="warn")
            elif event == "ai_available":
                for fkey in record.get("factions") or []:
                    self._ai_pauses.pop(str(fkey), None)
                if not record.get("still_paused"):
                    self._ai_pauses.clear()
                self.ai_pause = " ".join(dict.fromkeys(self._ai_pauses.values()))
                self._set_status_unlocked("The AI plays again from its next turn.")
            elif event == "recovered":
                self.session_error = False
                self._set_status_unlocked("Game controls restored.")
            if event in ("factions", "turn_held", "turn_report", "planning_started", "popup_wait"):
                if record.get("turn") is not None and (event != "factions" or self.phase != "checking"):
                    self.turn_display = f"Turn {record['turn']}"
            if event in (
                "ready",
                "turn_held",
                "planning_started",
                "orders_acknowledged",
                "popup_wait",
                "turn_released",
                "turn_report",
                "stopped",
                "error",
            ):
                if event in ("turn_held", "planning_started"):
                    self.turn_faction = record.get("faction_key")
                elif event in ("turn_released", "turn_report", "stopped"):
                    self.turn_faction = None
                if event == "planning_started":
                    self.thinking_faction = record.get("faction_key")
                elif event in ("orders_acknowledged", "turn_released", "turn_report", "stopped", "error"):
                    self.thinking_faction = None
                self.popup_waiting = event == "popup_wait"
            self._record_feed_unlocked(record)
        if should_apply_borderless:
            self.apply_borderless(quiet=True)
        self._run_pending_scan()
        self._notify_change()

    def drain_events_once(self) -> bool:
        """Process pending worker events and hotkey triggers. Returns True when shutdown finished."""
        if self._hotkey_event.is_set():
            self._hotkey_event.clear()
            self.toggle_overlay()
        for _ in range(75):
            try:
                record = self.client.events.get_nowait()
            except queue.Empty:
                break
            self.handle_event(record)
        with self._lock:
            proc = self.client.process
            done = self.closing and (proc is None or proc.poll() is not None)
        if done:
            self.hotkey.stop()
            cb = self._on_shutdown_complete
            if cb is not None:
                cb()
            return True
        return False

    # ---- Close / Lifecycle ----

    def close_guard(self) -> dict[str, Any]:
        """Return whether closing requires confirmation (unsaved changes or pending recovery)."""
        with self._lock:
            if self.closing:
                return {"action": "force"}
            if self.prompt_dirty:
                return {
                    "action": "confirm",
                    "title": "Unsaved prompt changes",
                    "message": "You have unsaved changes in the prompt editor. Close and discard them?",
                }
            if self._profile_is_dirty_unlocked():
                return {
                    "action": "confirm",
                    "title": "Unsaved profile changes",
                    "message": f"Discard unsaved changes to '{self.profile_display}' and exit?",
                }
            if self.phase == "recovery":
                return {
                    "action": "confirm",
                    "title": "Release unconfirmed",
                    "message": (
                        "The worker has a pending recovery. "
                        "Closing now will make one final cleanup attempt."
                    ),
                }
            return {"action": "close"}

    def begin_close(self, force: bool = False, *, notify_shutdown: bool = True) -> dict[str, Any]:
        with self._lock:
            if self.closing or force:
                proc = self.client.process
                if proc is not None and proc.poll() is None:
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                self.closing = True
                self._cancel_check_unlocked()
                self.hotkey.stop()
                done_now = True
            else:
                self.closing = True
                self._cancel_check_unlocked()
                self.hotkey.stop()
                self._set_status_unlocked("Closing after session cleanup…")
                try:
                    self.client.close()
                except OSError:
                    pass
                proc = self.client.process
                done_now = proc is None or proc.poll() is not None
        if not done_now:
            self._notify_change()
        elif notify_shutdown:
            cb = self._on_shutdown_complete
            if cb is not None:
                cb()
        return {"ok": True, "done": done_now}

    # ---- State Serialization ----

    def _phase_badge_unlocked(self) -> tuple[str, str]:
        text, tone = PHASE_LABELS.get(self.phase, PHASE_LABELS["idle"])
        if self.phase == "watching":
            if self.popup_waiting:
                text, tone = "Attila needs your input", "warning"
            elif self.thinking_faction:
                text, tone = f"{self._faction_name(self.thinking_faction)} is thinking…", "busy"
            elif self.turn_faction:
                text, tone = f"{self._faction_name(self.turn_faction)} is taking its turn", "busy"
        if self.session_error and self.phase == "idle":
            text, tone = "Session issue", "error"
        return text, tone

    def _build_state_unlocked(self) -> dict[str, Any]:
        show_fix, show_vanilla = self._recompute_readiness_unlocked()
        phase_text, phase_tone = self._phase_badge_unlocked()
        states = tk_app.action_states(self.phase)
        can_send = (
            states["send"]
            and not self.closing
            and self._court_open(self.court)
            and self.pending_message is None
        )
        active = self.phase not in ("idle", "checking")

        draft = {**self._profile_unlocked(), "name": "preview", "player": None}
        roster_rows = []
        for key in self.raw.get("watched", []):
            try:
                faction = profiles.resolve_profile({**draft, "watched": [key]}).factions[0]
                level = tk_app.format_ai_assignment(faction.ai)
                prompt_lbl = tk_app._personality(faction.prompt.name)
                if not self.raw.get("factions", {}).get(key, {}).get("prompt") and not draft.get("prompt"):
                    prompt_lbl = f"Default · {prompt_lbl}"
            except (OSError, ValueError, TypeError):
                level, prompt_lbl = "Needs review", "—"
            match_label, match_tag = self._roster_match_status_unlocked(key)
            roster_rows.append(
                {
                    "key": key,
                    "name": self._faction_name(key),
                    "label": self._faction_label(key),
                    "prompt": prompt_lbl,
                    "level": level,
                    "match_label": match_label,
                    "match_tag": match_tag,
                }
            )

        keys = self._court_keys_unlocked()
        courts = []
        for k in keys:
            is_dead = k in self.dead_courts
            courts.append(
                {
                    "key": k,
                    "name": self._faction_name(k),
                    "label": self._court_label(k),
                    "unread": self.unread.get(k, 0),
                    "dead": is_dead,
                    "open": self._court_open(k),
                    "is_turn": k == self.turn_faction,
                    "is_thinking": k == self.thinking_faction,
                    "tone": "busy" if k == self.turn_faction else ("good" if self._court_open(k) else "neutral"),
                }
            )

        court_key = self.court
        court_name = self._faction_name(court_key) if court_key else ""
        awaiting = court_key in self.awaiting_reply and self.phase != "paused"
        if court_key in self.dead_courts:
            chat_hint = f"{court_name} has been eliminated — this court can no longer receive messages."
        elif awaiting:
            chat_hint = f"Awaiting {court_name}’s reply…"
        elif self.phase == "paused":
            chat_hint = "Resume LLM AI to send a message."
        elif court_key in self.active_courts:
            chat_hint = "Write to this court about trade, treaties or the war."
        else:
            chat_hint = "Launch or attach to a campaign to open court chat."

        current_checks = bool(self.raw and self.checked_profile == self._check_signature_unlocked())
        models_by_agent: dict[str, list[dict[str, Any]]] = {}
        for agent in profiles.AGENTS:
            items = []
            for m in model_catalog.models_for(self.model_catalog, agent):
                mname = m.get("model")
                if mname:
                    items.append({"model": mname, "efforts": list(m.get("efforts") or [])})
            models_by_agent[agent] = items

        ai_levels = [
            {"label": lbl, "agent": ag, "model": mod, "thinking": thk}
            for lbl, (ag, mod, thk) in tk_app.AI_LEVELS.items()
        ]

        cur_default_triple = (
            self.vars["agent"].strip(),
            None if self.vars["model"].strip() in ("", CLI_DEFAULT) else self.vars["model"].strip(),
            None if self.vars["thinking"] == CLI_DEFAULT else self.vars["thinking"].strip() or None,
        )
        quick_pick = next((lbl for lbl, vals in tk_app.AI_LEVELS.items() if vals == cur_default_triple), "Custom")

        prompt_items = []
        for item in profiles.list_prompts():
            fn = item["filename"]
            friendly = tk_app._personality(fn)
            prompt_items.append(
                {
                    "filename": fn,
                    "friendly": friendly,
                    "label": f"★ {friendly}" if item["universal"] else friendly,
                    "kind": "Universal" if item["universal"] else "Custom",
                    "universal": bool(item["universal"]),
                    "protected": fn in profiles.PROTECTED_PROMPTS,
                }
            )

        pid = self.profile_name.strip()
        builtin_only = pid in BUILTIN_PROFILES and not profiles.profile_path(pid).is_file()
        can_delete_profile = self.phase == "idle" and not builtin_only and pid not in ("mk1212", "custom")

        summary = str(self.active_mod_info.get("summary", "—"))
        if len(summary) > 48:
            summary = summary[:47] + "…"

        assign_target = self.selected_faction
        if not assign_target:
            watched_list = self.raw.get("watched") or []
            if len(watched_list) == 1:
                assign_target = watched_list[0]
        if assign_target:
            aname = self._faction_name(assign_target)
            assign_label = f"Assign to {aname if len(aname) <= 22 else aname[:21] + '…'}"
        else:
            assign_label = "Assign to Faction"

        return {
            "version": self._state_version,
            "ui_mode": self.ui_mode,
            "simple": self._simple_state_unlocked() if self._simple() else None,
            "refreshing": self._models_refreshing or self.phase == "checking" or self._check_timer is not None,
            "phase": self.phase,
            "phase_label": phase_text,
            "phase_tone": phase_tone,
            "turn_display": self.turn_display,
            "session_error": self.session_error,
            "ai_pause": self.ai_pause,
            "closing": self.closing,
            "active_tab": self.active_tab,
            "status": self.status,
            "status_tone": self.status_tone,
            "choice_status": self.choice_status,
            "readiness": self.readiness,
            "readiness_tone": self.readiness_tone,
            "settings_detail": self.settings_detail,
            "attila_running": self.attila_running,
            "active_mods_summary": summary,
            "mismatch_warning": self.mismatch_warning,
            "show_fix_bridge": show_fix,
            "show_enable_vanilla": show_vanilla,
            "action_states": {
                "start": states["start"] and not self.closing,
                "attach": states["attach"] and not self.closing,
                "pause": states["pause"] and not self.closing,
                "stop": states["stop"] and not self.closing,
                "recover": states["recover"] and not self.closing,
                "send": can_send,
                "setup_idle": self.phase == "idle" and not self.closing,
            },
            "pause_label": "Resume AI" if self.phase == "paused" else "Pause AI",
            "show_controls": active,
            "show_recover": active and (self.phase == "recovery" or self.session_error),
            "profiles": [{"id": k, "label": v} for k, v in self.profile_labels.items()],
            "profile_name": self.profile_name,
            "profile_display": self.profile_display,
            "profile_hint": self.profile_hint,
            "profile_dirty": self._profile_is_dirty_unlocked(),
            "can_delete_profile": can_delete_profile,
            "saves": list(self.saves),
            "settings": {**self.vars, "quick_pick": quick_pick},
            "roster": roster_rows,
            "auto_rivals": self.raw.get("auto_rivals") or 0,
            "auto_rival_counts": list(profiles.AUTO_RIVAL_COUNTS),
            "auto_rivals_default": profiles.AUTO_RIVALS,
            "selected_faction": self.selected_faction,
            "invalid_roster_count": len(self._invalid_roster_keys_unlocked()),
            "faction_choices": [
                {
                    "key": item["key"],
                    "name": self._faction_name(item["key"]),
                    "label": self._faction_label(item["key"]),
                    "is_human": bool(item.get("is_human")),
                }
                for item in sorted(
                    (c for c in self.choices if not c.get("is_human")),
                    key=lambda c: self._faction_label(c["key"]).casefold(),
                )
            ],
            "human_choices": [item["key"] for item in self.choices if item.get("is_human")],
            "model_status": self.model_status,
            "model_errors": self._model_errors() or "Every CLI answered.",
            "models_refreshing": self._models_refreshing,
            "doctor_report": self._doctor_state_unlocked(current_checks),
            "doctor_running": self._doctor_running,
            "models_by_agent": models_by_agent,
            "ai_levels": ai_levels,
            "prompts": prompt_items,
            "prompt_options": self._prompt_options(self.vars["prompt"]),
            "assign_prompt_label": assign_label,
            "checks": list(self.checks) if current_checks else [],
            "checks_current": current_checks,
            "check_error": self.check_error if current_checks else "",
            "show_technical": self.show_technical,
            "feed_events": list(self.feed_events),
            "courts": courts,
            "selected_court": court_key,
            "court_title": f"{court_name} court" if court_key else "Diplomacy Chat",
            "chat_hint": chat_hint,
            "chat_awaiting": awaiting,
            "chat_messages": list(self.histories.get(court_key) or []),
            "chat_sent_seq": self._chat_sent_seq,
            "can_send_chat": can_send,
            "total_unread": sum(self.unread.values()),
            "chat_sound_enabled": self.chat_sound_enabled,
            "overlay_hotkey_label": self._overlay_hotkey_label(),
        }

    def get_state(self) -> dict[str, Any]:
        with self._lock:
            return self._build_state_unlocked()

    def get_static_config(self) -> dict[str, Any]:
        return {
            "setting_help": SETTING_HELP,
            "council_warning": COUNCIL_WARNING,
            "agents": list(profiles.AGENTS),
            "imperial_modes": list(profiles.MODES),
            "construction_modes": list(config.CONSTRUCTION_MODES),
            "overlay_hotkeys": list(overlay_mod.OVERLAY_HOTKEYS),
            "ollama_context_choices": list(profiles.OLLAMA_CONTEXT_CHOICES.keys()),
            "cli_default": CLI_DEFAULT,
            "inherit": INHERIT,
            "max_chat_text": MAX_CHAT_TEXT,
        }

    def get_overlay_state(self) -> dict[str, Any]:
        with self._lock:
            keys = self._court_keys_unlocked()
            court_key = self.court
            court_name = self._faction_name(court_key) if court_key else ""
            awaiting = court_key in self.awaiting_reply and self.phase != "paused"
            if court_key in self.dead_courts:
                hint = f"{court_name} has been eliminated — this court can no longer receive messages."
            elif awaiting:
                hint = f"Awaiting {court_name}’s reply…"
            elif self.phase == "paused":
                hint = "Resume LLM AI to send a message."
            elif court_key in self.active_courts:
                hint = "Write to this court about trade, treaties or the war."
            else:
                hint = "Launch or attach to a campaign to open court chat."
            if self._overlay_notice and time.monotonic() < self._overlay_notice_until:
                hint = self._overlay_notice
                awaiting = False
            can_send = (
                self.phase == "watching"
                and self._court_open(court_key)
                and self.pending_message is None
            )
            return {
                "courts": [
                    {
                        "key": k,
                        "label": self._court_label(k),
                        "unread": self.unread.get(k, 0),
                        "dead": k in self.dead_courts,
                    }
                    for k in keys
                ],
                "selected_court": court_key,
                "court_title": f"{court_name} court" if court_key else "Diplomatic Court",
                "hint": hint,
                "awaiting": awaiting,
                "messages": list(self.histories.get(court_key) or []),
                "chat_sent_seq": self._chat_sent_seq,
                "can_send": can_send,
                "hotkey": self._overlay_hotkey_label(),
            }


class _WebJsApi:
    """Thin public facade exposed to pywebview JS (`window.pywebview.api`)."""

    def __init__(self, controller: WebLauncherController, *, on_confirm_close: Callable[[], None]) -> None:
        self._c = controller
        self._on_confirm_close = on_confirm_close

    def get_static_config(self) -> dict[str, Any]:
        return self._c.get_static_config()

    def get_state(self) -> dict[str, Any]:
        return self._c.get_state()

    def get_overlay_state(self) -> dict[str, Any]:
        return self._c.get_overlay_state()

    def set_active_tab(self, tab: str) -> dict[str, Any]:
        return self._c.set_active_tab(tab)

    def set_ui_mode(self, mode: str) -> dict[str, Any]:
        return self._c.set_ui_mode(mode)

    def set_simple_options(self, patch: dict[str, Any]) -> dict[str, Any]:
        return self._c.set_simple_options(patch)

    def get_rival_choices(self) -> dict[str, Any]:
        return self._c.get_rival_choices()

    def simple_start(self) -> dict[str, Any]:
        return self._c.simple_start()

    def refresh_all(self) -> dict[str, Any]:
        return self._c.refresh_all()

    def load_profile(self, name: str) -> dict[str, Any]:
        return self._c.load_profile(name)

    def check_profile_exists(self, name: str) -> dict[str, Any]:
        return self._c.check_profile_exists(name)

    def save_profile(
        self, name: str | None = None, save_as: bool = False, force_overwrite: bool = False
    ) -> dict[str, Any]:
        return self._c.save_profile(name=name, save_as=save_as, force_overwrite=force_overwrite)

    def delete_profile(self, name: str | None = None) -> dict[str, Any]:
        return self._c.delete_profile(name=name)

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        return self._c.update_settings(patch)

    def browse_folder(self, key: str) -> dict[str, Any]:
        return self._c.browse_folder(key)

    def enable_vanilla_quick(self) -> dict[str, Any]:
        return self._c.enable_vanilla_quick()

    def refresh_saves_and_check(self) -> dict[str, Any]:
        return self._c.refresh_saves_and_check()

    def refresh_models(self) -> dict[str, Any]:
        return self._c.refresh_models()

    def run_doctor(self, refresh_models: bool = True) -> dict[str, Any]:
        return self._c.run_doctor(refresh_models=bool(refresh_models))

    def get_memory_limits(self) -> dict[str, Any]:
        return self._c.get_memory_limits()

    def apply_memory_limits(self, values: dict[str, Any]) -> dict[str, Any]:
        return self._c.apply_memory_limits(values)

    def set_selected_faction(self, key: str | None) -> dict[str, Any]:
        return self._c.set_selected_faction(key)

    def set_auto_rivals(self, count: int) -> dict[str, Any]:
        return self._c.set_auto_rivals(count)

    def add_faction(self, raw_input: str) -> dict[str, Any]:
        return self._c.add_faction(raw_input)

    def remove_faction(self, key: str | None = None) -> dict[str, Any]:
        return self._c.remove_faction(key)

    def remove_invalid_factions(self) -> dict[str, Any]:
        return self._c.remove_invalid_factions()

    def move_faction(self, key: str | None, direction: int) -> dict[str, Any]:
        return self._c.move_faction(key, direction)

    def randomize_roster_prompts(self, include_custom: bool = False) -> dict[str, Any]:
        return self._c.randomize_roster_prompts(include_custom=include_custom)

    def get_random_factions_context(self) -> dict[str, Any]:
        return self._c.get_random_factions_context()

    def apply_random_factions(
        self, count: Any, mode: str, random_prompts: bool = True, replace: bool = True
    ) -> dict[str, Any]:
        return self._c.apply_random_factions(count, mode, random_prompts=random_prompts, replace=replace)

    def get_faction_edit_data(self, key: str) -> dict[str, Any]:
        return self._c.get_faction_edit_data(key)

    def preview_faction_prompt(self, faction_key: str, prompt_filename: str) -> dict[str, Any]:
        return self._c.preview_faction_prompt(faction_key, prompt_filename)

    def apply_faction_edit(self, key: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._c.apply_faction_edit(key, payload)

    def duplicate_prompt_for_faction(
        self, key: str, base_filename: str, new_name: str, force_overwrite: bool = False
    ) -> dict[str, Any]:
        return self._c.duplicate_prompt_for_faction(
            key, base_filename, new_name, force_overwrite=force_overwrite
        )

    def get_faction_lore(self, key: str) -> dict[str, Any]:
        return self._c.get_faction_lore(key)

    def read_prompt(self, filename: str) -> dict[str, Any]:
        return self._c.read_prompt(filename)

    def save_prompt(self, filename: str, content: str) -> dict[str, Any]:
        return self._c.save_prompt(filename, content)

    def create_prompt(
        self, name: str, initial_text: str | None = None, force_overwrite: bool = False
    ) -> dict[str, Any]:
        return self._c.create_prompt(name, initial_text=initial_text, force_overwrite=force_overwrite)

    def get_prompt_delete_info(self, filename: str) -> dict[str, Any]:
        return self._c.get_prompt_delete_info(filename)

    def delete_prompt(self, filename: str) -> dict[str, Any]:
        return self._c.delete_prompt(filename)

    def assign_prompt_to_faction(self, filename: str, faction_key: str | None = None) -> dict[str, Any]:
        return self._c.assign_prompt_to_faction(filename, faction_key=faction_key)

    def set_prompt_dirty(self, dirty: bool) -> dict[str, Any]:
        return self._c.set_prompt_dirty(dirty)

    def get_memory_overview(self) -> dict[str, Any]:
        return self._c.get_memory_overview()

    def reset_faction_memory(self, faction_key: str | None = None) -> dict[str, Any]:
        return self._c.reset_faction_memory(faction_key=faction_key)

    def get_bridge_confirm_info(self, action: str) -> dict[str, Any]:
        return self._c.get_bridge_confirm_info(action)

    def setup_action(self, name: str) -> dict[str, Any]:
        return self._c.setup_action(name)

    def control_action(self, name: str) -> dict[str, Any]:
        return self._c.control_action(name)

    def set_show_technical(self, enabled: bool) -> dict[str, Any]:
        return self._c.set_show_technical(enabled)

    def clear_feed(self) -> dict[str, Any]:
        return self._c.clear_feed()

    def select_court(self, key: str) -> dict[str, Any]:
        return self._c.select_court(key)

    def send_chat(self, text: str) -> dict[str, Any]:
        return self._c.send_chat(text)

    def set_chat_sound(self, enabled: bool) -> dict[str, Any]:
        return self._c.set_chat_sound(enabled)

    def apply_borderless(self) -> dict[str, Any]:
        return self._c.apply_borderless()

    def toggle_overlay(self) -> dict[str, Any]:
        return self._c.toggle_overlay()

    def hide_overlay(self) -> dict[str, Any]:
        return self._c.hide_overlay()

    def confirm_close(self) -> dict[str, Any]:
        self._on_confirm_close()
        return {"ok": True}


def _native_hwnd(window: Any) -> int:
    """Best-effort extract Win32 HWND from a pywebview Window."""
    try:
        native = getattr(window, "native", None)
        if native is not None and hasattr(native, "Handle"):
            return int(native.Handle.ToInt64())
    except Exception:  # noqa: BLE001
        pass
    return 0


def run_web_launcher(*, debug: bool = False) -> None:
    """Launch the pywebview desktop UI + F9 Diplomatic Court overlay."""
    import webview

    if not tk_app._should_keep_bridge_results():
        threading.Thread(target=tk_app._prune_old_bridge_results, name="prune-results", daemon=True).start()

    web_dir = _web_assets_dir()
    index_url = (web_dir / "index.html").resolve().as_uri()
    overlay_url = (web_dir / "overlay.html").resolve().as_uri()
    icon_path = _app_icon_path()

    windows: dict[str, Any] = {"main": None, "overlay": None}
    stop_loops = threading.Event()
    push_needed = threading.Event()
    allow_window_close = threading.Event()
    overlay_lock = threading.Lock()

    def request_push() -> None:
        push_needed.set()

    def _destroy_overlay_safely() -> None:
        ov = windows.get("overlay")
        if ov is None:
            return
        # Call gui.destroy_window(uid) directly so hidden=True overlays (whose
        # events.shown was never set) close immediately without @_shown_call's 20s wait.
        gui = getattr(ov, "gui", None)
        uid = getattr(ov, "uid", None)
        if gui is not None and uid is not None and hasattr(gui, "destroy_window"):
            try:
                gui.destroy_window(uid)
                return
            except Exception:  # noqa: BLE001
                pass
        shown_ev = getattr(getattr(ov, "events", None), "shown", None)
        if shown_ev is not None and not shown_ev.is_set():
            return
        try:
            ov.destroy()
        except Exception:  # noqa: BLE001
            pass

    def do_shutdown_complete() -> None:
        stop_loops.set()
        allow_window_close.set()

        def _teardown() -> None:
            _destroy_overlay_safely()
            main_w = windows.get("main")
            if main_w is not None:
                try:
                    main_w.destroy()
                except Exception:  # noqa: BLE001
                    pass

        threading.Thread(target=_teardown, name="web-teardown", daemon=True).start()

    def do_toggle_overlay() -> None:
        ov = windows.get("overlay")
        if ov is None:
            return
        with overlay_lock:
            now_visible = not controller.overlay_visible
            controller.set_overlay_visible(now_visible)
        # Never hold overlay_lock across WinForms STA calls (ov.show/hide/evaluate_js):
        # on_overlay_closing runs on the STA thread and would AB-BA deadlock against overlay_lock.
        if not now_visible:
            try:
                ov.hide()
            except Exception:  # noqa: BLE001
                pass
            overlay_mod.focus_attila()
        else:
            try:
                ov.show()
                hwnd = _native_hwnd(ov)
                if hwnd:
                    overlay_mod.bring_window_to_front(hwnd)
                payload = json.dumps(controller.get_overlay_state())
                ov.evaluate_js(
                    f"window.__applyOverlayState && window.__applyOverlayState({payload}, true)"
                )
            except Exception:  # noqa: BLE001
                pass

    def do_hide_overlay() -> None:
        ov = windows.get("overlay")
        if ov is None:
            return
        with overlay_lock:
            if not controller.overlay_visible:
                return
            controller.set_overlay_visible(False)
        try:
            ov.hide()
        except Exception:  # noqa: BLE001
            pass
        overlay_mod.focus_attila()

    def do_flash_window() -> None:
        main_w = windows.get("main")
        if main_w is not None:
            _flash_hwnd_non_intrusive(_native_hwnd(main_w))

    def do_browse_folder(initial: str) -> str | None:
        main_w = windows.get("main")
        if main_w is None:
            return None
        try:
            dialog_type = getattr(webview, "FileDialog", None)
            folder_kind = dialog_type.FOLDER if dialog_type is not None else webview.FOLDER_DIALOG
            result = main_w.create_file_dialog(folder_kind, directory=initial or "")
            if result and isinstance(result, (list, tuple)):
                return str(result[0])
            if isinstance(result, str) and result:
                return result
        except Exception:  # noqa: BLE001
            pass
        return None

    controller = WebLauncherController(
        ui_mode=simple_mode.load_prefs()["mode"],
        auto_poll=True,
        on_state_change=request_push,
        on_toggle_overlay=do_toggle_overlay,
        on_hide_overlay=do_hide_overlay,
        on_flash_window=do_flash_window,
        browse_folder_fn=do_browse_folder,
        on_shutdown_complete=do_shutdown_complete,
    )

    def do_confirm_close() -> None:
        # begin_close invokes on_shutdown_complete (on a teardown thread) when done_now is True.
        controller.begin_close(force=False, notify_shutdown=True)

    api = _WebJsApi(controller, on_confirm_close=do_confirm_close)

    main_window = webview.create_window(
        "ATTILA LLM AI",
        url=index_url,
        js_api=api,
        width=1180,
        height=840,
        min_size=(960, 720),
        background_color="#0e1217",
        text_select=True,
    )
    overlay_window = webview.create_window(
        "ATTILA LLM AI — Diplomatic Court",
        url=overlay_url,
        js_api=api,
        width=520,
        height=540,
        min_size=(400, 360),
        frameless=True,
        easy_drag=False,
        on_top=True,
        hidden=True,
        background_color="#0e1217",
        text_select=True,
    )
    windows["main"] = main_window
    windows["overlay"] = overlay_window

    def on_main_closing() -> bool:
        if allow_window_close.is_set():
            return True
        guard = controller.close_guard()
        action = guard["action"]
        if action == "force":
            stop_loops.set()
            allow_window_close.set()
            controller.begin_close(force=True, notify_shutdown=False)
            return True
        if action == "confirm":
            # MUST NOT call evaluate_js synchronously on the WinForms STA FormClosing thread
            # (EdgeChrome.evaluate_js blocks on a semaphore waiting for the STA message loop).
            payload = json.dumps({"title": guard["title"], "message": guard["message"]})

            def _ask_in_js() -> None:
                if stop_loops.is_set():
                    return
                try:
                    main_window.evaluate_js(
                        f"window.__promptCloseConfirm && window.__promptCloseConfirm({payload})"
                    )
                except Exception:  # noqa: BLE001
                    controller.begin_close(force=True, notify_shutdown=True)

            threading.Thread(target=_ask_in_js, name="close-confirm", daemon=True).start()
            return False
        res = controller.begin_close(force=False, notify_shutdown=False)
        if res.get("done"):
            stop_loops.set()
            allow_window_close.set()
            return True
        return False

    def on_main_closed() -> None:
        stop_loops.set()
        allow_window_close.set()
        controller.hotkey.stop()
        _destroy_overlay_safely()

    def on_overlay_closing() -> bool:
        if allow_window_close.is_set() or stop_loops.is_set():
            return True
        do_hide_overlay()
        return False

    main_window.events.closing += on_main_closing
    main_window.events.closed += on_main_closed
    overlay_window.events.closing += on_overlay_closing

    def background_loops() -> None:
        try:
            # Apply dark titlebar once native HWND exists
            for _ in range(30):
                if stop_loops.is_set():
                    return
                hwnd = _native_hwnd(main_window)
                if hwnd:
                    _apply_win32_dark_titlebar(hwnd)
                    break
                time.sleep(0.05)

            controller.refresh_all() if controller.ui_mode == "simple" else controller.refresh_models()
            last_chat_poll = 0.0
            last_attila_poll = 0.0
            last_pushed_version = -1

            while not stop_loops.is_set():
                if controller.drain_events_once():
                    break
                if stop_loops.is_set():
                    break
                now = time.monotonic()
                if now - last_chat_poll >= 0.7:
                    last_chat_poll = now
                    controller.poll_chat_once()
                if now - last_attila_poll >= 3.0:
                    last_attila_poll = now
                    threading.Thread(
                        target=controller.poll_attila_status_once, name="poll-attila", daemon=True
                    ).start()

                cur_ver = controller.state_version()
                if push_needed.is_set() or cur_ver != last_pushed_version:
                    push_needed.clear()
                    last_pushed_version = cur_ver
                    if not stop_loops.is_set():
                        try:
                            state_json = json.dumps(controller.get_state())
                            main_window.evaluate_js(
                                f"window.__applyLauncherState && window.__applyLauncherState({state_json})"
                            )
                        except Exception:  # noqa: BLE001
                            pass
                        if controller.overlay_visible and not stop_loops.is_set() and not controller.closing:
                            try:
                                ov_json = json.dumps(controller.get_overlay_state())
                                overlay_window.evaluate_js(
                                    f"window.__applyOverlayState && window.__applyOverlayState({ov_json})"
                                )
                            except Exception:  # noqa: BLE001
                                pass
                time.sleep(0.05)
        except Exception:  # noqa: BLE001
            # Never silently terminate without logging via threading.excepthook
            raise

    start_kwargs: dict[str, Any] = {
        "func": background_loops,
        "debug": debug,
        "private_mode": True,
    }
    if icon_path.is_file():
        start_kwargs["icon"] = str(icon_path)
    webview.start(**start_kwargs)


def _webview_problem() -> str:
    """Explain a fallback without claiming that every load failure is a missing runtime."""
    try:
        import webview  # noqa: F401
        if sys.platform == "win32":
            from webview.platforms import winforms as wf

            if not getattr(wf, "is_chromium", False):
                return "WebView2 is unavailable. Check the Microsoft Edge WebView2 Runtime and .NET Framework."
    except Exception as exc:
        return f"Could not load the web interface ({type(exc).__name__}). {str(exc)[:350]}"
    return ""


def main() -> None:
    """Entry point: prefer pywebview (Edge WebView2) UI, fall back cleanly to Tkinter if unavailable."""
    if "--tk" in sys.argv:
        tk_app.main()
        return
    problem = _webview_problem()
    if problem:
        if sys.platform == "win32" and app_paths.is_frozen():
            ctypes.windll.user32.MessageBoxW(
                None, f"{problem}\n\nThe classic interface will open instead.",
                "ATTILA LLM AI - Compatibility mode", 0x30,
            )
        tk_app.main()
        return
    run_web_launcher(debug="--debug-web" in sys.argv)


if __name__ == "__main__":
    main()
