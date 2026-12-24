"""Desktop launcher and companion for Total War: ATTILA LLM AI."""

from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any

try:
    import winsound
except ImportError:  # pragma: no cover - non-Windows
    winsound = None  # type: ignore[assignment]

import app_paths
from ai_agent import model_catalog
from ai_agent.ollama_agent import client as ollama_client
from ai_agent.faction_ai import config
from ai_agent.faction_ai.faction_lore import get_faction_description
from game_controler.start_game_continue.launch_continue import is_attila_running
from . import overlay as overlay_mod
from . import profiles
from .worker import MAX_LINE, MAX_CHAT_TEXT

REPO_ROOT = app_paths.data_root()
CLI_DEFAULT = "CLI default"
INHERIT = "Inherit"

PROMPT_STARTER_TEMPLATE = """You are the ruler and supreme strategist of this faction.

Core doctrine:
- Expand steadily against vulnerable or hostile neighbors; never hoard idle gold while armies are under-strength or cities have profitable upgrades.
- Keep positive net income: balance new recruitment and building upgrades against upkeep.
- Concentrate field armies before assaulting defended walled cities, and finish sieges decisively.
- Use diplomacy pragmatically: trade and secure borders on quiet fronts while focusing military pressure on one primary theater at a time.
- Never invent faction keys, city keys, unit keys, or coordinates — use only exact values from the briefing.
"""


def action_states(phase: str) -> dict[str, bool]:
    return {
        "start": phase == "idle",
        "attach": phase == "idle",
        "pause": phase in ("watching", "paused"),
        "stop": phase in ("starting", "watching", "pausing", "paused", "recovery"),
        "recover": phase in ("watching", "paused", "recovery"),
        "send": phase == "watching",
    }


def describe_event(record: dict[str, Any]) -> str:
    event = record.get("event")
    prefix = " · ".join(
        value for value in (
            f"Turn {record['turn']}" if record.get("turn") is not None else "",
            str(record.get("faction_key") or ""),
        ) if value
    )
    if event == "turn_report":
        timing = record.get("held_seconds")
        model = [
            item["seconds"] for item in record.get("planning") or []
            if isinstance(item.get("seconds"), (int, float)) and not item.get("speculative_hit")
        ]
        details = [f"{record.get('valid_count', 0)} valid", f"{record.get('rejected_count', 0)} rejected"]
        if isinstance(timing, (int, float)):
            details.append(f"{timing:.1f}s held")
        if model:
            details.append(f"{sum(model):.1f}s total model calls")
        if record.get("speculative_hit"):
            details.append("speculative hit")
        spans = [
            span for span in record.get("timing") or []
            if isinstance(span.get("duration_ms"), (float, int)) and span.get("phase")
        ]
        if spans:
            slowest = max(spans, key=lambda span: span["duration_ms"])
            phase = slowest["phase"].replace("_", " ")
            details.append(f"{slowest['duration_ms'] / 1000:.1f}s {phase}")
        if record.get("summary"):
            details.append(record["summary"])
        if record.get("error"):
            details.append(record["error"])
        for order in record.get("orders") or []:
            details.append("  " + " — ".join(part for part in (order.get("type"), order.get("reason")) if part))
        message = " · ".join(details[:7]) + ("\n" + "\n".join(details[7:]) if len(details) > 7 else "")
    elif event == "orders_acknowledged":
        statuses = ", ".join(str(status) for status in record.get("acknowledgements") or [] if status)
        message = f"Orders acknowledged · {statuses}" if statuses else "Order validation complete"
    elif event == "error":
        message = record.get("error") or "Worker error"
    elif event == "planning_started":
        message = f"Planning with {record.get('agent')} / {record.get('model') or CLI_DEFAULT}"
    elif event == "popup_wait":
        message = f"Resolve {record.get('popup')} in Attila"
    elif event == "diplomacy_decision":
        verdict = "Accept" if record.get("accepted") else "Decline"
        terms = []
        for label, key in (("Proposer pays", "offer_gold"), ("Recipient pays", "demand_gold")):
            amount = record.get(key)
            if type(amount) is int and amount > 0:
                terms.append(f"{label} {amount:,} gold")
        message = " · ".join(("Treaty verdict", verdict, *terms, record.get("reason") or "Reason unavailable"))
    elif event in ("turn_released", "stopped", "recovered"):
        message = f"{event.replace('_', ' ').title()} · {record.get('release_status') or 'unknown'}"
    elif event == "session":
        fields = [record.get("phase", "").title(), record.get("release_status"), record.get("reason")]
        message = " · ".join(str(field) for field in fields if field)
    elif event == "campaign_memory_archived":
        message = f"Previous campaign memory and chat archived at {record['path']}"
    elif event == "local_models_unloaded":
        message = "Freed GPU memory · unloaded " + ", ".join(str(m) for m in record.get("models") or [])
    elif event in ("pruned_dead_factions", "courts_eliminated"):
        message = "Eliminated faction(s) · " + ", ".join(str(k) for k in record.get("factions") or [])
    elif event == "rivals_changed":
        message = (f"AI rivals changed · destroyed: {', '.join(record.get('lost') or []) or 'none'}"
                   f" · new: {', '.join(record.get('joined') or []) or 'none'}")
    elif event == "ai_unavailable":
        message = f"{record.get('agent')} unavailable · Attila plays {len(record.get('factions') or [])} faction(s) until {record.get('until')} · {record.get('reason')}"
    elif event == "turn_skipped":
        message = f"Turn skipped · {record.get('faction_key')} · {record.get('reason')}"
    elif event == "ai_available":
        message = f"Trying the AI again · {', '.join(record.get('factions') or [])}"
    elif event == "save_backed_up":
        message = f"Save backup · {record['path']}"
    elif event in ("hold_armed", "turn_held", "ready", "install_complete", "uninstall_complete"):
        message = event.replace("_", " ").title()
    else:
        return ""
    return f"{prefix} · {message}" if prefix else str(message)


def command_line(command: dict[str, Any]) -> str:
    line = json.dumps(command, ensure_ascii=False, allow_nan=False) + "\n"
    if len(line.encode("utf-8")) > MAX_LINE:
        raise ValueError("The launcher request is too large.")
    return line


class Tooltip:
    """Small hover tip for a widget (shown after a short delay, hidden on leave/click)."""

    def __init__(self, widget: tk.Misc, text: str, *, delay_ms: int = 350, wrap: int = 340) -> None:
        self.widget, self.text, self.delay_ms, self.wrap = widget, text, delay_ms, wrap
        self.tip: tk.Toplevel | None = None
        self.after_id: str | None = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _event: Any = None) -> None:
        self._cancel()
        self.after_id = self.widget.after(self.delay_ms, self._show)

    def _cancel(self) -> None:
        if self.after_id is not None:
            try:
                self.widget.after_cancel(self.after_id)
            except tk.TclError:
                pass
            self.after_id = None

    def _show(self) -> None:
        self.after_id = None
        if self.tip is not None or not self.widget.winfo_exists():
            return
        x = self.widget.winfo_rootx() + 12
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        tip = tk.Toplevel(self.widget)
        tip.wm_overrideredirect(True)
        tip.wm_geometry(f"+{x}+{y}")
        tk.Label(
            tip, text=self.text, justify="left", wraplength=self.wrap,
            background="#2b333d", foreground="#f3ede0", relief="solid", borderwidth=1,
            font=("Segoe UI", 9), padx=8, pady=5,
        ).pack()
        self.tip = tip

    def _hide(self, _event: Any = None) -> None:
        self._cancel()
        if self.tip is not None:
            try:
                self.tip.destroy()
            except tk.TclError:
                pass
            self.tip = None


INFO_MARK = " ⓘ"

# Hover help for Settings / Advanced (keyed by the profile/setting variable name).
SETTING_HELP: dict[str, str] = {
    "game_root": "Your Total War: ATTILA folder (where Attila.exe is). The bridge is installed here.",
    "save_dir": "Folder with your Attila save games. Used to pick the save for 'Play (Launch Attila)'.",
    "campaign_folder": "Campaign the bridge scripts are installed into. MK1212 and vanilla Grand Campaign use main_attila.",
    "player": "Your (human) faction key. Leave blank and it is detected from the open campaign.",
    "quick_pick": "Pick a provider + model + thinking level in one step from the models your CLIs reported.",
    "agent": (
        "Which AI runs the factions: agy (Antigravity), codex or claude (Claude Code) use your existing login; "
        "ollama runs free local models on your own PC (the Ollama app must be running); "
        "player2 uses your free Player2 account (install the Player2 app from player2.game and sign in)."
    ),
    "model": (
        "Model used by factions that have no model of their own. 'CLI default' lets the app choose. "
        "Ollama: pick one of your installed models (bigger = smarter but slower). "
        "Player2: 'CLI default' = the model you picked in the Player2 app (each turn uses some of your daily Player2 credits)."
    ),
    "thinking": (
        "How long the model thinks before answering. Low is fast and cheap; high is smarter but slower and uses more tokens. "
        "Ollama: none = no thinking (fastest); CLI default = the model's own default (can think for a long time)."
    ),
    "prompt": "Personality used by factions that have no personality of their own.",
    "ollama_num_ctx": (
        "Ollama only: how many tokens the local model can read at once (always the same size, so the model "
        "is not reloaded between turns). 32K (recommended) fits every measured turn prompt (up to ~18K tokens "
        "for big empires, plus room for the reply). 16K only fits small factions. 64K/128K need much more "
        "VRAM — Attila shares your GPU. If a prompt does not fit, the turn reports it instead of cutting it."
    ),
    "emperor_preset": "Model for the periodic strategic review (a deeper big-picture plan). 'Off' disables it.",
    "imperial_mode": (
        "How a growing empire is handled.\n"
        "auto (recommended): one AI controls everything; from 12 regions it switches to hybrid.\n"
        "full: one AI always sees every region.\n"
        "hybrid: the AI runs border/crisis provinces, Attila's own AI runs calm interior ones.\n"
        "council: an Emperor plus several regional governors per turn. Uses MANY more tokens."
    ),
    "construction": (
        "Who builds in the LLM factions' cities.\n"
        "llm (default): the AI chooses buildings, repairs and demolitions.\n"
        "native: Attila's own AI builds as usual; the LLM skips construction and handles armies, "
        "recruitment, wars and diplomacy. Smaller prompts, fewer tokens. Works with any Large empires mode."
    ),
    "auto_battle": "When the AI attacks you: Off = you decide in Attila, autoresolve = fight automatically, retreat = always retreat.",
    "auto_diplomacy": "When an AI faction sends you an offer popup: Off = you decide, accept or decline automatically.",
    "turn_planning": (
        "current (recommended): each faction plans its whole turn live when its turn starts.\n"
        "building_shortlist: same, but the model only sees a short list of sensible buildings (fewer tokens).\n"
        "split_turn: while one faction plays, the next one prepares a short draft; its own turn then finishes faster."
    ),
    "strategic_plan_interval": "How often each faction makes a deeper big-picture plan (goals, wars, alliances).",
    "strategic_thinking": "Thinking level for that strategic plan. 'Match faction' uses the faction's own level.",
    "max_steps": "How many times the AI may look at the result of its orders and re-plan within one turn. More = smarter reactions, more tokens.",
    "overlay_hotkey": "Key that opens the Diplomatic Court overlay on top of Attila.",
    "backup": "Keep up to 5 rolling copies of the selected save before launching.",
    "interactive": "When a battle, dilemma or other popup appears for you, the AI waits until you resolve it.",
    "allow_vanilla": (
        "Safety check for 'Play (Launch Attila)': normally the launcher refuses to start if Attila's mod list "
        "is empty (e.g. MK1212 got disabled). Turn on only to play vanilla Attila/DLC with no mods."
    ),
    "lock_native_diplomacy": "Stops Attila's built-in AI from sending treaties for LLM factions, so the LLM alone decides their diplomacy.",
    "include_faction_lore": "Adds the faction's in-game description and ruler traits to the prompt so the AI stays in character.",
    "directed_movement": "Lets the AI give armies multi-turn goals (march to a city, join another army, stage a siege).",
    "parallel_fanout": (
        "While earlier factions play, fully pre-plan the next faction's turn and re-plan when its turn starts. "
        "Shorter waits, but the draft rarely matches the final state, so it mostly costs extra tokens."
    ),
    "fast_policy_diplomacy": "Free routine offers (trade, non-aggression, military access) are answered instantly by rules, without calling the AI.",
    "strategic_plan_async": "Compute the strategic plan in the background while you play your turn, so it does not slow AI turns.",
    "borderless_attila": "Switch Attila to borderless window mode when a session starts, so the F9 overlay can appear on top.",
    "debug_order_reasons": "Ask the AI to explain every order (for debugging). Uses more tokens.",
    "debug_keep_bridge_results": "Keep every bridge result file instead of cleaning old ones (for debugging).",
    "memory_limits": "How much each faction remembers and how much chat goes into its prompt. Defaults are fine for most campaigns.",
}

COUNCIL_WARNING = (
    "Council mode runs an Emperor plus several regional governors every turn.\n\n"
    "It uses MANY more tokens (several model calls per faction turn) and is slower. "
    "'auto' already switches big empires to hybrid.\n\nUse council anyway?"
)


class WorkerClient:
    def __init__(self) -> None:
        self.process: subprocess.Popen[str] | None = None
        self.events: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=512)
        self.commands: queue.Queue[str | None] = queue.Queue(maxsize=16)

    def _spawn(self) -> subprocess.Popen[str]:
        if self.process is not None and self.process.poll() is None:
            return self.process
        REPO_ROOT.mkdir(parents=True, exist_ok=True)
        proc = subprocess.Popen(
            app_paths.worker_command(),
            cwd=REPO_ROOT,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.process = proc
        commands: queue.Queue[str | None] = queue.Queue(maxsize=16)
        self.commands = commands

        def read_events() -> None:
            assert proc.stdout is not None
            with proc.stdout:
                for line in proc.stdout:
                    try:
                        record = json.loads(line)
                        if isinstance(record, dict):
                            self.events.put(record)
                    except ValueError:
                        self.events.put({"event": "error", "error": "Malformed worker event."})
            self.events.put({"event": "worker_exit", "code": proc.wait(), "process": proc})

        def drain_diagnostics() -> None:
            assert proc.stderr is not None
            with proc.stderr:
                for line in proc.stderr:
                    if "WARNING" in line or "Traceback" in line:
                        try:
                            self.events.put_nowait({"event": "diagnostic", "text": line.strip()[:1000]})
                        except queue.Full:
                            pass

        def write_commands() -> None:
            assert proc.stdin is not None
            try:
                with proc.stdin:
                    while proc.poll() is None:
                        try:
                            line = commands.get(timeout=0.3)
                        except queue.Empty:
                            continue
                        if line is None:
                            break
                        proc.stdin.write(line)
                        proc.stdin.flush()
            except OSError as exc:
                self.events.put({"event": "error", "error": f"Worker input closed: {exc}"})

        threading.Thread(target=read_events, daemon=True).start()
        threading.Thread(target=drain_diagnostics, daemon=True).start()
        threading.Thread(target=write_commands, daemon=True).start()
        return proc

    def send(self, command: dict[str, Any]) -> None:
        line = command_line(command)
        if self.process is None or self.process.poll() is not None:
            if command["cmd"] not in ("check", "scan", "install", "uninstall", "start", "attach"):
                raise OSError("The session worker is no longer running.")
            self._spawn()
        try:
            self.commands.put_nowait(line)
        except queue.Full as exc:
            raise OSError("The worker is busy. Try again after the current action.") from exc

    def close(self) -> None:
        proc = self.process
        if proc is not None and proc.poll() is None:
            while True:
                try:
                    self.commands.get_nowait()
                except queue.Empty:
                    break
            self.send({"cmd": "shutdown"})
            self.commands.put_nowait(None)


# Built-in starter profiles: vanilla ATTILA with automatic rivals, one per AI app.
# name -> (label, hint, (agent, model, thinking)). Users can save their own profiles next to these.
BUILTIN_PROFILES: dict[str, tuple[str, str, tuple[str, str | None, str | None]]] = {
    "vanilla-agy": ("Vanilla · agy (Gemini)",
                    "Vanilla ATTILA · agy / gemini-4-hydrogen-low (low thinking).",
                    ("agy", "gemini-4-hydrogen-low", "low")),
    "vanilla-codex": ("Vanilla · Codex",
                      "Vanilla ATTILA · codex / gpt-6.1-terra (medium thinking).",
                      ("codex", "gpt-6.1-terra", "medium")),
    "vanilla-claude": ("Vanilla · Claude",
                       "Vanilla ATTILA · claude / sonnet (medium thinking).",
                       ("claude", "sonnet", "medium")),
    "vanilla-ollama": ("Vanilla · Ollama (local)",
                       "Vanilla ATTILA · a free local model via Ollama (no thinking). "
                       "Pick one of your installed models in Settings if this one is missing.",
                       ("ollama", "qwen3.5:9b", "none")),
    "vanilla-player2": ("Vanilla · Player2 (free account)",
                        "Vanilla ATTILA · your free Player2 account "
                        "(the Player2 app must be running and signed in).",
                        ("player2", None, None)),
}
DEFAULT_PROFILE = "vanilla-agy"
PROFILE_LABELS = {name: label for name, (label, _hint, _ai) in BUILTIN_PROFILES.items()}
PRESET_HINTS = {name: hint for name, (_label, hint, _ai) in BUILTIN_PROFILES.items()}
# Built at runtime from the models each CLI reports (ai_agent/model_catalog.py); never hand-listed.
# label -> (agent, model, thinking). Mutated in place so existing references stay valid.
AI_LEVELS: dict[str, tuple[str, str | None, str | None]] = {}
MODEL_CACHE_FILE = app_paths.launcher_data_dir() / "model_cache.json"


def rebuild_ai_levels(catalog: dict[str, Any]) -> None:
    """Refill AI_LEVELS with one entry per discovered model and thinking level."""
    AI_LEVELS.clear()
    for agent in profiles.AGENTS:
        for info in model_catalog.models_for(catalog, agent):
            name = info.get("model")
            if not isinstance(name, str) or not name:
                continue
            for effort in info.get("efforts") or [None]:
                AI_LEVELS[f"{name} ({agent} · thinking: {effort or 'default'})"] = (agent, name, effort)
PERSONALITIES = {
    "archetype_legend_of_total_war.txt": "Legend of Total War",
    "archetype_trickster_schemer.txt": "Cunning Trickster",
    "austria_alpine_survivor.txt": "Austria Alpine Survivor",
    "lotr_erebor.txt": "Erebor",
}
BRIDGE_CHECKS = {"TWASE and auto-load", "Reader and writer campaign scripts", "Writer DLL"}
BG, PANEL, INSET, EDGE = "#181e25", "#222a33", "#191f27", "#36424e"
TEXT, MUTED, GOLD = "#f3ede0", "#b6c1ca", "#eac583"
BADGES = {
    "neutral": ("#303c49", "#d8e0e7"),
    "good": ("#233e36", "#a6e5c4"),
    "busy": ("#293e53", "#c2e0ff"),
    "warning": ("#493a25", "#ffdb9e"),
    "error": ("#512e34", "#ffc2c4"),
}
PHASE_LABELS = {
    "idle": ("Idle", "neutral"),
    "checking": ("Checking setup…", "busy"),
    "starting": ("Connecting to Attila…", "busy"),
    "watching": ("Running · LLM factions active", "good"),
    "pausing": ("Pausing…", "busy"),
    "paused": ("Paused", "warning"),
    "stopping": ("Stopping…", "busy"),
    "recovery": ("Controls need recovery", "error"),
}


def _title(value: str) -> str:
    return value.replace("_", " ").replace("-", " ").title()


def _personality(filename: str) -> str:
    return PERSONALITIES.get(filename, _title(Path(filename).stem))


def format_ai_assignment(ai: config.AISettings) -> str:
    """Format an AI assignment so exact model name, provider, and thinking effort are always clear."""
    model = ai.model or CLI_DEFAULT
    effort = ai.thinking or "default"
    return f"{model} ({ai.agent} · {effort})"


def _flash_taskbar_non_intrusive(root: tk.Tk) -> None:
    """Flash the Windows taskbar icon subtly without stealing focus from fullscreen games."""
    if os.name != "nt":
        return
    try:
        hwnd = int(root.winfo_id())
        user32 = ctypes.windll.user32
        parent = user32.GetParent(hwnd)
        target = parent or hwnd

        class _FLASHWINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", ctypes.c_uint),
                ("hwnd", ctypes.c_void_p),
                ("dwFlags", ctypes.c_uint),
                ("uCount", ctypes.c_uint),
                ("dwTimeout", ctypes.c_uint),
            ]

        info = _FLASHWINFO(ctypes.sizeof(_FLASHWINFO), target, 0x00000002 | 0x0000000C, 3, 0)
        user32.FlashWindowEx(ctypes.byref(info))
    except Exception:  # noqa: BLE001
        pass


def _profile_template(name: str) -> dict[str, Any]:
    """Starter profile (vanilla ATTILA, Western Roman Empire on one AI app); other names load from disk."""
    if name in BUILTIN_PROFILES:
        agent, model, thinking = BUILTIN_PROFILES[name][2]
        return {
            **profiles.builtin_profile("custom"),
            "name": name,
            "player": None,
            "allow_vanilla": True,
            "watched": ["att_fact_western_roman_empire"],
            "ai": {"agent": agent, "model": model, "thinking": thinking},
            "prompt": config.UNIVERSAL_PROMPT_NAME,
            "factions": {},
        }
    return profiles.load_profile(name)


def _theme(root: tk.Tk) -> None:
    root.configure(background=BG)
    root.option_add("*TCombobox*Listbox.background", INSET)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", "#3a536a")
    root.option_add("*TCombobox*Listbox.font", ("Segoe UI", 10))
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=BG, foreground=TEXT, font=("Segoe UI", 10),
                    bordercolor=EDGE, darkcolor=EDGE, lightcolor=EDGE, focuscolor=GOLD)
    style.configure("Card.TFrame", background=PANEL, borderwidth=1, relief="solid")
    style.configure("CardInner.TFrame", background=PANEL, borderwidth=0, relief="flat")
    style.configure("TLabel", background=BG)
    style.configure("Muted.TLabel", foreground=MUTED)
    style.configure("ErrorStatus.TLabel", background=BG, foreground="#ffc2c4")
    style.configure("WarnStatus.TLabel", background=BG, foreground="#ffdb9e")
    style.configure("Warn.TLabel", background=PANEL, foreground="#ffdb9e", font=("Segoe UI", 9))
    style.configure("Title.TLabel", font=("Segoe UI", 20, "bold"))
    style.configure("Heading.TLabel", font=("Segoe UI", 15, "bold"))
    for name, color, size, weight in (
        ("Card", TEXT, 10, "normal"), ("Hint", MUTED, 10, "normal"),
        ("Section", TEXT, 12, "bold"), ("Step", GOLD, 11, "bold"),
    ):
        style.configure(f"{name}.TLabel", background=PANEL, foreground=color, font=("Segoe UI", size, weight))
    for name, (background, foreground) in BADGES.items():
        style.configure(f"{name}.Badge.TLabel", background=background, foreground=foreground,
                        padding=(9, 4), anchor="center", font=("Segoe UI", 9, "bold"))

    style.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(0, 0, 0, 5))
    style.configure("TNotebook.Tab", background=PANEL, foreground=MUTED, padding=(18, 8))
    style.map("TNotebook.Tab", background=[("selected", "#394450"), ("active", "#303a45")],
              foreground=[("selected", GOLD)])
    style.configure("TButton", background="#303c49", foreground=TEXT, padding=(10, 5), relief="flat", width=0)
    style.map("TButton", background=[("disabled", PANEL), ("pressed", "#465b70"), ("active", "#405163")],
              foreground=[("disabled", "#929da8")])
    style.configure("Danger.TButton", background="#512e34", foreground="#ffc2c4", padding=(10, 5), relief="flat", width=0)
    style.map("Danger.TButton", background=[("disabled", PANEL), ("pressed", "#6c3a43"), ("active", "#63363e")],
              foreground=[("disabled", "#929da8")])
    for name in ("Primary", "Launch"):
        style.configure(f"{name}.TButton", background=GOLD, foreground=INSET,
                        padding=(16, 8 if name == "Primary" else 11), font=("Segoe UI", 10, "bold"))
        style.map(f"{name}.TButton", background=[("disabled", PANEL), ("pressed", "#d6aa63"), ("active", "#ffdb9e")])
    style.configure("Attach.TButton", background="#303c49", foreground=TEXT, padding=(16, 11), font=("Segoe UI", 10, "bold"))
    style.map("Attach.TButton", background=[("disabled", PANEL), ("pressed", "#465b70"), ("active", "#405163")],
              foreground=[("disabled", "#929da8")])
    style.configure("TCheckbutton", background=BG, indicatorbackground=INSET, padding=(0, 4))
    style.map("TCheckbutton", background=[("active", BG)],
              indicatorbackground=[("selected", "#927649"), ("active", "#364554")])
    for name in ("TEntry", "TCombobox", "TSpinbox"):
        style.configure(name, fieldbackground=INSET, foreground=TEXT, insertcolor=TEXT, padding=(7, 6))
        style.map(name, fieldbackground=[("readonly", INSET), ("disabled", PANEL)], foreground=[("disabled", "#929da8")])
    style.configure("TCombobox", background="#303c49", arrowcolor=TEXT,
                    selectforeground=TEXT, selectbackground="#3a536a")
    style.configure("TSpinbox", background="#303c49", arrowcolor=TEXT,
                    selectforeground=TEXT, selectbackground="#3a536a")
    style.configure("Treeview", background=INSET, fieldbackground=INSET, foreground=TEXT, rowheight=29)
    style.configure("Treeview.Heading", background=PANEL, foreground=MUTED, relief="flat",
                    font=("Segoe UI", 9, "bold"), padding=(6, 5))
    style.map("Treeview", background=[("selected", "#354e64")], foreground=[("selected", TEXT)])
    style.configure("Vertical.TScrollbar", background="#3b4652", troughcolor=INSET, arrowcolor=MUTED)
    style.configure("Horizontal.TScrollbar", background="#3b4652", troughcolor=INSET, arrowcolor=MUTED)


class Launcher:
    def __init__(self, root: tk.Tk, *, auto_poll: bool = True) -> None:
        self.root = root
        self.auto_poll = auto_poll
        self.client = WorkerClient()
        self.phase = "idle"
        self.closing = False
        self.raw: dict[str, Any] = {}
        self.saved_snapshot: str = ""
        self.choices = profiles.cached_factions()
        self.choices_live_scanned = False
        self.scanned_player: str | None = None
        self.scanned_campaign: str | None = None
        self.faction_names = profiles.cached_faction_names()
        self.active_courts: list[str] = []
        self.histories: dict[str, list[dict[str, Any]]] = {}
        self.unread: dict[str, int] = {}
        self.awaiting_reply: set[str] = set()
        self.dead_courts: set[str] = set()
        self.chat_sound_enabled = tk.BooleanVar(value=True)
        self.chat_messages: list[dict[str, Any]] | None = None
        self.pending_message: str | None = None
        self.chat_poll_index = 0
        self.all_faction_display_values: list[str] = []
        self.vars: dict[str, tk.Variable] = {}
        self.buttons: dict[str, ttk.Button] = {}
        self.setup_buttons: list[ttk.Button] = []
        self.header_controls: dict[str, ttk.Button] = {}
        self.profile_name = tk.StringVar()
        self.profile_display = tk.StringVar()
        self.profile_hint = tk.StringVar()
        self.status = tk.StringVar()
        self.choice_status = tk.StringVar(
            value="Tip: Open Attila (any mod!) and click 'Scan Running Game' to load its exact faction list."
        )
        self.readiness = tk.StringVar(value="Checking setup…")
        self.attila_state_var = tk.StringVar(value="Attila: Checking…")
        self.mods_state_var = tk.StringVar(value="Active mods: —")
        self.mismatch_warning_var = tk.StringVar(value="")
        self.attila_running = False
        self.active_mod_info: dict[str, Any] = {"mod_family": "custom", "is_vanilla": False, "packs": [], "summary": "—"}
        self._env_poll_inflight = False
        self.custom_emperor_label: str | None = None
        self.model_catalog: dict[str, Any] = model_catalog.load_cache(MODEL_CACHE_FILE)
        rebuild_ai_levels(self.model_catalog)
        self.model_status = tk.StringVar(value=self._model_status_text())
        self._models_refreshing = False
        self._model_picker_refreshers: list[Any] = []
        self.turn_display = tk.StringVar(value="Turn —")
        self.phase_display = tk.StringVar()
        self.court = tk.StringVar()
        self.turn_faction: str | None = None
        self.thinking_faction: str | None = None
        self.popup_waiting = False
        self.session_error = False
        self.feed_events: list[dict[str, Any]] = []
        self.setup_request: str | None = None
        self.check_after: str | None = None
        self.check_profile: str | None = None
        self.checked_profile: str | None = None
        self.checks: list[dict[str, Any]] = []
        self.check_error = ""
        self.advanced: tk.Toplevel | None = None
        self.settings_detail = tk.StringVar()
        self.current_save_dir = ""
        self.pill_state: tuple[Any, ...] = ()

        # Prompt editor state
        self.prompt_filter_var = tk.StringVar()
        self.prompt_selected_file: str | None = None
        self.prompt_loaded_text: str = ""
        self.prompt_title_var = tk.StringVar(value="Select a prompt to view or edit")
        self.prompt_meta_var = tk.StringVar(value="")
        self.prompt_dirty_var = tk.StringVar(value="")

        _theme(root)
        self.root.title("ATTILA LLM AI")
        self.root.geometry("1120x800")
        self.root.minsize(940, 720)
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        shell = ttk.Frame(root, padding=(18, 12))
        shell.pack(fill="both", expand=True)
        self._build_header(shell)
        self.tabs = ttk.Notebook(shell)
        self.tabs.pack(fill="both", expand=True)
        self.setup_tab = self._tab("Play")
        self.prompts_tab = self._tab("Prompts")
        self.live_tab = self._tab("Campaign Feed")
        self.chat_tab = self._tab("Diplomacy Chat")
        self.tabs.bind("<<NotebookTabChanged>>", self._tab_changed)
        self._build_setup()
        self._build_prompts()
        self._build_live()
        self._build_chat()
        self._hotkey_event = threading.Event()
        self.overlay = overlay_mod.DiplomacyOverlay(
            self.root,
            on_select_court=self._overlay_select_court,
            on_send=self._overlay_send,
            on_borderless=self._apply_borderless,
            hotkey_label_fn=self._overlay_hotkey_label,
        )
        self.hotkey = overlay_mod.GlobalHotkey(self._hotkey_event.set)
        self._profile_names()
        try:
            self._load(DEFAULT_PROFILE)
        except (OSError, ValueError, TypeError) as exc:
            self._fill_profile(profiles.builtin_profile())
            self.status.set(str(exc))
        self._refresh_prompt_list()
        self._refresh_env_indicators()
        self._set_buttons()
        self._update_session_display()
        if self.auto_poll:
            self.root.after(50, self._drain)
            self.root.after(700, self._poll_chat)
            self.root.after(3000, self._poll_attila_status)
            self.root.after(200, self._refresh_models)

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

    def _refresh_models(self) -> None:
        """Ask every installed CLI for its models in the background (no prompts, no quota)."""
        if self._models_refreshing:
            return
        self._models_refreshing = True
        self.model_status.set("Models · checking " + ", ".join(profiles.AGENTS) + "…")

        def work() -> None:
            fresh = model_catalog.discover_all()

            def apply() -> None:
                self._models_refreshing = False
                if self.closing:
                    return
                self.model_catalog = model_catalog.merge_catalog(self.model_catalog, fresh)
                try:
                    model_catalog.save_cache(MODEL_CACHE_FILE, self.model_catalog)
                except OSError:
                    pass
                rebuild_ai_levels(self.model_catalog)
                self.model_status.set(self._model_status_text())
                alive = []
                for refresh in self._model_picker_refreshers:
                    try:
                        refresh()
                        alive.append(refresh)
                    except tk.TclError:
                        pass
                self._model_picker_refreshers = alive
                if hasattr(self, "roster"):
                    self._refresh_roster(self._selected_faction())

            try:
                self.root.after(0, apply)
            except (tk.TclError, RuntimeError):
                self._models_refreshing = False

        threading.Thread(target=work, daemon=True).start()

    def _bind_model_pickers(
        self,
        provider: tk.StringVar,
        model: tk.StringVar,
        thinking: tk.StringVar,
        model_widget: ttk.Combobox,
        thinking_widget: ttk.Combobox,
        *,
        thinking_extra: tuple[str, ...] = (CLI_DEFAULT,),
        provider_fallback: Any = None,
    ) -> Any:
        """Fill model and thinking dropdowns from what the chosen provider's CLI reports."""

        def agent() -> str:
            value = provider.get()
            if value in profiles.AGENTS:
                return value
            return provider_fallback() if callable(provider_fallback) else str(self.vars["agent"].get())

        def current_model() -> str | None:
            value = model.get().strip()
            return None if value in ("", CLI_DEFAULT) else value

        def refresh(*_: Any) -> None:
            names = [m["model"] for m in model_catalog.models_for(self.model_catalog, agent()) if m.get("model")]
            # Ollama has no default model: only installed models are offered.
            choices = tuple(names) if agent() == "ollama" else (CLI_DEFAULT, *names)
            model_widget.configure(values=choices, state="readonly" if names else "normal")
            efforts = model_catalog.efforts_for(self.model_catalog, agent(), current_model())
            thinking_widget.configure(values=(*thinking_extra, *efforts))

        def on_model(_event: Any = None) -> None:
            refresh()
            efforts = model_catalog.efforts_for(self.model_catalog, agent(), current_model())
            if len(efforts) == 1:
                thinking.set(efforts[0])
            elif current_model() and efforts and thinking.get() not in (*thinking_extra, *efforts):
                thinking.set(thinking_extra[0] if thinking_extra else efforts[0])

        last_provider = [provider.get()]

        def on_provider(*_: Any) -> None:
            try:
                refresh()
                switched = provider.get() != last_provider[0]
                last_provider[0] = provider.get()
                installed = [m["model"] for m in model_catalog.models_for(self.model_catalog, "ollama")]
                known = {ollama_client.normalize_model_name(n) for n in installed}
                current = current_model()
                if (switched and provider.get() == "ollama" and installed
                        and (current is None or ollama_client.normalize_model_name(current) not in known)):
                    # A model name from another provider (e.g. "sonnet") is never valid for Ollama.
                    model.set(installed[0])
                    on_model()
                    if thinking.get() in thinking_extra and "none" in model_catalog.efforts_for(
                            self.model_catalog, "ollama", installed[0]):
                        thinking.set("none")
            except tk.TclError:
                pass

        model_widget.bind("<<ComboboxSelected>>", on_model, add="+")
        trace_id = provider.trace_add("write", on_provider)

        def forget(_event: Any = None) -> None:
            try:
                provider.trace_remove("write", trace_id)
            except (tk.TclError, ValueError):
                pass

        model_widget.bind("<Destroy>", forget, add="+")
        refresh()
        self._model_picker_refreshers.append(refresh)
        return refresh

    def _build_header(self, shell: ttk.Frame) -> None:
        top = ttk.Frame(shell)
        top.pack(fill="x", pady=(0, 7))
        top.columnconfigure(0, weight=1)
        ttk.Label(top, text="ATTILA LLM AI", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Button(top, text="Settings / Advanced…", command=self._open_settings).grid(
            row=0, column=2, sticky="e", padx=(12, 0),
        )
        self.header_actions = ttk.Frame(top)
        self.header_actions.grid(row=0, column=1, sticky="e")
        self._build_controls(self.header_actions, self.header_controls)

        status_row = ttk.Frame(top)
        status_row.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(5, 0))
        self.header_badge = ttk.Label(status_row, textvariable=self.phase_display)
        self.header_badge.pack(side="left", padx=(0, 12))
        self.notice_label = ttk.Label(status_row, textvariable=self.status, style="Muted.TLabel", anchor="e", justify="right")
        self.notice_label.pack(side="right", fill="x", expand=True)
        status_row.bind("<Configure>", lambda event: self.notice_label.configure(wraplength=max(260, event.width - 260)))

    def _set_status(self, message: str, *, tone: str = "muted") -> None:
        self.status.set(message)
        style = {"error": "ErrorStatus.TLabel", "warn": "WarnStatus.TLabel"}.get(tone, "Muted.TLabel")
        self.notice_label.configure(style=style)

    def _tab(self, label: str) -> ttk.Frame:
        frame = ttk.Frame(self.tabs, padding=(0, 3, 0, 0))
        self.tabs.add(frame, text=label)
        return frame

    def _section(self, number: int, title: str, hint: str) -> ttk.Frame:
        card = ttk.Frame(self.setup_tab, style="Card.TFrame", padding=(14, 8))
        card.grid(row=number - 1, column=0, sticky="nsew", pady=(0, 7))
        heading = ttk.Frame(card, style="CardInner.TFrame")
        heading.pack(fill="x")
        ttk.Label(heading, text=number, style="Step.TLabel").pack(side="left", padx=(0, 10))
        ttk.Label(heading, text=title, style="Section.TLabel").pack(side="left")
        ttk.Label(card, text=hint, style="Hint.TLabel").pack(anchor="w", pady=(1, 4))
        return card

    def _field(
        self, parent: ttk.Frame, row: int, col: int, label: str, var: tk.Variable,
        choices: tuple[str, ...] | None = None, *, editable: bool = False, card: bool = False,
        info: str | None = None,
    ) -> ttk.Entry | ttk.Combobox:
        style = "Card.TLabel" if card else "TLabel"
        label_widget = ttk.Label(parent, text=label + (INFO_MARK if info else ""), style=style)
        label_widget.grid(row=row, column=col, sticky="w", padx=(0, 8), pady=2)
        if choices is None:
            widget = ttk.Entry(parent, textvariable=var, width=18)
        else:
            widget = ttk.Combobox(parent, textvariable=var, values=choices, width=18,
                                  state="normal" if editable else "readonly")
        widget.grid(row=row, column=col + 1, sticky="ew", pady=2, padx=(0, 8))
        if info:
            Tooltip(label_widget, info)
        return widget

    def _build_setup(self) -> None:
        self.setup_tab.columnconfigure(0, weight=1)
        self.setup_tab.rowconfigure(1, weight=1)
        for name in (
            "game_root", "save_dir", "save_name", "campaign_folder", "player", "agent",
            "model", "thinking", "imperial_mode", "construction", "auto_battle", "auto_diplomacy", "prompt",
            "emperor_preset", "turn_planning", "strategic_plan_interval", "strategic_thinking", "max_steps",
            "overlay_hotkey", "ollama_num_ctx",
        ):
            self.vars[name] = tk.StringVar()
        for name in (
            "backup", "interactive", "allow_vanilla", "lock_native_diplomacy",
            "include_faction_lore", "directed_movement",
            "parallel_fanout", "fast_policy_diplomacy",
            "strategic_plan_async",
            "debug_order_reasons", "debug_keep_bridge_results",
            "borderless_attila",
        ):
            self.vars[name] = tk.BooleanVar()

        campaign = self._section(
            1,
            "Choose profile & connection source",
            "To launch Attila from here, pick a save (your current mod list is used). Attila already open on any mod? Skip the save: Scan Running Game, then Attach.",
        )
        fields = ttk.Frame(campaign, style="CardInner.TFrame")
        fields.pack(fill="x")
        fields.columnconfigure(1, weight=1)
        fields.columnconfigure(5, weight=2)
        self.profile_picker = self._field(fields, 0, 0, "Setup Profile", self.profile_display, (), card=True)
        self.profile_picker.bind("<<ComboboxSelected>>", lambda _: self._load_selected())
        self.save_profile_btn = ttk.Button(fields, text="Save", command=self._save_current_profile)
        self.save_profile_btn.grid(row=0, column=2, padx=(0, 4))
        ttk.Button(fields, text="Save As…", command=self._save_profile_as).grid(row=0, column=3, padx=(0, 10))
        self.save_picker = self._field(fields, 0, 4, "Save (Launch only)", self.vars["save_name"], (), card=True)
        self.save_picker.bind("<<ComboboxSelected>>", lambda _: self._on_save_selected())
        ttk.Button(fields, text="Refresh", command=self._refresh_and_check).grid(row=0, column=6)

        ttk.Label(campaign, textvariable=self.profile_hint, style="Hint.TLabel").pack(anchor="w", pady=(3, 0))

        # Live environment & readiness bar (dedicated row so fix buttons never clip)
        ready_row = ttk.Frame(campaign, style="CardInner.TFrame")
        ready_row.pack(fill="x", pady=(6, 0))
        self.attila_badge = ttk.Label(ready_row, textvariable=self.attila_state_var, style="neutral.Badge.TLabel")
        self.attila_badge.pack(side="left", padx=(0, 6))
        self.mods_badge = ttk.Label(ready_row, textvariable=self.mods_state_var, style="neutral.Badge.TLabel")
        self.mods_badge.pack(side="left", padx=(0, 6))
        self.ready_badge = ttk.Label(ready_row, textvariable=self.readiness, style="neutral.Badge.TLabel")
        self.ready_badge.pack(side="left")
        self.fix_bridge = ttk.Button(ready_row, text="Fix / Install Bridge", command=lambda: self._setup_action("install"))
        self.setup_buttons.append(self.fix_bridge)
        self.enable_vanilla_btn = ttk.Button(
            ready_row, text="Allow Vanilla / Empty Mods", command=self._enable_vanilla_quick
        )

        self.mismatch_label = ttk.Label(campaign, textvariable=self.mismatch_warning_var, style="Warn.TLabel")
        self.mismatch_label.pack(anchor="w", pady=(3, 0))
        self.mismatch_label.pack_forget()

        factions = self._section(
            2,
            "Factions controlled by the LLM",
            "Add the factions the LLM should play. Double-click one to change its personality or AI model.",
        )
        ttk.Label(factions, textvariable=self.choice_status, style="Hint.TLabel").pack(side="bottom", anchor="w")
        roster_actions = ttk.Frame(factions, style="CardInner.TFrame")
        roster_actions.pack(side="bottom", fill="x", pady=(4, 2))
        roster_add = ttk.Frame(factions, style="CardInner.TFrame")
        roster_add.pack(side="bottom", fill="x", pady=(6, 0))
        roster_frame = ttk.Frame(factions, style="CardInner.TFrame")
        roster_frame.pack(fill="both", expand=True)
        self.roster = ttk.Treeview(
            roster_frame,
            show="headings",
            height=4,
            selectmode="browse",
            columns=("faction", "personality", "level", "match"),
        )
        for name, label, width, stretch in (
            ("faction", "Faction", 255, True),
            ("personality", "Prompt", 200, True),
            ("level", "AI Model", 200, False),
            ("match", "Open Game Status", 135, False),
        ):
            self.roster.heading(name, text=label, anchor="w")
            self.roster.column(name, width=width, minwidth=95, stretch=stretch)
        self.roster.tag_configure("odd", background="#1e252e")
        self.roster.tag_configure("invalid", foreground="#ffb3b6")
        self.roster.tag_configure("ok", foreground="#a6e5c4")
        scroll = ttk.Scrollbar(roster_frame, orient="vertical", command=self.roster.yview)
        self.roster.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.roster.pack(side="left", fill="both", expand=True)
        self.roster.bind("<Double-1>", lambda _: self._edit_faction())
        self.roster.bind("<Return>", lambda _: self._edit_faction())
        self.roster.bind("<<TreeviewSelect>>", lambda _: self._update_assign_prompt_label())

        self.auto_rivals_var = tk.BooleanVar()
        self.auto_rivals_box = ttk.Checkbutton(
            roster_add, variable=self.auto_rivals_var, command=self._on_auto_rivals_toggle,
        )
        self.auto_rivals_box.grid(row=1, column=0, columnspan=5, sticky="w", pady=(6, 0))

        # Row 1: Search & add / Discover / Auto-pick factions
        roster_add.columnconfigure(1, weight=1)
        ttk.Label(roster_add, text="Search faction", style="Card.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.new_faction = tk.StringVar()
        self.faction_picker = ttk.Combobox(roster_add, textvariable=self.new_faction, width=28)
        self.faction_picker.grid(row=0, column=1, sticky="ew")
        self.faction_picker.bind("<KeyRelease>", self._filter_faction_picker)
        self.faction_picker.bind("<Return>", lambda _: self._add_faction())
        ttk.Button(roster_add, text="Add Faction", command=self._add_faction).grid(row=0, column=2, padx=(6, 0))
        ttk.Button(roster_add, text="Pick N Factions…", command=self._open_random_factions_dialog).grid(row=0, column=3, padx=(6, 0))
        scan_btn = ttk.Button(roster_add, text="Scan Running Game", command=lambda: self._setup_action("scan"))
        scan_btn.grid(row=0, column=4, padx=(6, 0))
        self.setup_buttons.append(scan_btn)

        # Row 2: Edit / Reorder / Randomize on left; contextual Remove Invalid & AI Memory on right
        for label, action in (
            ("Edit Faction", self._edit_faction),
            ("Remove", self._remove_faction),
            ("↑", lambda: self._move_faction(-1)),
            ("↓", lambda: self._move_faction(1)),
            ("Randomize Prompts", self._randomize_roster_prompts),
        ):
            ttk.Button(roster_actions, text=label, command=action).pack(side="left", padx=(0, 5))
        ttk.Checkbutton(
            roster_actions,
            text="Include faction lore & ruler profile",
            variable=self.vars["include_faction_lore"],
            command=self._on_lore_toggle,
        ).pack(side="left", padx=(10, 0))
        ttk.Button(roster_actions, text="AI Memory…", command=self._open_memory_dialog).pack(side="right")
        self.remove_invalid_btn = ttk.Button(
            roster_actions, text="Remove Invalid", style="Danger.TButton", command=self._remove_invalid_factions
        )

        actions = self._section(
            3,
            "Start ATTILA LLM AI",
            "Play (Launch Attila) opens Attila with the selected save. Attach connects to a campaign that is already open (any mod).",
        )
        action_row = ttk.Frame(actions, style="CardInner.TFrame")
        action_row.pack(fill="x")
        for name, label, style in (
            ("start", "Play (Launch Attila)", "Launch.TButton"),
            ("attach", "Attach to Running Game", "Attach.TButton"),
        ):
            button = ttk.Button(action_row, text=label, command=lambda cmd=name: self._setup_action(cmd), style=style)
            button.pack(side="left", padx=(0, 7))
            self.buttons[name] = button
        self._build_controls(action_row, self.buttons)

    def _build_prompts(self) -> None:
        layout = ttk.Frame(self.prompts_tab)
        layout.pack(fill="both", expand=True)
        layout.rowconfigure(0, weight=1)
        layout.columnconfigure(1, weight=1)

        sidebar = ttk.Frame(layout, style="Card.TFrame", padding=(10, 10))
        sidebar.grid(row=0, column=0, sticky="ns", padx=(0, 12))
        ttk.Label(sidebar, text="Prompt Library", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            sidebar,
            text="View, edit, or create AI personalities.\nUniversal prompts work on any mod.",
            style="Hint.TLabel",
        ).pack(anchor="w", pady=(2, 6))

        filter_row = ttk.Frame(sidebar, style="CardInner.TFrame")
        filter_row.pack(fill="x", pady=(0, 6))
        ttk.Label(filter_row, text="Filter", style="Card.TLabel").pack(side="left", padx=(0, 6))
        filter_entry = ttk.Entry(filter_row, textvariable=self.prompt_filter_var, width=22)
        filter_entry.pack(side="left", fill="x", expand=True)
        self.prompt_filter_var.trace_add("write", lambda *_: self._refresh_prompt_list(keep_selected=True))

        list_frame = ttk.Frame(sidebar, style="CardInner.TFrame")
        list_frame.pack(fill="both", expand=True)
        self.prompt_tree = ttk.Treeview(
            list_frame, show="headings", selectmode="browse", columns=("name", "kind"), height=14
        )
        self.prompt_tree.heading("name", text="Prompt", anchor="w")
        self.prompt_tree.heading("kind", text="Type", anchor="w")
        self.prompt_tree.column("name", width=185, minwidth=140, stretch=True)
        self.prompt_tree.column("kind", width=78, minwidth=70, stretch=False)
        self.prompt_tree.tag_configure("odd", background="#1e252e")
        scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.prompt_tree.yview)
        self.prompt_tree.configure(yscrollcommand=scroll.set)
        self.prompt_tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.prompt_tree.bind("<<TreeviewSelect>>", self._on_prompt_selected)

        side_btns = ttk.Frame(sidebar, style="CardInner.TFrame")
        side_btns.pack(fill="x", pady=(8, 0))
        ttk.Button(side_btns, text="+ New", command=self._new_prompt).pack(side="left", padx=(0, 4))
        ttk.Button(side_btns, text="Duplicate", command=self._duplicate_prompt).pack(side="left", padx=(0, 4))
        self.delete_prompt_btn = ttk.Button(side_btns, text="Delete", style="Danger.TButton", command=self._delete_prompt)
        self.delete_prompt_btn.pack(side="right")

        editor_panel = ttk.Frame(layout)
        editor_panel.grid(row=0, column=1, sticky="nsew")
        top_row = ttk.Frame(editor_panel)
        top_row.pack(fill="x")
        ttk.Label(top_row, textvariable=self.prompt_title_var, style="Heading.TLabel").pack(side="left")
        self.prompt_dirty_badge = ttk.Label(top_row, textvariable=self.prompt_dirty_var, style="warning.Badge.TLabel")
        ttk.Label(editor_panel, textvariable=self.prompt_meta_var, style="Muted.TLabel").pack(anchor="w", pady=(2, 8))

        text_frame = ttk.Frame(editor_panel)
        text_frame.pack(fill="both", expand=True)
        self.prompt_editor = tk.Text(
            text_frame,
            wrap="word",
            undo=True,
            padx=12,
            pady=10,
            background=INSET,
            foreground=TEXT,
            insertbackground=GOLD,
            selectbackground="#3a536a",
            selectforeground=TEXT,
            font=("Consolas", 10),
            relief="flat",
            highlightthickness=1,
            highlightbackground=EDGE,
        )
        ed_scroll = ttk.Scrollbar(text_frame, orient="vertical", command=self.prompt_editor.yview)
        self.prompt_editor.configure(yscrollcommand=ed_scroll.set)
        ed_scroll.pack(side="right", fill="y")
        self.prompt_editor.pack(side="left", fill="both", expand=True)
        self.prompt_editor.bind("<KeyRelease>", lambda _: self._update_prompt_dirty_state())
        self.prompt_editor.bind("<Control-s>", lambda _: (self._save_current_prompt(), "break")[1])
        self.prompt_editor.bind("<Control-S>", lambda _: (self._save_current_prompt(), "break")[1])

        bar = ttk.Frame(editor_panel)
        bar.pack(fill="x", pady=(8, 0))
        self.save_prompt_btn = ttk.Button(
            bar, text="Save Prompt (Ctrl+S)", style="Primary.TButton", command=self._save_current_prompt
        )
        self.save_prompt_btn.pack(side="left", padx=(0, 6))
        ttk.Button(bar, text="Revert", command=self._revert_current_prompt).pack(side="left", padx=(0, 6))
        self.assign_prompt_btn = ttk.Button(
            bar,
            text="Assign to Faction",
            command=self._assign_open_prompt_to_selected_faction,
        )
        self.assign_prompt_btn.pack(side="right")

    def _build_controls(self, frame: ttk.Frame, buttons: dict[str, ttk.Button]) -> None:
        for name, label in (("pause", "Pause AI"), ("stop", "Stop AI"), ("recover", "Recover Controls")):
            style = "Danger.TButton" if name == "stop" else "TButton"
            button = ttk.Button(frame, text=label, style=style, command=lambda cmd=name: self._control(
                "resume" if cmd == "pause" and self.phase == "paused" else cmd,
            ))
            buttons[name] = button

    def _dialog(self, title: str, width: int) -> tuple[tk.Toplevel, ttk.Frame]:
        dialog = tk.Toplevel(self.root, background=BG)
        dialog.title(title)
        dialog.transient(self.root)
        dialog.minsize(width, 1)
        frame = ttk.Frame(dialog, padding=(17, 13))
        frame.pack(fill="both", expand=True)
        dialog.grab_set()
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        return dialog, frame

    @staticmethod
    def _prompt_options(current: str = "") -> dict[str, str]:
        filenames = {item["filename"] for item in profiles.list_prompts()}
        if current:
            filenames.add(current)
        labels: dict[str, str] = {"Default": ""}
        for filename in sorted(filenames, key=lambda fn: (0 if fn.startswith("archetype_") or fn == "universal_strategist.txt" else 1, _personality(fn).casefold())):
            label = _personality(filename)
            if filename.startswith("archetype_") or filename == "universal_strategist.txt":
                label = f"★ {label}"
            if label in labels:
                label = f"{label} ({Path(filename).stem})"
            labels[label] = filename
        return labels

    @staticmethod
    def _prompt_label(options: dict[str, str], filename: str) -> str:
        return next((label for label, value in options.items() if value == filename), "Default")

    # ---- Prompt Library & Editor ----

    def _confirm_discard_prompt(self) -> bool:
        if not self._prompt_is_dirty():
            return True
        return bool(messagebox.askyesno(
            "Unsaved prompt changes",
            f"Discard unsaved changes to '{self.prompt_selected_file}'?",
            parent=self.root,
        ))

    def _update_assign_prompt_label(self) -> None:
        if not hasattr(self, "assign_prompt_btn"):
            return
        sel = self._selected_faction()
        if not sel:
            watched = self.raw.get("watched") or []
            if len(watched) == 1:
                sel = watched[0]
        if sel:
            name = self._faction_name(sel)
            short = name if len(name) <= 22 else name[:21] + "…"
            self.assign_prompt_btn.configure(text=f"Assign to {short}")
        else:
            self.assign_prompt_btn.configure(text="Assign to Faction")

    def _refresh_prompt_list(self, *, keep_selected: bool = False, select: str | None = None) -> None:
        target = select if select is not None else (self.prompt_selected_file if keep_selected else None)
        query = self.prompt_filter_var.get().strip().casefold()
        self.prompt_tree.delete(*self.prompt_tree.get_children())
        items = profiles.list_prompts()
        first_id: str | None = None
        row_idx = 0
        for item in items:
            fn = item["filename"]
            friendly = _personality(fn)
            if query and query not in fn.casefold() and query not in friendly.casefold():
                continue
            kind = "Universal" if item["universal"] else "Custom"
            label = f"★ {friendly}" if item["universal"] else friendly
            tags = ("odd",) if row_idx % 2 == 1 else ()
            self.prompt_tree.insert("", "end", iid=fn, values=(label, kind), tags=tags)
            row_idx += 1
            if first_id is None:
                first_id = fn
        if select is not None and self.prompt_tree.exists(select):
            self.prompt_tree.selection_set(select)
            self.prompt_tree.see(select)
            self._load_prompt_into_editor(select)
            return
        if keep_selected and self.prompt_selected_file:
            # Never clobber an open (especially dirty!) prompt just because the search filter hid it.
            if self.prompt_tree.exists(self.prompt_selected_file):
                self.prompt_tree.selection_set(self.prompt_selected_file)
                self.prompt_tree.see(self.prompt_selected_file)
            return
        pick = target if (target and self.prompt_tree.exists(target)) else first_id
        if pick:
            self.prompt_tree.selection_set(pick)
            self.prompt_tree.see(pick)
            if pick != self.prompt_selected_file:
                self._load_prompt_into_editor(pick)
        elif not self.prompt_selected_file:
            self.prompt_title_var.set("No matching prompts")
            self.prompt_meta_var.set("")
            self.prompt_editor.delete("1.0", "end")
            self._update_prompt_dirty_state()

    def _prompt_is_dirty(self) -> bool:
        if not self.prompt_selected_file:
            return False
        current = self.prompt_editor.get("1.0", "end-1c").replace("\r\n", "\n")
        return current.rstrip() != self.prompt_loaded_text.rstrip()

    def _update_prompt_dirty_state(self) -> None:
        if not self.prompt_selected_file:
            self.prompt_dirty_var.set("")
            self.prompt_dirty_badge.pack_forget()
            return
        text = self.prompt_editor.get("1.0", "end-1c")
        words = len(text.split())
        chars = len(text)
        kind = "Protected Built-In Prompt" if self.prompt_selected_file in profiles.PROTECTED_PROMPTS else (
            "Universal Prompt" if self.prompt_selected_file.startswith("archetype_") else "Custom / Campaign Prompt"
        )
        self.prompt_meta_var.set(f"{self.prompt_selected_file}  ·  {kind}  ·  {words} words · {chars} chars")
        dirty = self._prompt_is_dirty()
        self.prompt_dirty_var.set("Unsaved *" if dirty else "")
        if dirty:
            if not self.prompt_dirty_badge.winfo_manager():
                self.prompt_dirty_badge.pack(side="right")
        else:
            self.prompt_dirty_badge.pack_forget()
        can_delete = self.prompt_selected_file not in profiles.PROTECTED_PROMPTS and self.phase == "idle"
        self.delete_prompt_btn.state(["!disabled"] if can_delete else ["disabled"])

    def _load_prompt_into_editor(self, filename: str) -> None:
        try:
            text = profiles.read_prompt(filename)
        except (OSError, ValueError) as exc:
            self._set_status(str(exc), tone="error")
            return
        self.prompt_selected_file = filename
        self.prompt_loaded_text = text.replace("\r\n", "\n")
        self.prompt_title_var.set(_personality(filename))
        self.prompt_editor.delete("1.0", "end")
        self.prompt_editor.insert("1.0", self.prompt_loaded_text)
        self.prompt_editor.edit_reset()
        self._update_prompt_dirty_state()

    def _on_prompt_selected(self, _event: Any = None) -> None:
        sel = self.prompt_tree.selection()
        if not sel or sel[0] == self.prompt_selected_file:
            return
        if not self._confirm_discard_prompt():
            if self.prompt_selected_file and self.prompt_tree.exists(self.prompt_selected_file):
                self.prompt_tree.selection_set(self.prompt_selected_file)
            return
        self._load_prompt_into_editor(sel[0])

    def _save_current_prompt(self) -> bool:
        if not self.prompt_selected_file:
            return False
        content = self.prompt_editor.get("1.0", "end-1c")
        try:
            path = profiles.save_prompt(self.prompt_selected_file, content)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Save prompt", str(exc), parent=self.root)
            return False
        self.prompt_loaded_text = path.read_text(encoding="utf-8")
        self._update_prompt_dirty_state()
        self._refresh_roster(self._selected_faction())
        self._set_status(f"Saved prompt '{path.name}'.")
        return True

    def _revert_current_prompt(self) -> None:
        if self.prompt_selected_file:
            self._load_prompt_into_editor(self.prompt_selected_file)

    def _new_prompt(self, *, initial_name: str = "", initial_text: str | None = None) -> str | None:
        if not self._confirm_discard_prompt():
            return None
        name = simpledialog.askstring(
            "New Prompt",
            "Enter a filename (e.g. england_aggressive or lotr_gondor):",
            initialvalue=initial_name,
            parent=self.root,
        )
        if not name:
            return None
        try:
            filename = profiles.sanitize_prompt_filename(name)
            if (profiles.PROMPT_DIR / filename).exists():
                if not messagebox.askyesno("Overwrite prompt?", f"'{filename}' already exists. Overwrite?", parent=self.root):
                    return None
            profiles.save_prompt(filename, initial_text if initial_text is not None else PROMPT_STARTER_TEMPLATE)
        except (OSError, ValueError) as exc:
            messagebox.showerror("New prompt", str(exc), parent=self.root)
            return None
        self.prompt_filter_var.set("")
        self._refresh_prompt_list(select=filename)
        self._set_status(f"Created prompt '{filename}'.")
        return filename

    def _duplicate_prompt(self) -> None:
        if not self.prompt_selected_file:
            self._new_prompt()
            return
        stem = Path(self.prompt_selected_file).stem
        text = self.prompt_editor.get("1.0", "end-1c")
        self._new_prompt(initial_name=f"{stem}_custom", initial_text=text)

    def _delete_prompt(self) -> None:
        if not self.prompt_selected_file:
            return
        if self.phase != "idle":
            messagebox.showinfo("Session active", "Stop ATTILA LLM AI before deleting prompt files.", parent=self.root)
            return
        fn = self.prompt_selected_file
        if fn in profiles.PROTECTED_PROMPTS:
            messagebox.showinfo("Protected prompt", f"'{fn}' is a built-in prompt and cannot be deleted.", parent=self.root)
            return
        referenced = [
            key for key, fcfg in (self.raw.get("factions") or {}).items()
            if isinstance(fcfg, dict) and fcfg.get("prompt") == fn
        ]
        default_ref = self.vars["prompt"].get().strip() == fn
        current_id = self.profile_name.get().strip()
        other_profiles = profiles.profiles_referencing_prompt(fn, exclude=current_id)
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
            warn_extra = "\n\nIt is currently " + " and ".join(parts) + ". Those slots will revert to Default." + other_note
        if not messagebox.askyesno("Delete prompt", f"Permanently delete '{fn}'?{warn_extra}", parent=self.root):
            return
        try:
            profiles.delete_prompt(fn)
            # Include the current profile's saved file too: if the user switches away without
            # saving, that file must still load.
            profiles.remove_prompt_references(fn)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Delete prompt", str(exc), parent=self.root)
            return
        for key in referenced:
            self.raw["factions"][key].pop("prompt", None)
        if default_ref:
            self.vars["prompt"].set("")
        self.prompt_selected_file = None
        self._refresh_prompt_list()
        self._refresh_roster(self._selected_faction())
        if referenced or default_ref:
            self._mark_profile_dirty()
        self._request_check(force=True)
        self._set_status(f"Deleted prompt '{fn}'.")

    def _open_prompt_in_editor(self, filename: str) -> None:
        if filename != self.prompt_selected_file and not self._confirm_discard_prompt():
            return
        self.prompt_filter_var.set("")
        self._refresh_prompt_list(select=filename)
        self.tabs.select(self.prompts_tab)
        self.prompt_editor.focus_set()

    def _assign_open_prompt_to_selected_faction(self) -> None:
        fn = self.prompt_selected_file
        if not fn:
            return
        if self._prompt_is_dirty() and not self._save_current_prompt():
            return
        selected = self._selected_faction()
        if not selected:
            watched = self.raw.get("watched") or []
            if len(watched) == 1:
                selected = watched[0]
            else:
                messagebox.showinfo(
                    "Select a faction",
                    "Select a faction in the Play tab's roster first, then click Assign.",
                    parent=self.root,
                )
                return
        entry = dict(self.raw.get("factions", {}).get(selected) or {})
        entry["prompt"] = fn
        self.raw.setdefault("factions", {})[selected] = entry
        self._refresh_roster(selected)
        self._mark_profile_dirty()
        self._request_check()
        self.status.set(f"Assigned '{fn}' to {self._faction_name(selected)}.")

    # ---- AI Memory Viewer & Reset ----

    def _open_memory_dialog(self) -> None:
        profile_id = self.profile_name.get().strip()
        if not profile_id:
            return
        watched = profiles.memory_factions(self.raw, profile_id, self.active_courts)
        if not watched:
            self.status.set("No AI memory yet: no AI factions are chosen.")
            return
        dialog, frame = self._dialog(f"AI Memory · {self.profile_display.get()}", 700)
        ttk.Label(frame, text=f"Saved AI Memory · {self.profile_display.get()}", style="Heading.TLabel").pack(anchor="w")
        ttk.Label(
            frame,
            text="Inspect what each AI faction remembers across turns, or reset memory when starting a new campaign.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(2, 8))

        pick_row = ttk.Frame(frame)
        pick_row.pack(fill="x", pady=(0, 6))
        sel_key = self._selected_faction()
        if sel_key not in watched:
            sel_key = watched[0]
        label_map: dict[str, str] = {}
        key_to_label: dict[str, str] = {}

        def rebuild_labels() -> None:
            label_map.clear()
            key_to_label.clear()
            for k in watched:
                mem = profiles.read_faction_memory(profile_id, k)
                tag = f"Turn {mem.get('last_turn', '?')}" if mem else "Fresh"
                lbl = f"{self._faction_name(k)} · {tag} ({k})"
                label_map[lbl] = k
                key_to_label[k] = lbl

        rebuild_labels()
        pick_var = tk.StringVar(value=key_to_label[sel_key])
        ttk.Label(pick_row, text="Faction").pack(side="left", padx=(0, 8))
        combo = ttk.Combobox(pick_row, textvariable=pick_var, values=tuple(label_map), state="readonly", width=40)
        combo.pack(side="left", fill="x", expand=True)

        pane = self._text_pane(frame, height=13)

        def render_mem(_event: Any = None) -> None:
            fkey = label_map.get(pick_var.get(), sel_key)
            mem = profiles.read_faction_memory(profile_id, fkey)
            if not mem:
                self._write(pane, f"No saved memory yet for {self._faction_name(fkey)} ({fkey}).\nIt will start fresh on Turn 1.")
                return
            lines = [
                f"Faction: {self._faction_name(fkey)} ({fkey})",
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
                        lines.append(f"Army cqi:{ad.get('cqi')} [{ad.get('role')}{tgt}{lnk}]: {ad.get('plan') or ''}".rstrip(": "))
                for dm in sp.get("diplomacy_moves") or []:
                    if isinstance(dm, dict):
                        lines.append(f"Diplomacy {dm.get('target_faction_key')} [{dm.get('intent')}]: {dm.get('plan') or ''}".rstrip(": "))
                for rf in sp.get("region_focus") or []:
                    if isinstance(rf, dict):
                        lines.append(f"Region {rf.get('region_key')} [{rf.get('priority')}]: {rf.get('plan') or ''}".rstrip(": "))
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
            self._write(pane, "\n".join(lines))

        combo.bind("<<ComboboxSelected>>", render_mem)
        render_mem()

        footer = ttk.Frame(frame)
        footer.pack(fill="x", pady=(10, 0))

        def refresh_combo_and_view(active_key: str) -> None:
            rebuild_labels()
            combo.configure(values=tuple(label_map))
            pick_var.set(key_to_label[active_key])
            render_mem()

        def reset_one() -> None:
            if self.phase != "idle":
                return
            fkey = label_map.get(pick_var.get(), sel_key)
            if not messagebox.askyesno(
                "Reset faction memory",
                f"Clear saved memory for {self._faction_name(fkey)}?",
                parent=dialog,
            ):
                return
            removed = profiles.reset_faction_memory(profile_id, fkey)
            self._set_status(f"Cleared memory for {self._faction_name(fkey)}." if removed else "No memory file to clear.")
            refresh_combo_and_view(fkey)

        def reset_all() -> None:
            if self.phase != "idle":
                return
            fkey = label_map.get(pick_var.get(), sel_key)
            if not messagebox.askyesno(
                "Reset all AI memory",
                f"Clear saved AI memory for ALL factions in profile '{self.profile_display.get()}'?\n"
                "Do this before starting a fresh campaign on the same profile.",
                parent=dialog,
            ):
                return
            removed = profiles.reset_faction_memory(profile_id, None)
            self._set_status(f"Reset {removed} memory file(s) for {self.profile_display.get()}.")
            refresh_combo_and_view(fkey)

        reset_one_btn = ttk.Button(footer, text="Reset Selected Faction", command=reset_one)
        reset_one_btn.pack(side="left", padx=(0, 6))
        reset_all_btn = ttk.Button(footer, text="Reset All (New Campaign)", style="Danger.TButton", command=reset_all)
        reset_all_btn.pack(side="left")
        if self.phase != "idle":
            reset_one_btn.state(["disabled"])
            reset_all_btn.state(["disabled"])
            ttk.Label(footer, text="Stop AI to reset memory.", style="Muted.TLabel").pack(side="left", padx=(10, 0))
        ttk.Button(footer, text="Close", style="Primary.TButton", command=dialog.destroy).pack(side="right")

    # ---- Settings / Advanced ----

    def _open_settings(self) -> None:
        if self.advanced is not None:
            self.advanced.lift()
            return
        dialog, frame = self._dialog("Settings / Advanced", 780)
        self.advanced = dialog
        ttk.Label(frame, text="Settings / Advanced", style="Heading.TLabel").pack(anchor="w")
        ttk.Label(frame, text="Game folders, the default AI for your factions, and how the AI plays. "
                  "Hover any ⓘ for a short explanation — the defaults are good for most campaigns.",
                  style="Muted.TLabel", wraplength=740).pack(anchor="w", pady=(2, 8))

        paths = ttk.LabelFrame(frame, text="Game and saves", padding=(9, 5))
        paths.pack(fill="x")
        paths.columnconfigure(1, weight=1)
        paths.columnconfigure(3, weight=1)
        for row, (key, label) in enumerate((("game_root", "Attila folder"), ("save_dir", "Saves folder"))):
            field = self._field(paths, row, 0, label, self.vars[key], info=SETTING_HELP[key])
            field.grid_configure(columnspan=3)
            ttk.Button(paths, text="Browse…", command=lambda name=key: self._browse(name)).grid(
                row=row, column=4, sticky="w",
            )
        self._field(paths, 2, 0, "Campaign folder", self.vars["campaign_folder"], info=SETTING_HELP["campaign_folder"])
        self.human_picker = self._field(paths, 2, 2, "Your faction (blank = auto)", self.vars["player"], (), editable=True,
                                        info=SETTING_HELP["player"])
        self.human_picker.grid_configure(columnspan=2)
        self._update_choices()

        columns = ttk.Frame(frame)
        columns.pack(fill="x", pady=8)
        columns.columnconfigure((0, 1), weight=1, uniform="settings")
        defaults = ttk.LabelFrame(columns, text="Default AI for factions", padding=(9, 5))
        rules = ttk.LabelFrame(columns, text="How the AI plays", padding=(9, 5))
        defaults.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        rules.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        defaults.columnconfigure(1, weight=1)
        rules.columnconfigure(1, weight=1)
        cur_default_triple = (
            self.vars["agent"].get().strip(),
            None if self.vars["model"].get().strip() in ("", CLI_DEFAULT) else self.vars["model"].get().strip(),
            None if self.vars["thinking"].get() == CLI_DEFAULT else self.vars["thinking"].get().strip() or None,
        )
        default_preset_var = tk.StringVar(
            value=next((lbl for lbl, vals in AI_LEVELS.items() if vals == cur_default_triple), "Custom")
        )
        preset_combo = self._field(defaults, 0, 0, "Quick pick", default_preset_var, ("Custom", *AI_LEVELS),
                                   info=SETTING_HELP["quick_pick"])

        def apply_default_preset(_event: Any = None) -> None:
            picked = default_preset_var.get()
            if picked in AI_LEVELS:
                ag, mod, thk = AI_LEVELS[picked]
                self.vars["agent"].set(ag)
                self.vars["model"].set(mod or "")
                self.vars["thinking"].set(thk or CLI_DEFAULT)
                self._refresh_roster(self._selected_faction())

        preset_combo.bind("<<ComboboxSelected>>", apply_default_preset)
        provider = self._field(defaults, 1, 0, "AI app", self.vars["agent"], profiles.AGENTS, info=SETTING_HELP["agent"])
        provider.bind("<<ComboboxSelected>>", lambda _: (default_preset_var.set("Custom"), self._change_provider()))
        model_box = self._field(defaults, 2, 0, "Model", self.vars["model"], (), editable=True, info=SETTING_HELP["model"])
        thinking_box = self._field(defaults, 3, 0, "Thinking", self.vars["thinking"], (CLI_DEFAULT,),
                                   info=SETTING_HELP["thinking"])
        self._bind_model_pickers(self.vars["agent"], self.vars["model"], self.vars["thinking"], model_box, thinking_box)

        def preset_values(*_: Any) -> None:
            preset_combo.configure(values=("Custom", *AI_LEVELS))

        self._model_picker_refreshers.append(preset_values)
        options = self._prompt_options(self.vars["prompt"].get())
        personality = tk.StringVar(value=self._prompt_label(options, self.vars["prompt"].get()))
        prompts = self._field(defaults, 5, 0, "Personality", personality, tuple(options), info=SETTING_HELP["prompt"])
        prompts.bind("<<ComboboxSelected>>", lambda _: self.vars["prompt"].set(options[personality.get()]))
        emp_choices = ["Profile default", "Off", *AI_LEVELS]
        if self.custom_emperor_label and self.custom_emperor_label not in emp_choices:
            emp_choices.append(self.custom_emperor_label)
        self._field(defaults, 4, 0, "Ollama context", self.vars["ollama_num_ctx"],
                    tuple(profiles.OLLAMA_CONTEXT_CHOICES), info=SETTING_HELP["ollama_num_ctx"])
        emperor_combo = self._field(defaults, 6, 0, "Strategy model", self.vars["emperor_preset"], tuple(emp_choices),
                                    info=SETTING_HELP["emperor_preset"])

        def emperor_values(*_: Any) -> None:
            extra = [self.custom_emperor_label] if self.custom_emperor_label and self.custom_emperor_label not in AI_LEVELS else []
            emperor_combo.configure(values=("Profile default", "Off", *AI_LEVELS, *extra))

        self._model_picker_refreshers.append(emperor_values)
        model_bar = ttk.Frame(defaults)
        model_bar.grid(row=7, columnspan=2, sticky="ew", pady=(4, 0))
        ttk.Button(model_bar, text="Refresh models", command=self._refresh_models).pack(side="left")
        ttk.Button(model_bar, text="Why missing?",
                   command=lambda: messagebox.showinfo("Model discovery", self._model_errors() or "Every CLI answered.",
                                                       parent=self.advanced)).pack(side="left", padx=(6, 0))
        ttk.Label(defaults, textvariable=self.model_status, style="Muted.TLabel", wraplength=330).grid(
            row=8, columnspan=2, sticky="w", pady=(2, 0),
        )

        rule_fields = (
            ("imperial_mode", "Large empires", profiles.MODES),
            ("construction", "Construction", config.CONSTRUCTION_MODES),
            ("auto_battle", "Battles vs you", ("Off", "autoresolve", "retreat")),
            ("auto_diplomacy", "Offers to you", ("Off", "accept", "decline")),
            ("turn_planning", "Turn planning", config.TURN_PLANNING_MODES),
            ("strategic_plan_interval", "Strategic plan", ("Off", "Every 3 turns", "Every 5 turns", "Every 7 turns")),
            ("strategic_thinking", "Strategy thinking", ("Match faction", "low", "medium", "high")),
            ("max_steps", "Re-plans per turn", ("1", "2", "3", "4", "5")),
            ("overlay_hotkey", "Overlay hotkey", overlay_mod.OVERLAY_HOTKEYS),
        )
        for row, (key, label, choices) in enumerate(rule_fields):
            widget = self._field(rules, row, 0, label, self.vars[key], choices, info=SETTING_HELP[key])
            if key == "imperial_mode":
                self._imperial_before = self.vars[key].get()
                widget.bind("<<ComboboxSelected>>", self._confirm_council_choice)
        flags = ttk.Frame(rules)
        flags.grid(row=len(rule_fields), columnspan=2, sticky="w", pady=(4, 0))
        for index, (key, label) in enumerate((
            ("backup", "Back up the save first"), ("interactive", "Wait for my popups"),
            ("allow_vanilla", "Allow launch with no mods"), ("lock_native_diplomacy", "LLM decides diplomacy"),
            ("include_faction_lore", "Faction lore & ruler in prompt"),
            ("directed_movement", "Multi-turn army goals"),
            ("parallel_fanout", "Pre-plan while others play"),
            ("fast_policy_diplomacy", "Auto-answer simple offers"),
            ("strategic_plan_async", "Plan strategy during my turn"),
            ("borderless_attila", "Borderless Attila (for overlay)"),
            ("debug_order_reasons", "Debug: explain every order"),
            ("debug_keep_bridge_results", "Debug: keep bridge result files"),
        )):
            check = ttk.Checkbutton(flags, text=label + INFO_MARK, variable=self.vars[key])
            check.grid(row=index // 2, column=index % 2, sticky="w", padx=(0, 10))
            Tooltip(check, SETTING_HELP[key])
        memory_btn = ttk.Button(rules, text="Memory & chat limits…" + INFO_MARK, command=self._open_memory_limits)
        memory_btn.grid(row=len(rule_fields) + 1, columnspan=2, sticky="w", pady=(6, 0))
        Tooltip(memory_btn, SETTING_HELP["memory_limits"])

        tools = ttk.LabelFrame(frame, text="Bridge and preflight details", padding=(9, 5))
        tools.pack(fill="both", expand=True)
        setup_bar = ttk.Frame(tools)
        setup_bar.pack(fill="x", pady=(0, 4))
        for name, label in (("check", "Check Preflight"), ("install", "Install Bridge"), ("uninstall", "Uninstall Bridge")):
            button = ttk.Button(setup_bar, text=label, command=lambda cmd=name: self._setup_from_settings(cmd))
            button.pack(side="left", padx=(0, 5))
            self.setup_buttons.append(button)
        ttk.Label(setup_bar, textvariable=self.settings_detail, style="Muted.TLabel").pack(side="left", padx=4)
        self.checklist = self._text_pane(tools, height=4)
        self._render_checks()

        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=(8, 0))
        name = tk.StringVar(value=self.profile_name.get())
        ttk.Label(buttons, text="Profile ID").pack(side="left", padx=(0, 7))
        ttk.Entry(buttons, textvariable=name, width=22).pack(side="left", padx=(0, 5))
        del_btn = ttk.Button(buttons, text="", style="Danger.TButton", command=lambda: self._delete_profile(dialog))

        def sync_del_btn() -> None:
            pid = self.profile_name.get().strip()
            del_btn.configure(text=f"Delete '{pid}'")
            builtin_only = pid in BUILTIN_PROFILES and not profiles.profile_path(pid).is_file()
            del_btn.state(["disabled"] if builtin_only or pid in ("mk1212", "custom") else ["!disabled"])

        def save_from_settings() -> None:
            self._save(name.get(), parent=dialog)
            if del_btn.winfo_exists():
                sync_del_btn()

        ttk.Button(buttons, text="Save Profile", command=save_from_settings).pack(side="left", padx=(0, 5))
        del_btn.pack(side="left")
        sync_del_btn()
        ttk.Button(buttons, text="Done", style="Primary.TButton", command=dialog.destroy).pack(side="right")

        def finish(event: tk.Event) -> None:
            if event.widget != dialog:
                return
            self.advanced = None
            self.setup_buttons = [button for button in self.setup_buttons if button.winfo_exists()]
            if self.closing or not self.roster.winfo_exists():
                return
            self._sync_settings()
            self._refresh_env_indicators()
            self._mark_profile_dirty()
            self._request_check()

        dialog.bind("<Destroy>", finish)
        self._set_buttons()
        dialog.focus_set()

    def _confirm_council_choice(self, _event: Any = None) -> None:
        var = self.vars["imperial_mode"]
        picked = var.get()
        if picked == "council" and getattr(self, "_imperial_before", "") != "council":
            if not messagebox.askyesno("Council mode uses many tokens", COUNCIL_WARNING,
                                       icon="warning", parent=self.advanced or self.root):
                var.set(getattr(self, "_imperial_before", "auto") or "auto")
                return
        self._imperial_before = var.get()

    def _open_memory_limits(self) -> None:
        parent = self.advanced or self.root
        dialog = tk.Toplevel(parent)
        dialog.title("Memory & chat limits")
        dialog.configure(background=BG)
        dialog.transient(parent)
        dialog.resizable(False, False)
        frame = ttk.Frame(dialog, padding=14)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Memory & chat limits", style="Heading.TLabel").grid(row=0, columnspan=3, sticky="w")
        ttk.Label(
            frame, text="Higher = the AI remembers more, but every prompt gets longer (more tokens).",
            style="Muted.TLabel", wraplength=380,
        ).grid(row=1, columnspan=3, sticky="w", pady=(2, 8))
        defaults = profiles.default_memory_limits()
        current = {**defaults, **(self.raw.get("memory_limits") or {})}
        spin_vars: dict[str, tk.StringVar] = {}
        for row, (key, (_attr, low, high, label, tip)) in enumerate(profiles.MEMORY_LIMITS.items(), start=2):
            lbl = ttk.Label(frame, text=label + INFO_MARK)
            lbl.grid(row=row, column=0, sticky="w", padx=(0, 10), pady=2)
            Tooltip(lbl, tip)
            var = tk.StringVar(value=str(current[key]))
            spin_vars[key] = var
            ttk.Spinbox(frame, from_=low, to=high, textvariable=var, width=6).grid(row=row, column=1, sticky="w")
            ttk.Label(frame, text=f"default {defaults[key]}", style="Muted.TLabel").grid(row=row, column=2, sticky="w", padx=(8, 0))

        def apply() -> None:
            chosen: dict[str, int] = {}
            for key, var in spin_vars.items():
                _attr, low, high, label, _tip = profiles.MEMORY_LIMITS[key]
                text = var.get().strip()
                if not text.isdigit() or not low <= int(text) <= high:
                    messagebox.showerror("Memory & chat limits", f"{label} must be between {low} and {high}.", parent=dialog)
                    return
                chosen[key] = int(text)
            overrides = {k: v for k, v in chosen.items() if v != defaults[k]}
            if overrides:
                self.raw["memory_limits"] = overrides
            else:
                self.raw.pop("memory_limits", None)
            dialog.destroy()
            self._mark_profile_dirty()
            self._set_status("Memory limits updated — save the profile to keep them.")

        def reset() -> None:
            for key, var in spin_vars.items():
                var.set(str(defaults[key]))

        buttons = ttk.Frame(frame)
        buttons.grid(row=len(spin_vars) + 2, columnspan=3, sticky="ew", pady=(10, 0))
        ttk.Button(buttons, text="Reset to defaults", command=reset).pack(side="left")
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="right")
        ttk.Button(buttons, text="Apply", style="Primary.TButton", command=apply).pack(side="right", padx=(0, 6))
        dialog.grab_set()
        dialog.focus_set()

    def _sync_settings(self) -> None:
        if self.vars["save_dir"].get() != self.current_save_dir:
            self._refresh_saves()
        self._refresh_roster(self._selected_faction())
        self._sync_overlay_hotkey()
        self._sync_overlay()

    def _setup_from_settings(self, name: str) -> None:
        self._sync_settings()
        self._setup_action(name)

    def _profile_names(self) -> None:
        saved = {path.stem for path in (profiles.DATA_DIR / "profiles").glob("*.json")}
        labels = dict(PROFILE_LABELS)
        for name in sorted(saved - labels.keys()):
            label = _title(name)
            labels[name] = f"{label} ({name})" if label in labels.values() else label
        self.profile_labels = labels
        self.profile_picker.configure(values=list(labels.values()))

    def _load(self, name: str) -> None:
        if name in BUILTIN_PROFILES and not profiles.profile_path(name).is_file():
            raw = _profile_template(name)
        else:
            raw = profiles.load_profile(name)
        self._fill_profile(raw)

    def _profile_is_dirty(self) -> bool:
        return bool(self.saved_snapshot and self._check_signature() != self.saved_snapshot)

    def _confirm_discard_profile(self) -> bool:
        if not self._profile_is_dirty():
            return True
        return bool(messagebox.askyesno(
            "Unsaved profile changes",
            f"Discard unsaved changes to '{self.profile_display.get()}'?",
            parent=self.root,
        ))

    def _load_selected(self) -> None:
        if self.phase != "idle":
            self.profile_display.set(self.profile_labels.get(self.profile_name.get(), self.profile_name.get()))
            self._set_status("Stop the current session before switching profiles.", tone="warn")
            return
        display = self.profile_display.get()
        name = next((key for key, label in self.profile_labels.items() if label == display), display)
        if name.strip() == self.profile_name.get().strip():
            return
        if not self._confirm_discard_profile():
            self.profile_display.set(self.profile_labels.get(self.profile_name.get(), self.profile_name.get()))
            return
        try:
            self._load(name.strip())
        except (OSError, ValueError, TypeError) as exc:
            self.profile_display.set(self.profile_labels.get(self.profile_name.get(), self.profile_name.get()))
            self._set_status(str(exc), tone="error")

    def _emperor_preset_label(self, raw: dict[str, Any]) -> str:
        self.custom_emperor_label = None
        if "emperor_ai" not in raw:
            return "Profile default"
        val = raw["emperor_ai"]
        if val is None:
            return "Off"
        if isinstance(val, dict):
            triple = (val.get("agent"), val.get("model"), val.get("thinking"))
            for label, values in AI_LEVELS.items():
                if values == triple:
                    return label
            try:
                ai = config.AISettings(val.get("agent") or config.AGENT, val.get("model"), val.get("thinking"))
                self.custom_emperor_label = f"Custom ({format_ai_assignment(ai)})"
                return self.custom_emperor_label
            except Exception:  # noqa: BLE001
                return "Profile default"
        return "Profile default"

    def _fill_profile(self, raw: dict[str, Any]) -> None:
        self.raw = {**profiles.builtin_profile(raw.get("preset", "custom")), **raw}
        self._show_auto_rivals()
        name = self.raw["name"]
        self.profile_name.set(name)
        self.profile_display.set(self.profile_labels.get(name, name))
        self.profile_hint.set(PRESET_HINTS.get(name, "Custom profile · Configure factions, prompts, and models below."))
        ai = self.raw["ai"]
        for key, var in self.vars.items():
            if key in ("agent", "model", "thinking"):
                var.set(ai.get(key) or (CLI_DEFAULT if key == "thinking" else ""))
            elif key == "emperor_preset":
                var.set(self._emperor_preset_label(raw))
            elif key == "strategic_plan_interval":
                iv = self.raw.get(key, config.STRATEGIC_PLAN_INTERVAL)
                var.set("Off" if not iv else f"Every {int(iv)} turns")
            elif key == "strategic_thinking":
                st = self.raw.get(key, config.STRATEGIC_THINKING)
                var.set("Match faction" if not st else str(st))
            elif key == "max_steps":
                var.set(str(self.raw.get(key, config.MAX_TURN_STEPS)))
            elif key == "ollama_num_ctx":
                size = self.raw.get(key, config.OLLAMA_NUM_CTX)
                var.set(next((lbl for lbl, n in profiles.OLLAMA_CONTEXT_CHOICES.items() if n == size), str(size)))
            else:
                value = self.raw.get(key)
                var.set(value if value is not None else ("Off" if key.startswith("auto_") else ""))
        self.new_faction.set("")
        self._update_choices()
        self._refresh_saves()
        self._refresh_roster()
        self.saved_snapshot = self._check_signature()
        self._mark_profile_dirty()
        self._refresh_env_indicators()
        self._sync_overlay_hotkey()
        self._sync_overlay()
        self._request_check()

    def _profile(self) -> dict[str, Any]:
        values = {name: var.get() for name, var in self.vars.items()}
        ai = {key: values.pop(key) for key in ("agent", "model", "thinking")}
        ai["model"] = None if ai["model"].strip() in ("", CLI_DEFAULT) else ai["model"].strip()
        ai["thinking"] = None if ai["thinking"] == CLI_DEFAULT else ai["thinking"]
        emp_choice = values.pop("emperor_preset", "Profile default")
        for key in ("player", "save_name", "prompt"):
            values[key] = values[key].strip() or None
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
        out = {**self.raw, **values, "name": self.profile_name.get().strip(), "ai": ai}
        if emp_choice == "Profile default":
            out.pop("emperor_ai", None)
        elif emp_choice == "Off":
            out["emperor_ai"] = None
        elif emp_choice in AI_LEVELS:
            out["emperor_ai"] = dict(zip(("agent", "model", "thinking"), AI_LEVELS[emp_choice]))
        elif self.custom_emperor_label and emp_choice == self.custom_emperor_label and "emperor_ai" in self.raw:
            out["emperor_ai"] = self.raw["emperor_ai"]
        return out

    def _mark_profile_dirty(self) -> None:
        dirty = self._profile_is_dirty()
        self.save_profile_btn.configure(text="Save *" if dirty else "Save")

    def _save_current_profile(self) -> None:
        self._save(self.profile_name.get().strip(), parent=self.root)

    def _save_profile_as(self) -> None:
        suggested = f"{self.profile_name.get().strip()}-custom"
        new_id = simpledialog.askstring(
            "Save Profile As",
            "Profile ID (lowercase letters, numbers, hyphens, underscores):",
            initialvalue=suggested,
            parent=self.root,
        )
        if new_id:
            self._save(new_id.strip(), parent=self.root, save_as=True)

    def _delete_profile(self, parent: tk.Misc | None = None) -> None:
        if self.phase != "idle":
            self._set_status("Stop the current session before deleting a profile.", tone="warn")
            return
        pid = self.profile_name.get().strip()
        if pid in ("mk1212", "custom"):
            return
        if not messagebox.askyesno("Delete profile", f"Delete saved profile '{pid}'?", parent=parent or self.root):
            return
        try:
            deleted = profiles.delete_profile(pid)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Delete profile", str(exc), parent=parent or self.root)
            return
        if not deleted:
            self._set_status(f"'{pid}' is a built-in template with no saved file — nothing to delete.", tone="warn")
            return
        self._profile_names()
        self.saved_snapshot = ""
        try:
            self._load(DEFAULT_PROFILE)
        except (OSError, ValueError, TypeError):
            self._apply(_profile_template(DEFAULT_PROFILE))
        self._set_status(f"Deleted profile '{pid}'.")
        if parent is not None and isinstance(parent, tk.Toplevel):
            parent.destroy()

    def _save(self, name: str | None = None, *, parent: tk.Misc | None = None, save_as: bool = False) -> None:
        self._sync_settings()
        draft = self._profile()
        current_id = self.profile_name.get().strip()
        target_id = name.strip() if name is not None else current_id
        draft["name"] = target_id
        # Avoid poisoning new non-MK1212 custom profiles with preset="mk1212" (which requires 1-1212scripts.pack).
        watched = draft.get("watched") or []
        is_mk_setup = (
            target_id == "mk1212"
            or (
                self.active_mod_info.get("mod_family") == "mk1212"
                and bool(watched)
                and all(str(k).startswith("mk_fact_") for k in watched)
            )
        )
        if (save_as or target_id != current_id) and not is_mk_setup:
            draft["preset"] = "custom"
        if target_id != current_id:
            try:
                existing = profiles.profile_path(target_id).is_file()
            except ValueError:
                existing = False
            if existing and not messagebox.askyesno(
                "Overwrite profile?",
                f"Profile '{target_id}' already exists. Overwrite it?",
                parent=parent or self.root,
            ):
                return
        try:
            path = profiles.save_profile(draft)
            self._profile_names()
            self.raw = {**draft, "name": path.stem}
            self.profile_name.set(path.stem)
            self.profile_display.set(self.profile_labels[path.stem])
            self.profile_hint.set(PRESET_HINTS.get(path.stem, "Custom profile · Configure factions, prompts, and models below."))
            self.saved_snapshot = self._check_signature()
            self._mark_profile_dirty()
            self._set_status(f"Saved profile '{self.profile_display.get()}'.")
            if parent and parent is self.advanced:
                self.settings_detail.set("Profile saved.")
        except (OSError, ValueError, TypeError) as exc:
            self._set_status(str(exc), tone="error")
            if parent:
                messagebox.showerror("Save profile", str(exc), parent=parent)

    def _browse(self, key: str) -> None:
        selected = filedialog.askdirectory(initialdir=self.vars[key].get(), parent=self.advanced or self.root)
        if selected:
            self.vars[key].set(selected)
            if key == "save_dir":
                self._refresh_saves()
            elif key == "game_root":
                self._refresh_env_indicators()

    def _first_model(self, agent: str) -> str | None:
        names = [m["model"] for m in model_catalog.models_for(self.model_catalog, agent) if m.get("model")]
        return names[0] if names else None

    def _change_provider(self) -> None:
        agent = self.vars["agent"].get()
        # Ollama has no "CLI default" model: preselect the first installed one.
        first = self._first_model(agent) if agent == "ollama" else None
        self.vars["model"].set(first or "")
        # Ollama thinking models think for a long time by default; "none" measured ~10 s per turn (9B, RTX 5070).
        efforts = model_catalog.efforts_for(self.model_catalog, agent, first) if first else []
        self.vars["thinking"].set("none" if "none" in efforts else CLI_DEFAULT)
        self._refresh_roster(self._selected_faction())

    def _on_save_selected(self) -> None:
        self._mark_profile_dirty()
        self._refresh_env_indicators()
        self._sync_overlay_hotkey()
        self._sync_overlay()
        self._request_check()

    def _enable_vanilla_quick(self) -> None:
        self.vars["allow_vanilla"].set(True)
        self._mark_profile_dirty()
        self._request_check(force=True)

    def _show_auto_rivals(self) -> None:
        count = self.raw.get("auto_rivals") or 0
        self.auto_rivals_var.set(bool(count))
        self.auto_rivals_box.configure(text=(
            f"Play the {count or profiles.AUTO_RIVALS} biggest factions near me instead of this list "
            "(the next biggest replaces a destroyed one)"
        ))

    def _on_auto_rivals_toggle(self) -> None:
        self.raw["auto_rivals"] = profiles.AUTO_RIVALS if self.auto_rivals_var.get() else 0
        self._show_auto_rivals()
        self._mark_profile_dirty()
        self._request_check()

    def _on_lore_toggle(self) -> None:
        self._mark_profile_dirty()
        state_lbl = "enabled" if self.vars["include_faction_lore"].get() else "disabled"
        self._set_status(f"Faction lore & ruler profile injection {state_lbl}.")

    def _apply_env_indicators(self, running: bool, mod_info: dict[str, Any] | None = None) -> None:
        prev_running = self.attila_running
        self.attila_running = running
        if mod_info is not None:
            self.active_mod_info = mod_info
        if prev_running and not running and self.choices_live_scanned:
            self.choices_live_scanned = False
            self.scanned_player = None
            self.scanned_campaign = None
            self.choice_status.set("Attila closed. Open a campaign and click 'Scan Running Game' to inspect live factions.")
            self._refresh_roster(self._selected_faction())
        self.attila_state_var.set("Attila: Running" if self.attila_running else "Attila: Closed")
        self.attila_badge.configure(style=("good" if self.attila_running else "neutral") + ".Badge.TLabel")
        summary = str(self.active_mod_info.get("summary", "—"))
        if len(summary) > 42:
            summary = summary[:41] + "…"
        self.mods_state_var.set(f"Active mods: {summary}")
        self.mods_badge.configure(style="neutral.Badge.TLabel")

        # Highlight whichever primary CTA matches live Attila state
        if "start" in self.buttons and "attach" in self.buttons:
            self.buttons["attach"].configure(style="Launch.TButton" if self.attila_running else "Attach.TButton")
            self.buttons["start"].configure(style="Attach.TButton" if self.attila_running else "Launch.TButton")

        warn = profiles.save_mod_mismatch_warning(
            self.vars["save_name"].get().strip() or None,
            str(self.active_mod_info.get("mod_family") or "custom"),
            self.profile_name.get().strip(),
        )
        if warn and not self.attila_running:
            self.mismatch_warning_var.set(warn)
            if not self.mismatch_label.winfo_manager():
                self.mismatch_label.pack(anchor="w", pady=(3, 0))
        else:
            self.mismatch_warning_var.set("")
            self.mismatch_label.pack_forget()
        if prev_running != self.attila_running:
            self._render_checks()

    def _refresh_env_indicators(self, *, attila_running: bool | None = None) -> None:
        if attila_running is None:
            try:
                running = bool(is_attila_running())
            except Exception:  # noqa: BLE001
                running = False
        else:
            running = bool(attila_running)
        root_str = self.vars["game_root"].get().strip()
        mod_info = profiles.describe_active_mods(Path(root_str)) if root_str else None
        self._apply_env_indicators(running, mod_info)

    def _poll_attila_status(self) -> None:
        if self.closing:
            return
        if self.phase == "idle" and not self._env_poll_inflight:
            self._env_poll_inflight = True
            root_str = self.vars["game_root"].get().strip()

            def probe() -> None:
                try:
                    running = bool(is_attila_running())
                except Exception:  # noqa: BLE001
                    running = False
                mod_info = profiles.describe_active_mods(Path(root_str)) if root_str else None

                def apply() -> None:
                    self._env_poll_inflight = False
                    if not self.closing and self.root.winfo_exists():
                        self._apply_env_indicators(running, mod_info)

                try:
                    self.root.after(0, apply)
                except tk.TclError:
                    self._env_poll_inflight = False

            threading.Thread(target=probe, daemon=True).start()
        self.root.after(3000, self._poll_attila_status)

    def _refresh_saves(self) -> None:
        self.current_save_dir = self.vars["save_dir"].get()
        try:
            saves = profiles.discover_saves(Path(self.current_save_dir)) if self.current_save_dir.strip() else []
            self.save_picker.configure(values=saves)
            if self.vars["save_name"].get() not in saves:
                self.vars["save_name"].set("")
        except OSError as exc:
            self.status.set(str(exc))

    def _refresh_and_check(self) -> None:
        self._refresh_saves()
        self._refresh_env_indicators()
        self._request_check(force=True)

    def _faction_name(self, key: str) -> str:
        return self.faction_names.get(key) or profiles.faction_name(key)

    def _faction_label(self, key: str) -> str:
        return f"{self._faction_name(key)} ({key})"

    def _update_choices(self) -> None:
        if self.advanced is not None and hasattr(self, "human_picker") and self.human_picker.winfo_exists():
            self.human_picker.configure(values=("", *(item["key"] for item in self.choices if item["is_human"])))
        self.faction_labels = {
            self._faction_label(item["key"]): item["key"] for item in self.choices if not item["is_human"]
        }
        self.all_faction_display_values = sorted(self.faction_labels, key=str.casefold)
        self._apply_faction_filter(self.new_faction.get())

    def _apply_faction_filter(self, query: str = "") -> list[str]:
        q = query.strip().casefold()
        if not q or query in self.faction_labels:
            values = list(self.all_faction_display_values)
        else:
            values = [
                lbl for lbl in self.all_faction_display_values
                if q in lbl.casefold() or q in self.faction_labels[lbl].casefold()
            ]
        self.faction_picker.configure(values=values)
        return values

    def _filter_faction_picker(self, event: Any = None) -> None:
        if event is not None and getattr(event, "keysym", "") in (
            "Up", "Down", "Left", "Right", "Return", "KP_Enter", "Tab", "Escape",
        ):
            return
        self._apply_faction_filter(self.new_faction.get())

    def _roster_match_status(self, key: str) -> tuple[str, str]:
        """Return (label, tag) indicating whether `key` is valid in the scanned open campaign."""
        if not self.choices_live_scanned:
            return ("Not scanned", "")
        choice_map = {item["key"]: item["is_human"] for item in self.choices}
        if key not in choice_map:
            return ("✕ Not in open game", "invalid")
        if choice_map[key] is True:
            return ("✕ Human player", "invalid")
        return ("✓ In open game", "ok")

    def _invalid_roster_keys(self) -> list[str]:
        if not self.choices_live_scanned:
            return []
        choice_map = {item["key"]: item["is_human"] for item in self.choices}
        return [key for key in self.raw.get("watched", []) if choice_map.get(key) is not False]

    def _refresh_roster(self, select: str | None = None) -> None:
        self.roster.delete(*self.roster.get_children())
        draft = {**self._profile(), "name": "preview", "player": None}
        for idx, key in enumerate(self.raw.get("watched", [])):
            try:
                faction = profiles.resolve_profile({**draft, "watched": [key]}).factions[0]
                level = format_ai_assignment(faction.ai)
                prompt = _personality(faction.prompt.name)
                if not self.raw.get("factions", {}).get(key, {}).get("prompt") and not draft.get("prompt"):
                    prompt = f"Default · {prompt}"
            except (OSError, ValueError, TypeError):
                level, prompt = "Needs review", "—"
            match_label, tag = self._roster_match_status(key)
            row_tags = [t for t in ("odd" if idx % 2 == 1 else "", tag) if t]
            self.roster.insert("", "end", iid=key, values=(self._faction_label(key), prompt, level, match_label), tags=tuple(row_tags))
        if select and self.roster.exists(select):
            self.roster.selection_set(select)
            self.roster.see(select)
        self._sync_remove_invalid_btn()
        self._update_assign_prompt_label()
        self._render_courts()
        if not self.active_courts:
            self._render_pills()

    def _sync_remove_invalid_btn(self) -> None:
        if self.remove_invalid_btn is None:
            return
        invalid = self._invalid_roster_keys()
        if invalid and self.phase == "idle" and not self.closing:
            self.remove_invalid_btn.configure(text=f"Remove Invalid ({len(invalid)})")
            if not self.remove_invalid_btn.winfo_manager():
                self.remove_invalid_btn.pack(side="right", padx=(0, 6))
        else:
            self.remove_invalid_btn.pack_forget()

    def _selected_faction(self) -> str | None:
        selected = self.roster.selection()
        return selected[0] if selected else None

    def _resolve_faction_input(self, value: str) -> str:
        if not value:
            return ""
        if value in self.faction_labels:
            return self.faction_labels[value]
        low = value.casefold()
        for label, fkey in self.faction_labels.items():
            if label.casefold() == low or fkey.casefold() == low:
                return fkey
        # Match by display name or unique keyword substring (e.g. "England" or "eng")
        name_matches = [
            fkey for fkey in self.faction_labels.values()
            if self._faction_name(fkey).casefold() == low or fkey.rsplit("_fact_", 1)[-1].casefold() == low
        ]
        if len(name_matches) == 1:
            return name_matches[0]
        sub_matches = [
            fkey for label, fkey in self.faction_labels.items()
            if low in label.casefold() or low in fkey.casefold()
        ]
        if len(sub_matches) == 1:
            return sub_matches[0]
        return value

    def _add_faction(self) -> None:
        value = self.new_faction.get().strip()
        if not value:
            self._set_status("Choose a faction to add.", tone="error")
            return
        key = self._resolve_faction_input(value)
        known_keys = set(self.faction_labels.values())
        if key not in known_keys:
            # Unknown text (typos, gibberish) must never land in the roster. Only a live scan is
            # authoritative: the cached snapshot may come from a different campaign/mod, so before
            # a scan we still accept something shaped like a real faction key.
            strict = self.choices_live_scanned
            if strict or "_fact_" not in key:
                if known_keys and len(self._apply_faction_filter(value)) > 1:
                    msg = f"'{value}' matches several factions — pick one from the list."
                elif strict:
                    msg = f"No faction matches '{value}' in the open campaign."
                else:
                    msg = (f"No faction matches '{value}'. Type a full faction key (e.g. mk_fact_venice) "
                           "or click 'Scan Running Game' to load the campaign's factions.")
                self._set_status(msg, tone="error")
                return
        try:
            profiles.resolve_profile({**self._profile(), "watched": [*self.raw["watched"], key]})
        except (OSError, ValueError, TypeError) as exc:
            self._set_status(str(exc) if value else "Choose a faction to add.", tone="error")
            return
        self.raw["watched"].append(key)
        self.new_faction.set("")
        self._apply_faction_filter("")
        self._refresh_roster(key)
        self._mark_profile_dirty()
        self._request_check()
        self._set_status(f"Added {self._faction_name(key)} ({key}).")

    def _randomize_roster_prompts(self, *, include_custom: bool = False) -> None:
        watched = list(self.raw.get("watched") or [])
        if not watched:
            self._set_status("Add at least one faction first before randomizing prompts.", tone="warn")
            return
        assigned = profiles.pick_random_prompts(watched, include_custom=include_custom)
        if not assigned:
            self._set_status("No prompt files available to assign.", tone="error")
            return
        factions_cfg = self.raw.setdefault("factions", {})
        for key, prompt_fn in assigned.items():
            entry = dict(factions_cfg.get(key) or {})
            entry["prompt"] = prompt_fn
            factions_cfg[key] = entry
        self._refresh_roster(self._selected_faction())
        self._mark_profile_dirty()
        self._request_check()
        self._set_status(f"Assigned random personality prompts to {len(assigned)} faction(s).")

    def _open_random_factions_dialog(self) -> None:
        state = profiles.cached_state()
        if not state or not (state.get("factions") or []):
            messagebox.showinfo(
                "No campaign snapshot yet",
                "Open a campaign in Attila and click 'Scan Running Game' first so the launcher can see the map and factions.",
                parent=self.root,
            )
            return
        dialog, frame = self._dialog("Pick N AI Factions", 480)
        ttk.Label(frame, text="Pick AI Factions Automatically", style="Heading.TLabel").pack(anchor="w")
        player_key = self.scanned_player or state.get("player_faction")
        player_note = f"around {self._faction_name(player_key)}" if player_key else "around the player"
        ttk.Label(
            frame,
            text=f"Choose how many AI factions to activate ({player_note} or anywhere in the world).",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(2, 10))

        form = ttk.Frame(frame)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)
        count_var = tk.StringVar(value=str(min(5, max(1, len(self.faction_labels) or 5))))
        mode_map = {
            "Random around player (nearby)": "random_nearby",
            "Nearest around player": "nearest",
            "Random across the world": "random_world",
        }
        mode_var = tk.StringVar(value="Random around player (nearby)")
        ttk.Label(form, text="Number of AI factions").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Spinbox(form, from_=1, to=max(1, min(profiles.MAX_FACTIONS, len(self.faction_labels) or 20)), textvariable=count_var, width=10).grid(
            row=0, column=1, sticky="w", pady=4,
        )
        self._field(form, 1, 0, "Selection mode", mode_var, tuple(mode_map))

        random_prompts_var = tk.BooleanVar(value=True)
        replace_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(frame, text="Assign random general personality prompts (★ universal archetypes)", variable=random_prompts_var).pack(anchor="w", pady=(8, 0))
        ttk.Checkbutton(frame, text="Replace current watched roster", variable=replace_var).pack(anchor="w", pady=(2, 0))

        def apply_pick() -> None:
            try:
                count = int(count_var.get().strip())
            except ValueError:
                messagebox.showerror("Pick N Factions", "Enter a valid number of factions.", parent=dialog)
                return
            mode = mode_map[mode_var.get()]
            existing = set(self.raw.get("watched") or [])
            exclude = set() if replace_var.get() else existing
            try:
                picked = profiles.select_ai_factions(state, count, mode, exclude=exclude)
            except ValueError as exc:
                messagebox.showerror("Pick N Factions", str(exc), parent=dialog)
                return
            if not picked:
                messagebox.showinfo("Pick N Factions", "No eligible AI factions found in the current snapshot.", parent=dialog)
                return
            if replace_var.get():
                self.raw["watched"] = list(picked)
            else:
                self.raw["watched"] = [*self.raw.get("watched", []), *picked]
            # Auto-detect human player so picked factions are never blocked by a stale pin
            if player_key and self.vars["player"].get().strip() and self.vars["player"].get().strip() != player_key:
                self.vars["player"].set("")
            if random_prompts_var.get():
                assigned = profiles.pick_random_prompts(picked)
                factions_cfg = self.raw.setdefault("factions", {})
                for key, prompt_fn in assigned.items():
                    entry = dict(factions_cfg.get(key) or {})
                    entry["prompt"] = prompt_fn
                    factions_cfg[key] = entry
            dialog.destroy()
            self._refresh_roster(picked[0])
            self._mark_profile_dirty()
            self._request_check()
            self._set_status(f"Selected {len(picked)} AI faction(s) ({mode_var.get().lower()}).")

        footer = ttk.Frame(frame)
        footer.pack(fill="x", pady=(12, 0))
        ttk.Button(footer, text="Cancel", command=dialog.destroy).pack(side="right")
        ttk.Button(footer, text="Apply", style="Primary.TButton", command=apply_pick).pack(side="right", padx=(0, 6))
        dialog.focus_set()

    def _remove_faction(self) -> None:
        selected = self._selected_faction()
        if selected:
            self.raw["watched"].remove(selected)
            self._refresh_roster()
            self._mark_profile_dirty()
            self._request_check()

    def _remove_invalid_factions(self) -> None:
        invalid = set(self._invalid_roster_keys())
        if not invalid:
            return
        self.raw["watched"] = [key for key in self.raw["watched"] if key not in invalid]
        self._refresh_roster()
        self._mark_profile_dirty()
        self._request_check()
        self.status.set(f"Removed {len(invalid)} faction(s) not present in the open campaign.")

    def _move_faction(self, direction: int) -> None:
        selected = self._selected_faction()
        watched = self.raw["watched"]
        if selected:
            index = watched.index(selected)
            target = index + direction
            if 0 <= target < len(watched):
                watched[index], watched[target] = watched[target], watched[index]
                self._refresh_roster(selected)
                self._mark_profile_dirty()
                self._request_check()

    def _edit_faction(self) -> None:
        key = self._selected_faction()
        if key is None:
            self.status.set("Select a faction in the roster first.")
            return
        settings = self.raw["factions"].get(key, {})
        dialog, frame = self._dialog(f"Edit Faction · {self._faction_name(key)}", 600)
        frame.columnconfigure(1, weight=1)
        ttk.Label(frame, text=f"{self._faction_name(key)} ({key})", style="Heading.TLabel").grid(row=0, columnspan=2, sticky="w")
        ttk.Label(frame, text="Pick a prompt, inspect its exact instructions, or set a custom AI model.",
                  style="Muted.TLabel").grid(row=1, columnspan=2, sticky="w", pady=(2, 10))
        provider = tk.StringVar(value=settings.get("agent", INHERIT))
        model = tk.StringVar(value=(settings["model"] or CLI_DEFAULT) if "model" in settings else "")
        thinking = tk.StringVar(value=(settings["thinking"] or CLI_DEFAULT) if "thinking" in settings else INHERIT)
        options = self._prompt_options(settings.get("prompt") or "")
        prompt = tk.StringVar(value=self._prompt_label(options, settings.get("prompt") or ""))
        use_global = tk.BooleanVar(value=settings.get("inherit_global", False))
        current = (provider.get(), model.get(), thinking.get())
        has_custom = use_global.get() or any(field in settings for field in ("agent", "model", "thinking"))
        level = tk.StringVar(value=next((name for name, values in AI_LEVELS.items() if values == current),
                                        "Custom model…" if has_custom else "Profile default"))
        choice = self._field(frame, 2, 0, "Model + thinking", level, ("Profile default", *AI_LEVELS, "Custom model…"))
        prompt_combo = self._field(frame, 3, 0, "Prompt", prompt, tuple(options))

        # Live prompt preview box + quick open/create buttons
        preview_box = ttk.LabelFrame(frame, text="Prompt preview", padding=(8, 5))
        preview_box.grid(row=4, columnspan=2, sticky="nsew", pady=(6, 4))
        frame.rowconfigure(4, weight=1)
        preview_text = self._text_pane(preview_box, height=7)
        preview_bar = ttk.Frame(preview_box)
        preview_bar.pack(fill="x", pady=(6, 0))

        def effective_prompt_filename() -> str:
            chosen = options.get(prompt.get(), "")
            if chosen:
                return chosen
            profile_default = self.vars["prompt"].get().strip()
            if profile_default:
                return profile_default
            return config.default_prompt_path(key).name

        def update_preview(_event: Any = None) -> None:
            fn = effective_prompt_filename()
            try:
                content = profiles.read_prompt(fn)
            except (OSError, ValueError) as exc:
                content = f"(Could not read {fn}: {exc})"
            self._write(preview_text, f"[{fn}]\n\n{content}")

        def open_in_editor() -> None:
            fn = effective_prompt_filename()
            dialog.destroy()
            self._open_prompt_in_editor(fn)

        def create_custom_for_faction() -> None:
            base_fn = effective_prompt_filename()
            try:
                base_text = profiles.read_prompt(base_fn)
            except (OSError, ValueError):
                base_text = PROMPT_STARTER_TEMPLATE
            short = key.rsplit("_fact_", 1)[-1]
            dialog.destroy()
            created = self._new_prompt(initial_name=f"custom_{short}", initial_text=base_text)
            if created:
                entry = dict(self.raw.get("factions", {}).get(key) or {})
                entry["prompt"] = created
                self.raw.setdefault("factions", {})[key] = entry
                self._refresh_roster(key)
                self._mark_profile_dirty()
                self._request_check()
                self.tabs.select(self.prompts_tab)

        def show_game_lore() -> None:
            root_str = self.vars["game_root"].get().strip()
            camp = self.scanned_campaign or self.vars["campaign_folder"].get().strip() or "main_attila"
            desc = get_faction_description(
                key,
                game_root=Path(root_str) if root_str else profiles.DEFAULT_GAME_ROOT,
                campaign_folder=camp,
                max_chars=2400,
            )
            if not desc:
                messagebox.showinfo(
                    f"In-game lore · {self._faction_name(key)}",
                    f"No official startpos description found for '{key}' in active packs ({camp}).",
                    parent=dialog,
                )
                return
            lore_win, lore_frame = self._dialog(f"In-Game Lore · {self._faction_name(key)}", 560)
            ttk.Label(lore_frame, text=f"{self._faction_name(key)} ({key})", style="Heading.TLabel").pack(anchor="w")
            status_note = (
                "Currently ENABLED — automatically appended with ruler profile to this faction's prompt."
                if self.vars["include_faction_lore"].get()
                else "Currently DISABLED — enable 'Include faction lore & ruler profile' to inject automatically."
            )
            ttk.Label(lore_frame, text=status_note, style="Muted.TLabel").pack(anchor="w", pady=(2, 8))
            lore_pane = self._text_pane(lore_frame, height=10)
            self._write(lore_pane, desc)
            ttk.Button(lore_frame, text="Close", style="Primary.TButton", command=lore_win.destroy).pack(anchor="e", pady=(8, 0))

        ttk.Button(preview_bar, text="Edit in Prompts", command=open_in_editor).pack(side="left", padx=(0, 6))
        ttk.Button(preview_bar, text="Duplicate as Custom…", command=create_custom_for_faction).pack(side="left", padx=(0, 6))
        ttk.Button(preview_bar, text="View Game Lore…", command=show_game_lore).pack(side="left")
        prompt_combo.bind("<<ComboboxSelected>>", update_preview)
        update_preview()

        custom = ttk.LabelFrame(frame, text="Custom model", padding=(8, 4))
        custom.columnconfigure(1, weight=1)
        custom.grid(row=5, columnspan=2, sticky="ew", pady=5)
        self._field(custom, 0, 0, "Provider", provider, (INHERIT, *profiles.AGENTS))
        f_model_box = self._field(custom, 1, 0, "Model name", model, (), editable=True)
        f_thinking_box = self._field(custom, 2, 0, "Thinking", thinking, (INHERIT, CLI_DEFAULT))
        self._bind_model_pickers(provider, model, thinking, f_model_box, f_thinking_box,
                                 thinking_extra=(INHERIT, CLI_DEFAULT))
        ttk.Label(custom, textvariable=self.model_status, style="Muted.TLabel").grid(row=4, columnspan=2, sticky="w")
        ttk.Checkbutton(custom, text="Start from the profile's global AI settings", variable=use_global).grid(
            row=3, columnspan=2, sticky="w",
        )

        def reveal_custom(_event: Any = None) -> None:
            if level.get() == "Custom model…":
                custom.grid()
            else:
                custom.grid_remove()

        choice.bind("<<ComboboxSelected>>", reveal_custom)
        reveal_custom()

        def apply() -> None:
            selected = level.get()
            assignment: dict[str, Any] = {}
            if selected in AI_LEVELS:
                assignment.update(zip(("agent", "model", "thinking"), AI_LEVELS[selected]))
            elif selected == "Custom model…":
                assignment["inherit_global"] = use_global.get()
                for field, value in (("agent", provider.get()), ("model", model.get().strip()),
                                     ("thinking", thinking.get())):
                    if value and value != INHERIT:
                        assignment[field] = None if value == CLI_DEFAULT else value
            if filename := options[prompt.get()]:
                assignment["prompt"] = filename
            draft = self._profile()
            draft["factions"] = {**draft["factions"], key: assignment}
            try:
                # Validate only the edited faction so an unrelated broken faction cannot deadlock repairs.
                profiles.resolve_profile({**draft, "watched": [key], "player": None})
            except (OSError, ValueError, TypeError) as exc:
                messagebox.showerror("Faction settings", str(exc), parent=dialog)
                return
            self.raw["factions"][key] = assignment
            dialog.destroy()
            self._refresh_roster(key)
            self._mark_profile_dirty()
            self._request_check()

        footer = ttk.Frame(frame)
        footer.grid(row=6, columnspan=2, sticky="e", pady=(8, 0))
        ttk.Button(footer, text="Cancel", command=dialog.destroy).pack(side="left", padx=(0, 6))
        ttk.Button(footer, text="Apply", style="Primary.TButton", command=apply).pack(side="left")
        dialog.focus_set()

    # ---- Campaign Feed ----

    def _build_live(self) -> None:
        strip = ttk.Frame(self.live_tab, style="Card.TFrame", padding=(13, 9))
        strip.pack(fill="x", pady=(0, 12))
        state = ttk.Frame(strip, style="Card.TFrame")
        state.pack(fill="x")
        ttk.Label(state, textvariable=self.turn_display, style="Section.TLabel").pack(side="left", padx=(0, 12))
        self.feed_badge = ttk.Label(state, textvariable=self.phase_display)
        self.feed_badge.pack(side="left")
        court_row = ttk.Frame(strip, style="Card.TFrame")
        court_row.pack(fill="x", pady=(6, 0))
        ttk.Label(court_row, text="Watched courts", style="Hint.TLabel").pack(side="left", padx=(0, 10))
        court_scroller = ttk.Frame(court_row, style="Card.TFrame")
        court_scroller.pack(side="left", fill="x", expand=True)
        canvas = tk.Canvas(court_scroller, background=PANEL, highlightthickness=0, height=29)
        canvas.pack(fill="x")
        scrollbar = ttk.Scrollbar(court_scroller, orient="horizontal", command=canvas.xview)
        canvas.configure(xscrollcommand=scrollbar.set)
        self.pills = ttk.Frame(canvas, style="Card.TFrame")
        canvas.create_window(0, 0, window=self.pills, anchor="w", tags="courts")

        def fit_courts(_event: tk.Event) -> None:
            canvas.coords("courts", 0, canvas.winfo_height() / 2)
            canvas.configure(scrollregion=canvas.bbox("all"))
            if self.pills.winfo_reqwidth() > canvas.winfo_width():
                scrollbar.pack(fill="x")
            else:
                scrollbar.pack_forget()

        canvas.bind("<Configure>", fit_courts)
        self.pills.bind("<Configure>", fit_courts)

        title = ttk.Frame(self.live_tab)
        title.pack(fill="x", pady=(0, 7))
        ttk.Label(title, text="Turn activity", style="Heading.TLabel").pack(side="left")
        ttk.Button(title, text="Clear Feed", command=self._clear_feed).pack(side="right", padx=(8, 0))
        self.show_technical = tk.BooleanVar()
        ttk.Checkbutton(title, text="Show technical details", variable=self.show_technical,
                        command=self._render_feed).pack(side="right")
        ttk.Label(self.live_tab, text="Follow what each court does between your turns.",
                  style="Muted.TLabel").pack(anchor="w", pady=(0, 8))
        self.live = self._text_pane(self.live_tab)
        self.live.tag_configure("title", foreground=GOLD, font=("Segoe UI", 11, "bold"), spacing1=8)
        self.live.tag_configure("error_title", foreground="#ffc2c4", font=("Segoe UI", 11, "bold"), spacing1=8)
        self.live.tag_configure("body", foreground=TEXT, spacing1=2, spacing3=6)
        self.live.tag_configure("technical", foreground=MUTED, font=("Consolas", 9), spacing1=3, spacing3=5)
        self._render_feed()

    def _clear_feed(self) -> None:
        self.feed_events.clear()
        self._render_feed()

    # ---- Diplomacy Chat ----

    def _build_chat(self) -> None:
        layout = ttk.Frame(self.chat_tab)
        layout.pack(fill="both", expand=True)
        layout.rowconfigure(0, weight=1)
        layout.columnconfigure(1, weight=1)
        sidebar = ttk.Frame(layout, style="Card.TFrame", padding=(10, 10))
        sidebar.grid(row=0, column=0, sticky="ns", padx=(0, 12))
        ttk.Label(sidebar, text="AI courts", style="Section.TLabel").pack(anchor="w")
        ttk.Label(sidebar, text="Choose who to write to.", style="Hint.TLabel").pack(anchor="w", pady=(2, 9))
        courts = ttk.Frame(sidebar, style="Card.TFrame")
        courts.pack(fill="both", expand=True)
        self.court_picker = ttk.Treeview(courts, show="", selectmode="browse", columns=("court",), height=12)
        self.court_picker.column("court", width=205, minwidth=174, stretch=True)
        self.court_picker.tag_configure("unread", foreground=GOLD, font=("Segoe UI", 10, "bold"))
        self.court_picker.tag_configure("dead", foreground="#7d8790")
        scroll = ttk.Scrollbar(courts, orient="vertical", command=self.court_picker.yview)
        self.court_picker.configure(yscrollcommand=scroll.set)
        self.court_picker.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.court_picker.bind("<<TreeviewSelect>>", self._select_court)

        conversation = ttk.Frame(layout)
        conversation.grid(row=0, column=1, sticky="nsew")
        self.court_title = tk.StringVar(value="Diplomacy Chat")
        self.chat_hint = tk.StringVar()
        chat_top = ttk.Frame(conversation)
        chat_top.pack(fill="x")
        ttk.Label(chat_top, textvariable=self.court_title, style="Heading.TLabel").pack(side="left")
        ttk.Checkbutton(chat_top, text="Sound alert", variable=self.chat_sound_enabled).pack(side="right")
        ttk.Button(chat_top, text="Pop-out Overlay", command=self._toggle_overlay).pack(side="right", padx=(0, 8))
        ttk.Button(chat_top, text="Borderless Attila", command=self._apply_borderless).pack(side="right", padx=(0, 6))
        self.chat_hint_label = ttk.Label(conversation, textvariable=self.chat_hint, style="Muted.TLabel")
        self.chat_hint_label.pack(anchor="w", pady=(2, 8))
        self.chat = self._text_pane(conversation)
        for name, color in (("player", "#304861"), ("ai", "#343c36")):
            self.chat.tag_configure(f"{name}_header", background=color, foreground=GOLD,
                                    font=("Segoe UI", 9, "bold"), spacing1=5, spacing3=3)
            self.chat.tag_configure(name, background=color, foreground=TEXT, spacing3=7)
        self.chat.tag_configure("chat_gap", font=("Segoe UI", 5))
        self.chat.bind("<Configure>", self._resize_chat)

        composer = ttk.Frame(conversation)
        composer.pack(fill="x", pady=(8, 0))
        self.message = tk.StringVar()
        self.chat_entry = ttk.Entry(composer, textvariable=self.message)
        self.chat_entry.pack(side="left", fill="x", expand=True, padx=(0, 7), ipady=4)
        self.chat_entry.bind("<Return>", lambda _: self._send_chat())
        self.buttons["send"] = ttk.Button(composer, text="Send", style="Primary.TButton", command=self._send_chat)
        self.buttons["send"].pack(side="right")
        self._render_chat()

    def _resize_chat(self, event: tk.Event) -> None:
        indent = max(50, event.width // 6)
        for prefix, left, right in (("player", indent, 9), ("ai", 9, indent)):
            for tag in (prefix, f"{prefix}_header"):
                self.chat.tag_configure(tag, lmargin1=left, lmargin2=left, rmargin=right)

    def _text_pane(self, frame: ttk.Frame, *, height: int = 8) -> tk.Text:
        panel = ttk.Frame(frame)
        panel.pack(fill="both", expand=True)
        content = tk.Text(panel, wrap="word", state="disabled", padx=11, pady=8, height=height, width=30,
                          background=INSET, foreground=TEXT, selectbackground="#3a536a", selectforeground=TEXT,
                          font=("Segoe UI", 10), relief="flat", highlightthickness=1, highlightbackground=EDGE)
        scroll = ttk.Scrollbar(panel, orient="vertical", command=content.yview)
        content.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        content.pack(side="left", fill="both", expand=True)
        return content

    @staticmethod
    def _write(widget: tk.Text, text: str, *, append: bool = False) -> None:
        at_end = widget.yview()[1] >= 0.99
        widget.configure(state="normal")
        if not append:
            widget.delete("1.0", "end")
        widget.insert("end", text)
        if append:
            excess = int(widget.index("end-1c").split(".")[0]) - 350
            if excess > 0:
                widget.delete("1.0", f"{excess + 1}.0")
        if at_end or not append:
            widget.see("end")
        widget.configure(state="disabled")

    def _render_pills(self) -> None:
        keys = self.active_courts or self.raw.get("watched", [])
        state = (bool(self.active_courts), self.turn_faction, tuple(sorted(self.dead_courts)),
                 *(self._faction_label(key) for key in keys))
        if self.pill_state == state:
            return
        self.pill_state = state
        for widget in self.pills.winfo_children():
            widget.destroy()
        if not keys:
            ttk.Label(self.pills, text="No courts selected", style="Hint.TLabel").pack(side="left")
        for key in keys:
            tone = "busy" if key == self.turn_faction else "good" if self._court_open(key) else "neutral"
            ttk.Label(self.pills, text=self._court_label(key), style=f"{tone}.Badge.TLabel").pack(
                side="left", padx=(0, 5),
            )

    def _update_session_display(self) -> None:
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
        self.phase_display.set(text)
        for label in (self.header_badge, self.feed_badge):
            label.configure(style=f"{tone}.Badge.TLabel")
        self._render_pills()

    def _feed_copy(self, record: dict[str, Any]) -> tuple[str, str]:
        event = record["event"]
        turn, key = record.get("turn"), record.get("faction_key")
        title = " · ".join(part for part in (f"Turn {turn}" if turn is not None else "",
                                              self._faction_name(key) if key else "") if part)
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
                labels = {"move_army": "army movement", "recruit_unit": "recruitment", "construct_building": "construction",
                          "repair_building": "repairs", "propose_deal": "a diplomatic offer",
                          "declare_war": "a declaration of war",
                          "attack_settlement": "an attack on a settlement", "attack_army": "an attack on an army"}
                for order in orders[:min(accepted, 16)]:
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
                (f"Treaty offer {verdict}.", *payments, str(record.get("reason") or "")),
            ).strip()
        if event == "popup_wait":
            return title or "Attila needs your input", "Respond to the open prompt in Attila to continue."
        if event == "session":
            phase = record.get("phase")
            if phase == "idle" and record.get("status") == "error":
                return "Session ended", "LLM AI stopped after a problem."
            if phase == "idle" and record.get("release_status"):
                return "Session ended", "LLM AI detached from the campaign."
            return {
                "watching": ("LLM AI connected", "Your watched courts are ready."),
                "paused": ("LLM AI paused", "Resume when you want LLM AI to take turns again."),
                "recovery": ("Controls need recovery", "Use Recover Controls to release game controls."),
            }.get(phase, ("", ""))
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

    def _insert_feed(self, record: dict[str, Any]) -> None:
        title, body = self._feed_copy(record)
        if title:
            is_err = record.get("event") in ("error", "worker_exit") or bool(record.get("error"))
            self.live.insert("end", f"{title}\n", "error_title" if is_err else "title")
            self.live.insert("end", f"{body}\n", "body")
        if self.show_technical.get():
            technical = record.get("text") if record["event"] == "diagnostic" else describe_event(record)
            if technical:
                self.live.insert("end", f"{technical}\n", "technical")

    def _render_feed(self) -> None:
        self.live.configure(state="normal")
        self.live.delete("1.0", "end")
        for record in self.feed_events:
            self._insert_feed(record)
        if self.live.index("end-1c") == "1.0":
            self.live.insert("end", "Turn activity will appear when you launch or attach to a campaign.", "body")
        self.live.see("end")
        self.live.configure(state="disabled")

    def _record_feed(self, record: dict[str, Any]) -> None:
        if record["event"] in ("chat_history", "chat_sent", "factions", "preflight"):
            return
        if len(self.feed_events) >= 400:
            del self.feed_events[:50]
            self.feed_events.append(record)
            self._render_feed()
            return
        at_end = self.live.yview()[1] >= 0.99
        self.feed_events.append(record)
        self.live.configure(state="normal")
        if self.live.get("1.0", "1.end").startswith("Turn activity will appear"):
            self.live.delete("1.0", "end")
        self._insert_feed(record)
        if self.live.index("end-1c") == "1.0":
            self.live.insert("end", "Turn activity will appear when you launch or attach to a campaign.", "body")
        if at_end:
            self.live.see("end")
        self.live.configure(state="disabled")

    def _check_signature(self) -> str:
        return json.dumps(self._profile(), sort_keys=True)

    def _cancel_check(self) -> None:
        if self.check_after is not None:
            self.root.after_cancel(self.check_after)
            self.check_after = None

    def _request_check(self, *, force: bool = False) -> None:
        self._cancel_check()
        if self.closing or not self.auto_poll:
            self._render_checks()
            return
        if force:
            self.checked_profile = None
        if self.phase == "idle" and self.checked_profile != self._check_signature():
            self.check_after = self.root.after(350, self._automatic_check)
        self._render_checks()

    def _automatic_check(self) -> None:
        self.check_after = None
        if self.phase == "idle" and not self.closing:
            self._setup_action("check")

    def _render_checks(self) -> None:
        checking = self.check_after is not None or self.setup_request in ("check", "install", "uninstall")
        failed = [check for check in self.checks if not check["ok"]]
        current = bool(self.raw and self.checked_profile == self._check_signature())
        bridge_missing = bool(current and any(check["label"] in BRIDGE_CHECKS for check in failed))
        empty_mod_fail = bool(
            current
            and self.raw.get("preset") != "mk1212"
            and any(check["label"] == "Active mod list" for check in failed)
            and self.active_mod_info.get("is_vanilla")
            and not self.vars["allow_vanilla"].get()
        )
        if checking:
            label, tone = "Checking setup…", "busy"
        elif not current:
            label, tone = "Setup not checked", "neutral"
        elif bridge_missing:
            label, tone = "Bridge needs install", "warning"
        elif failed:
            first_fail = failed[0]["label"]
            label, tone = f"Fix needed: {first_fail}", "warning"
        elif self.check_error:
            label, tone = f"Check error: {self.check_error[:48]}", "warning"
        elif self.attila_running:
            label, tone = "Ready to attach (Attila open)", "good"
        elif not self.vars["save_name"].get():
            label, tone = "Pick a save (or open Attila to attach)", "neutral"
        else:
            label, tone = "Ready to launch", "good"
        self.readiness.set(label)
        self.ready_badge.configure(style=f"{tone}.Badge.TLabel")
        if bridge_missing and self.phase == "idle" and not checking:
            self.fix_bridge.pack(side="left", padx=(7, 0))
        else:
            self.fix_bridge.pack_forget()
        if empty_mod_fail and self.phase == "idle" and not checking:
            self.enable_vanilla_btn.pack(side="left", padx=(7, 0))
        else:
            self.enable_vanilla_btn.pack_forget()
        if self.advanced is not None and hasattr(self, "checklist") and self.checklist.winfo_exists():
            if self.setup_request == "install":
                busy_label = "Installing bridge…"
            elif self.setup_request == "uninstall":
                busy_label = "Removing bridge…"
            else:
                busy_label = label
            self.settings_detail.set(busy_label)
            details = [
                f"{'✓' if check['ok'] else '✕'}  {check['label']}   {check['detail']}" for check in self.checks
            ] if current else []
            if current and self.check_error:
                details.append(self.check_error)
            self._write(self.checklist, "\n".join(details) or "Run Check Preflight to review each requirement.")

    def _set_buttons(self) -> None:
        states = action_states(self.phase)
        for name, button in self.buttons.items():
            enabled = states[name] and not self.closing
            if name == "send":
                enabled = enabled and self._court_open(self.court.get()) and self.pending_message is None
                self.chat_entry.state(["!disabled"] if enabled else ["disabled"])
            button.state(["!disabled"] if enabled else ["disabled"])
        for button in self.setup_buttons:
            button.state(["!disabled"] if self.phase == "idle" and not self.closing else ["disabled"])
        self._sync_remove_invalid_btn()
        self._update_prompt_dirty_state()
        active = self.phase not in ("idle", "checking")
        for controls in (self.buttons, self.header_controls):
            for name in ("pause", "stop", "recover"):
                button = controls[name]
                button.state(["!disabled"] if states[name] and not self.closing else ["disabled"])
                show = active and (name != "recover" or self.phase == "recovery" or self.session_error)
                if controls is self.header_controls and self.tabs.select() == str(self.setup_tab):
                    show = False
                if show:
                    if not button.winfo_manager():
                        button.pack(side="left", padx=(0, 5))
                else:
                    button.pack_forget()
            controls["pause"].configure(text="Resume AI" if self.phase == "paused" else "Pause AI")

    def _setup_action(self, name: str) -> None:
        if self.phase != "idle" or self.closing:
            return
        if name in ("start", "attach"):
            self._refresh_env_indicators()
            if name == "start" and self.attila_running:
                self.status.set("Attila is already running — click 'Attach to Running Game' instead (or close Attila first).")
                return
            if name == "attach" and not self.attila_running:
                self.status.set("Attila is not running — open a campaign in Attila first, or pick a save and click 'Play (Launch Attila)'.")
                return
        action_profile = None
        try:
            if name == "scan":
                command = {"cmd": name, "game_root": self.vars["game_root"].get()}
            else:
                profile = self._profile()
                action_profile = self._check_signature()
                if name in ("install", "uninstall"):
                    self._cancel_check()
                    raw_root = str(profile.get("game_root") or "").strip()
                    if not raw_root:
                        raise ValueError("Choose your Total War: ATTILA folder in Settings first.")
                    bridge_root = Path(raw_root).expanduser().resolve()
                    if name == "install" and not messagebox.askokcancel(
                        "Install bridge",
                        f"Install/sync the reader, writer and writer DLL for all detected campaigns "
                        f"(vanilla, DLCs, and active mods) under\n"
                        f"{bridge_root}? Attila must be closed.", parent=self.advanced or self.root,
                    ):
                        return
                    if name == "uninstall" and not messagebox.askokcancel(
                        "Uninstall bridge",
                        f"Remove the LLM AI bridge scripts and state_writer.dll from\n"
                        f"{bridge_root}?\n(TWASE is kept so other mods keep working. Attila must be closed.)",
                        parent=self.advanced or self.root,
                    ):
                        return
                    if self.phase != "idle" or self.closing:
                        return
                    command = {"cmd": name, "profile": profile}
                else:
                    resolved = profiles.resolve_profile(profile)
                    if name == "start" and not resolved.save_name:
                        raise ValueError("Select a Save game before launching Attila (or open Attila and use Attach).")
                    command = {"cmd": name, "profile": profile}
            self.client.send(command)
        except (OSError, ValueError, TypeError) as exc:
            self.status.set(str(exc))
            if name == "check":
                self.checked_profile = action_profile
                self.checks = []
                self.check_error = str(exc)
            self._render_checks()
            return

        self._cancel_check()
        self.check_profile = action_profile
        self.setup_request = name
        self.phase = "starting" if name in ("start", "attach") else "checking"
        if name in ("start", "attach"):
            self.session_error = False
            self.turn_display.set("Turn —")
            self.feed_events.clear()
            self._render_feed()
            self.tabs.select(self.live_tab)
        elif name == "scan":
            self.choice_status.set("Reading factions from the running Attila campaign…")
        self.status.set("")
        self._set_buttons()
        self._update_session_display()
        self._render_checks()

    def _control(self, name: str) -> None:
        pending_ctrl = getattr(self, "_pending_control", None)
        if name in ("pause", "resume", "recover") and pending_ctrl == (name, self.phase):
            return
        try:
            self.client.send({"cmd": name})
        except (OSError, ValueError) as exc:
            self.status.set(str(exc))
            return
        if name in ("pause", "resume", "recover"):
            self._pending_control = (name, self.phase)

    def _chat_visible(self) -> bool:
        return self.tabs.select() == str(self.chat_tab) or (hasattr(self, "overlay") and self.overlay.is_visible)

    def _overlay_hotkey_label(self) -> str:
        if "overlay_hotkey" not in self.vars:
            return "F9"
        return str(self.vars["overlay_hotkey"].get() or "Off")

    def _sync_overlay_hotkey(self) -> None:
        if not hasattr(self, "hotkey") or self.closing or not self.auto_poll:
            return
        spec = self._overlay_hotkey_label()
        try:
            ok = self.hotkey.start(spec)
        except ValueError:
            ok = False
        if not ok and spec != "Off":
            self._set_status(f"Overlay hotkey '{spec}' is in use by another app — pick another in Settings.", tone="warn")

    def _toggle_overlay(self) -> None:
        if self.closing or not hasattr(self, "overlay"):
            return
        self.overlay.toggle()
        if self.overlay.is_visible:
            self._read_court()
            self._sync_overlay()

    def _overlay_select_court(self, key: str) -> None:
        if key == self.court.get():
            return
        self.court.set(key)
        if key in self.court_picker.get_children():
            self.court_picker.selection_set(key)
        self._read_court()
        self._set_buttons()

    def _overlay_send(self, text: str) -> bool:
        if self.phase != "watching" or not self._court_open(self.court.get()) or self.pending_message is not None:
            return False
        clean = text.strip()
        if not clean or len(clean) > MAX_CHAT_TEXT:
            self.status.set(f"Enter a message up to {MAX_CHAT_TEXT} characters.")
            return False
        if self._control_court("send_chat", text=clean):
            self.pending_message = clean
            self._set_buttons()
            return True
        return False

    def _apply_borderless(self, *, quiet: bool = False) -> None:
        ok, msg = overlay_mod.apply_borderless_attila()
        if ok or not quiet:
            self._set_status(msg, tone="info" if ok else "warn")
            if hasattr(self, "overlay") and self.overlay.is_visible:
                self.overlay.hint_var.set(msg)

    def _sync_overlay(self) -> None:
        if not hasattr(self, "overlay") or self.closing:
            return
        keys = self.active_courts or self.raw.get("watched", [])
        courts = [(k, self._court_label(k), self.unread.get(k, 0)) for k in keys]
        key = self.court.get()
        can_send = (
            self.phase == "watching"
            and self._court_open(key)
            and self.pending_message is None
        )
        self.overlay.sync(
            courts=courts,
            selected_key=key,
            messages=self.histories.get(key),
            hint=self.chat_hint.get(),
            can_send=can_send,
        )

    def _tab_changed(self, _event: Any) -> None:
        self._set_buttons()
        if self._chat_visible():
            self._read_court()

    def _court_open(self, key: str) -> bool:
        """Return True when `key` is a live court in the running session that can receive messages."""
        return key in self.active_courts and key not in self.dead_courts

    def _court_label(self, key: str) -> str:
        name = self._faction_name(key)
        return f"{name} († eliminated)" if key in self.dead_courts else name

    def _render_courts(self) -> None:
        keys = self.active_courts or self.raw.get("watched", [])
        existing = self.court_picker.get_children()
        if tuple(keys) != existing:
            self.court_picker.delete(*existing)
            for key in keys:
                self.court_picker.insert("", "end", iid=key)
        for key in keys:
            count = self.unread.get(key, 0)
            label = self._court_label(key)
            tags = ("dead",) if key in self.dead_courts else ("unread",) if count else ()
            self.court_picker.item(key, values=(f"{label} ({count})" if count else label,), tags=tags)
        key = self.court.get()
        if key not in keys:
            key = keys[0] if keys else ""
            self.court.set(key)
            self._render_chat()
        if key and self.court_picker.selection() != (key,):
            self.court_picker.selection_set(key)
        self._sync_overlay()

    def _render_chat(self) -> None:
        key = self.court.get()
        name = self._faction_name(key) if key else ""
        self.court_title.set(f"{name} court" if key else "Diplomacy Chat")
        awaiting = key in self.awaiting_reply and self.phase != "paused"
        if key in self.dead_courts:
            hint = f"{name} has been eliminated — this court can no longer receive messages."
        elif awaiting:
            hint = f"Awaiting {name}’s reply…"
        elif self.phase == "paused":
            hint = "Resume LLM AI to send a message."
        elif key in self.active_courts:
            hint = "Write to this court about trade, treaties or the war."
        else:
            hint = "Launch or attach to a campaign to open court chat."
        self.chat_hint.set(hint)
        self.chat_hint_label.configure(style="busy.Badge.TLabel" if awaiting else "Muted.TLabel")
        self.chat_messages = self.histories.get(key)
        self.chat.configure(state="normal")
        self.chat.delete("1.0", "end")
        if not self.chat_messages:
            self.chat.insert("end", "Messages with this court will appear here.")
        for message in self.chat_messages or []:
            from_court = message.get("sender") == key
            tag = "ai" if from_court else "player"
            who = "AI Court" if from_court else "You"
            when = f"  ·  Turn {message['turn']}" if message.get("turn") is not None else ""
            self.chat.insert("end", f"{who}{when}\n", f"{tag}_header")
            self.chat.insert("end", f"{message['text']}\n", tag)
            self.chat.insert("end", "\n", "chat_gap")
        self.chat.see("end")
        self.chat.configure(state="disabled")
        self._sync_overlay()

    def _select_court(self, _event: Any = None) -> None:
        selected = self.court_picker.selection()
        if selected and selected[0] != self.court.get():
            self.court.set(selected[0])
            self._read_court()
            self._set_buttons()

    def _update_chat_tab_badge(self) -> None:
        total = sum(self.unread.values())
        label = f"Diplomacy Chat ({total})" if total > 0 else "Diplomacy Chat"
        try:
            self.tabs.tab(self.chat_tab, text=label)
        except tk.TclError:
            pass

    def _notify_incoming_message(self, key: str, count: int) -> None:
        name = self._faction_name(key)
        plural = "messages" if count > 1 else "message"
        self._set_status(f"New diplomatic {plural} from {name} — check Diplomacy Chat.", tone="warn")
        if self.chat_sound_enabled.get() and winsound is not None:
            try:
                winsound.MessageBeep(winsound.MB_ICONASTERISK)
            except Exception:  # noqa: BLE001
                pass
        _flash_taskbar_non_intrusive(self.root)

    def _read_court(self) -> None:
        key = self.court.get()
        if self.unread.pop(key, None):
            self._render_courts()
            self._update_chat_tab_badge()
        self._render_chat()
        if key in self.active_courts and self.phase in ("watching", "paused"):
            self._control_court("chat_history")

    def _control_court(self, name: str, *, key: str | None = None, **fields: Any) -> bool:
        try:
            self.client.send({"cmd": name, "faction_key": key or self.court.get(), **fields})
        except (OSError, ValueError) as exc:
            self.status.set(str(exc))
            return False
        return True

    def _send_chat(self) -> None:
        if self.phase != "watching" or not self._court_open(self.court.get()) or self.pending_message is not None:
            return
        text = self.message.get().strip()
        if not text or len(text) > MAX_CHAT_TEXT:
            self.status.set(f"Enter a message up to {MAX_CHAT_TEXT} characters.")
        elif self._control_court("send_chat", text=text):
            self.pending_message = text
            self._set_buttons()

    def _poll_chat(self) -> None:
        if self.closing:
            return
        if self.phase in ("watching", "paused") and self.active_courts:
            selected = self.court.get() if self._chat_visible() else ""
            if selected in self.active_courts:
                self._control_court("chat_history", key=selected)
            others = [key for key in self.active_courts if key != selected]
            if others:
                self._control_court("chat_history", key=others[self.chat_poll_index % len(others)])
                self.chat_poll_index += 1
        self.root.after(700, self._poll_chat)

    def _receive_history(self, key: str, messages: list[dict[str, Any]]) -> None:
        if key not in self.active_courts:
            return
        previous = self.histories.get(key)
        if previous == messages:
            return
        self.histories[key] = messages
        if previous:
            identity = lambda msg: (msg.get("sender"), msg.get("recipient"), msg.get("text"),
                                    msg.get("turn") if msg.get("sender") == key else None)
            before = [identity(message) for message in previous]
            after = [identity(message) for message in messages]
            overlap = next((n for n in range(min(len(before), len(after)), 0, -1)
                            if before[-n:] == after[:n]), 0)
            additions = messages[overlap:]
        else:
            additions = messages
        replies = sum(message.get("sender") == key for message in additions)
        viewing = self._chat_visible() and key == self.court.get()
        was_awaiting = key in self.awaiting_reply
        if replies:
            self.awaiting_reply.discard(key)
            if not viewing:
                self.unread[key] = self.unread.get(key, 0) + replies
                self._render_courts()
                self._update_chat_tab_badge()
            if previous is not None or was_awaiting:
                self._notify_incoming_message(key, replies)
        if key == self.court.get():
            self._render_chat()

    def _drain(self) -> None:
        if self._hotkey_event.is_set():
            self._hotkey_event.clear()
            self._toggle_overlay()
        for _ in range(75):
            try:
                record = self.client.events.get_nowait()
            except queue.Empty:
                break
            self._handle(record)
        proc = self.client.process
        if self.closing and (proc is None or proc.poll() is not None):
            if hasattr(self, "hotkey"):
                self.hotkey.stop()
            if hasattr(self, "overlay"):
                self.overlay.destroy()
            self.root.destroy()
        else:
            self.root.after(50, self._drain)

    def _reset_chat(self) -> None:
        self.active_courts = []
        self.histories.clear()
        self.unread.clear()
        self.awaiting_reply.clear()
        self.dead_courts.clear()
        self.pending_message = None
        self.chat_poll_index = 0
        self._update_chat_tab_badge()

    def _handle_session(self, record: dict[str, Any]) -> None:
        previous = self.phase
        self.phase = record.get("phase", "idle")
        self._pending_control = None
        if self.phase != "watching":
            self.turn_faction = None
            self.thinking_faction = None
            self.popup_waiting = False
        if "faction_keys" in record:
            self.active_courts = record["faction_keys"]
            # The worker re-prunes dead factions and resets its dead-court set on every (re)start.
            self.dead_courts.clear()
            if previous == "starting" and not self.session_error:
                self.status.set("")
        elif self.phase == "idle" and previous not in ("idle", "checking"):
            self._reset_chat()
        if self.phase == "recovery":
            self.session_error = True
            self.status.set("LLM AI could not confirm that all game controls were released.")
        elif self.phase == "paused" and record.get("reason"):
            reason_text = str(record["reason"]).strip()
            reason_low = reason_text.lower()
            if any(tok in reason_low for tok in ("popup", "battle", "dilemma", "diplomacy", "prompt", "warning")):
                self.status.set("Check Attila for a prompt before resuming.")
            else:
                self.status.set(f"Paused: {reason_text}")
        elif record.get("status") == "error" and previous != "checking":
            self.session_error = True
        elif self.phase == "idle" and record.get("release_status") and not self.session_error:
            self.status.set("LLM AI disconnected.")
        if self.phase == "idle":
            self.setup_request = None
            self.check_profile = None
            self._request_check()
        if self.phase == "watching" and previous != "watching" and self.vars.get("borderless_attila") and self.vars["borderless_attila"].get():
            self._apply_borderless(quiet=True)
        self._render_courts()
        self._render_chat()
        self._set_buttons()
        self._update_session_display()
        self._render_checks()

    def _handle(self, record: dict[str, Any]) -> None:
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
            self.status.set("Companion disconnected. Game controls could not be confirmed." if was_active
                            else "Companion disconnected. Try the action again.")
            if not was_active:
                self.checked_profile = self._check_signature()
                self.checks = []
                self.check_error = "The companion worker exited."
            self._reset_chat()
            self._handle_session({"phase": "idle"})
            if was_active:
                self._record_feed({"event": "worker_exit"})
            return
        if event == "session":
            self._handle_session(record)
        elif event == "factions":
            self.choices = record["choices"]
            self.choices_live_scanned = True
            self.scanned_player = record.get("player")
            self.scanned_campaign = record.get("campaign")
            pinned_player = self.vars["player"].get().strip()
            if self.scanned_player and pinned_player and pinned_player != self.scanned_player:
                self.vars["player"].set("")
                self._mark_profile_dirty()
                self._set_status(
                    f"Cleared pinned player '{pinned_player}' (open game player is {self._faction_name(self.scanned_player)}).",
                    tone="warn",
                )
            self.faction_names.update(profiles.cached_faction_names())
            self._update_choices()
            watched_before = list(self.raw.get("watched", []))
            inv_before = self._invalid_roster_keys()
            pruned_human: list[str] = []
            pruned_dead: list[str] = []
            # Only auto-prune the editable roster during idle Scan; during active Play/Attach/Resume
            # let the worker exclude dead/human factions for this session without dirtying the saved profile.
            if self.phase in ("idle", "checking") and inv_before and len(inv_before) < len(watched_before):
                inv_set = set(inv_before)
                for k in watched_before:
                    if k in inv_set:
                        if self.scanned_player and k == self.scanned_player:
                            pruned_human.append(k)
                        else:
                            pruned_dead.append(k)
                self.raw["watched"] = [k for k in watched_before if k not in inv_set]
                self._mark_profile_dirty()
            self._refresh_roster(self._selected_faction())
            count = len(self.faction_labels)
            turn = record.get("turn")
            player_str = f" · Player: {self._faction_name(self.scanned_player)}" if self.scanned_player else ""
            inv = self._invalid_roster_keys()
            pruned_notes: list[str] = []
            if pruned_human:
                pruned_notes.append(f"Excluded your faction ({self._faction_name(pruned_human[0])})")
            if pruned_dead:
                pruned_notes.append(
                    f"Cleared {len(pruned_dead)} dead/unavailable ({', '.join(self._faction_name(k) for k in pruned_dead[:4])}"
                    + ("…" if len(pruned_dead) > 4 else "")
                    + ")"
                )
            pruned_str = (" · " + "; ".join(pruned_notes)) if pruned_notes else ""
            inv_str = f" · ⚠ {len(inv)} roster entry invalid (click Remove Invalid)" if inv else ""
            self.choice_status.set(
                f"Scanned open campaign ({self.scanned_campaign or 'live'}): {count} AI factions"
                + (f" · Turn {turn}" if turn is not None else "")
                + player_str
                + pruned_str
                + inv_str
                + "."
            )
            if pruned_notes:
                self._set_status(
                    "Updated selection from open campaign: " + "; ".join(pruned_notes) + ".",
                    tone="warn",
                )
        elif event == "preflight":
            self.checked_profile = self.check_profile or self._check_signature()
            self.checks = record["checks"]
            self.check_error = ""
            if "attila_running" in record:
                self._refresh_env_indicators(attila_running=bool(record["attila_running"]))
            self._render_checks()
        elif event == "pruned_dead_factions":
            dead = [k for k in record.get("factions") or [] if isinstance(k, str)]
            if dead:
                self._set_status(
                    "Skipped eliminated faction(s) for this session: "
                    + ", ".join(self._faction_name(k) for k in dead) + ".",
                    tone="warn",
                )
        elif event == "courts_eliminated":
            dead = [k for k in record.get("factions") or [] if isinstance(k, str)]
            self.dead_courts.update(dead)
            self.awaiting_reply.difference_update(dead)
            if record.get("all_eliminated"):
                self._set_status("All LLM factions have been eliminated — stopping ATTILA LLM AI.", tone="warn")
            elif dead:
                self._set_status(
                    "Eliminated: " + ", ".join(self._faction_name(k) for k in dead)
                    + " — their diplomacy courts are now closed.",
                    tone="warn",
                )
            self._render_courts()
            self._render_chat()
            self._render_pills()
            self._set_buttons()
        elif event == "chat_history":
            self._receive_history(record.get("faction_key"), record["messages"])
        elif event == "chat_sent":
            key = record.get("faction_key")
            if key in self.active_courts:
                self.awaiting_reply.add(key)
            if self.message.get().strip() == self.pending_message:
                self.message.set("")
            self.pending_message = None
            self._set_buttons()
            if key == self.court.get():
                self._render_chat()
        elif event == "error":
            self._pending_control = None
            was_sending = self.pending_message is not None
            self.pending_message = None
            err_msg = str(record.get("error") or "Unknown error").strip()
            if self.setup_request == "scan":
                self.choice_status.set("Open a campaign in Attila, then click 'Scan Running Game' again.")
                self.status.set(f"Scan failed: {err_msg[:140]}")
            elif self.setup_request in ("check", "install", "uninstall"):
                if self.setup_request == "check" or self.checked_profile != self.check_profile:
                    self.checks = []
                self.checked_profile = self.check_profile
                self.check_error = err_msg or "The setup check failed."
                self.status.set(f"Setup check: {err_msg[:140]}")
            elif self.phase == "starting" and any(not check["ok"] for check in self.checks):
                self.status.set(f"Cannot start: {err_msg[:140]}")
            elif was_sending:
                self.status.set(f"Your message could not be sent: {err_msg[:140]}")
            else:
                self.status.set(f"LLM AI issue: {err_msg[:140]}")
                self.session_error = self.phase in ("starting", "watching", "pausing", "paused", "recovery")
            self._set_buttons()
        elif event == "recovered":
            self.session_error = False
            self.status.set("Game controls restored.")
            self._set_buttons()
        if event in ("factions", "turn_held", "turn_report", "planning_started", "popup_wait"):
            if record.get("turn") is not None and (event != "factions" or self.phase != "checking"):
                self.turn_display.set(f"Turn {record['turn']}")
        if event in ("ready", "turn_held", "planning_started", "orders_acknowledged", "popup_wait",
                     "turn_released", "turn_report", "stopped", "error"):
            if event in ("turn_held", "planning_started"):
                self.turn_faction = record.get("faction_key")
            elif event in ("turn_released", "turn_report", "stopped"):
                self.turn_faction = None
            if event == "planning_started":
                self.thinking_faction = record.get("faction_key")
            elif event in ("orders_acknowledged", "turn_released", "turn_report", "stopped", "error"):
                self.thinking_faction = None
            self.popup_waiting = event == "popup_wait"
            self._update_session_display()
        self._record_feed(record)

    def _close(self) -> None:
        if self.closing:
            # Second close attempt force-terminates a wedged worker so the window never locks up.
            proc = self.client.process
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
            if hasattr(self, "hotkey"):
                self.hotkey.stop()
            if hasattr(self, "overlay"):
                self.overlay.destroy()
            try:
                self.root.destroy()
            except tk.TclError:
                pass
            return
        if not self._confirm_discard_prompt():
            return
        if not self._confirm_discard_profile():
            return
        if self.phase == "recovery":
            close = messagebox.askokcancel(
                "Release unconfirmed",
                "The worker has a pending recovery. Closing now will make one final cleanup attempt.",
                parent=self.root,
            )
            if not close:
                return
        self.closing = True
        self._cancel_check()
        if hasattr(self, "hotkey"):
            self.hotkey.stop()
        if hasattr(self, "overlay"):
            self.overlay.destroy()
        self._set_buttons()
        self._set_status("Closing after session cleanup…")
        try:
            self.client.close()
        except OSError:
            pass
        if not self.auto_poll:
            self.root.destroy()


def _should_keep_bridge_results() -> bool:
    """Honor config.DEBUG_KEEP_BRIDGE_RESULTS or any saved profile with debug_keep_bridge_results=True."""
    if getattr(config, "DEBUG_KEEP_BRIDGE_RESULTS", False):
        return True
    try:
        prof_dir = profiles.DATA_DIR / "profiles"
        if prof_dir.is_dir():
            for p in prof_dir.glob("*.json"):
                try:
                    raw = json.loads(p.read_text(encoding="utf-8"))
                    if isinstance(raw, dict) and raw.get("debug_keep_bridge_results") is True:
                        return True
                except (OSError, ValueError):
                    continue
    except OSError:
        pass
    return False


def _prune_old_bridge_results() -> None:
    """Remove old per-command result files left by earlier sessions (runs in the background)."""
    try:
        app_paths.ensure_runtime_sys_paths()
        import write as sw_write

        sw_write.prune_stale_results()
    except Exception:  # cleanup must never stop the launcher
        pass


def main() -> None:
    if not _should_keep_bridge_results():
        threading.Thread(target=_prune_old_bridge_results, name="prune-results", daemon=True).start()
    root = tk.Tk()
    icon_path = app_paths.bundle_root() / "campaign_data" / "launcher" / "assets" / "app_icon.ico"
    if icon_path.is_file():
        try:
            root.iconbitmap(default=str(icon_path))
        except tk.TclError:
            pass
    Launcher(root)
    root.mainloop()


if __name__ == "__main__":
    main()
