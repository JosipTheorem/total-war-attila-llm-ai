"""Automatic turn watcher for one or more AI factions in Total War: ATTILA.

Play your human faction normally and click End Turn whenever ready. This watcher
queues a ``FactionTurnStart`` hold on the target AI faction (locking native CAI
movement and calling ``disable_end_turn(true)``), waits until Attila settles at
``FactionAboutToEndTurn``, pulls a fresh mid-turn snapshot via ``state_reader``,
runs ``faction_ai`` in ``mid_turn=True`` mode, executes orders, saves memory,
and releases the turn cleanly before re-arming for the next turn.
"""

from __future__ import annotations

import argparse
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FutureTimeoutError
_PREWARM_EXECUTOR_CLS = ThreadPoolExecutor
from contextlib import nullcontext
import ctypes
from ctypes import wintypes
import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

import app_paths

app_paths.ensure_runtime_sys_paths()
REPO_ROOT = app_paths.bundle_root()
STATE_WRITER_DIR = app_paths.state_writer_dir()
START_GAME_DIR = REPO_ROOT / "game_controler" / "start_game_continue"
END_TURN_DIR = REPO_ROOT / "game_controler" / "end_turn"

import end_turn as et_mod  # noqa: E402
import launch_continue as lc_mod  # noqa: E402
import write as sw_write  # noqa: E402

from . import config, diplomatic_chat, settle  # noqa: E402
from . import run_turn as _rt_mod  # noqa: E402
from .draft_timing import CLICK, DraftTiming, PLAYER_START  # noqa: E402
from .briefing import build_briefing, proposer_diplomatic_standing
from .split_turn import matches_held_turn
from ..ollama_agent import client as ollama_client  # noqa: E402
from ..usage_limits import is_usage_limit, limited_model, reset_time  # noqa: E402
from .telemetry import TurnTiming
from .faction_lore import get_faction_description, inject_faction_lore  # noqa: E402
from .memory import (  # noqa: E402
    apply_memory_update,
    apply_ready_strategic_plan,
    bind_strategic_plan,
    load_memory,
    note_accepted_offer,
    save_memory,
    should_run_strategic_review,
    sync_memory_for_turn,
)
from .planner import (  # noqa: E402
    TurnSession,
    build_chat_state_delta,
    plan_diplomacy_response,
    plan_player_chat_reply,
    plan_strategic_review,
)
from .run_turn import (  # noqa: E402
    DEFAULT_PROMPT_FILE,
    DEFAULT_STATE_FILE,
    ModelUnavailableError,
    StateReadTimeout,
    _resolve_ai_override,
    default_memory_path,
    refresh_live_state,
    run_faction_turn,
)

ASYNC_ORDER_TYPES = frozenset(
    {
        "move_army",
        "attack_settlement",
        "attack_army",
    }
)
BATTLE_POPUP_IDS = frozenset({"popup_pre_battle", "popup_battle_results", "autoresolve_panel"})
ROUTINE_DIPLOMACY_ACTIONS = frozenset({"trade_agreement", "non_aggression_pact", "military_access"})
DIP_RPC_PIPE_NAME = r"\\.\pipe\tw_attila_dip_rpc"
MAX_EARLY_PREWARM_FACTIONS = 5
PLAN_AHEAD_FACTIONS = 2  # how many coming factions are drafted during a hold


def _safe_close_session(sess: Any) -> None:
    if sess is None:
        return
    try:
        sess.close()
    except Exception:  # noqa: BLE001
        pass


def _session_is_usable(sess: Any) -> bool:
    if sess is None or not getattr(sess, "is_alive", False):
        return False
    is_stale_fn = getattr(sess, "is_stale", None)
    if callable(is_stale_fn) and is_stale_fn():
        return False
    return True


class _SessionPrewarmPool:
    """Background pool that pre-boots idle TurnSessions before a faction's hold triggers.

    Keeps slow CLI boot (`agy` ~2-2.5s) and synchronous RPC handshakes (`codex` ~0.3-1.8s)
    off the turn-hold critical path while guaranteeing zero leaked subprocesses on reload,
    cancel, popup interruption, or shutdown.
    """

    def __init__(self, *, max_workers: int = 2) -> None:
        self._lock = threading.Lock()
        self._closed = False
        self._gen = 0
        self._entries: dict[str, dict[str, Any]] = {}
        self._pool = _PREWARM_EXECUTOR_CLS(
            max_workers=max(1, int(max_workers)),
            thread_name_prefix="watch_prewarm",
        )

    def active_count(self) -> int:
        with self._lock:
            return len(self._entries)

    def _discard_future(self, fut: Future[Any]) -> None:
        def _cleanup(done_fut: Future[Any]) -> None:
            if done_fut.cancelled():
                return
            try:
                sess = done_fut.result()
            except Exception:  # noqa: BLE001
                return
            _safe_close_session(sess)

        if not fut.cancel():
            fut.add_done_callback(_cleanup)

    def schedule(self, faction_key: str, *, key: tuple[Any, ...], factory: Callable[[], Any]) -> None:
        stale_fut: Future[Any] | None = None
        try:
            with self._lock:
                if self._closed:
                    return
                existing = self._entries.get(faction_key)
                if existing is not None:
                    prev_fut = existing["fut"]
                    if existing["key"] == key and not existing["cancelled"]:
                        if not prev_fut.done():
                            return
                        try:
                            prev_sess = prev_fut.result()
                        except Exception:  # noqa: BLE001
                            prev_sess = None
                        if _session_is_usable(prev_sess):
                            return
                    existing["cancelled"] = True
                    stale_fut = prev_fut
                    self._entries.pop(faction_key, None)

                self._gen += 1
                entry: dict[str, Any] = {
                    "key": key,
                    "gen": self._gen,
                    "fut": None,
                    "claimed": False,
                    "cancelled": False,
                }

                def _build(slot: dict[str, Any] = entry) -> Any:
                    with self._lock:
                        if self._closed or slot["cancelled"]:
                            return None
                    sess: Any = None
                    try:
                        sess = factory()
                        sess.prestart()
                    except Exception:  # noqa: BLE001
                        _safe_close_session(sess)
                        return None
                    with self._lock:
                        should_close = (
                            self._closed
                            or slot["cancelled"]
                            or (not slot["claimed"] and self._entries.get(faction_key) is not slot)
                        )
                    if should_close:
                        _safe_close_session(sess)
                        return None
                    return sess

                try:
                    fut = self._pool.submit(_build)
                except RuntimeError:
                    return
                entry["fut"] = fut
                self._entries[faction_key] = entry
        finally:
            if stale_fut is not None:
                self._discard_future(stale_fut)

    def wait_started(self, faction_key: str, *, timeout_s: float = 0.25) -> None:
        with self._lock:
            entry = self._entries.get(faction_key)
        if entry is None:
            return
        fut = entry["fut"]
        if fut.done():
            return
        try:
            fut.result(timeout=max(0.0, float(timeout_s)))
        except Exception:  # noqa: BLE001
            pass

    def take(self, faction_key: str, *, wait_s: float = 10.0) -> Any | None:
        with self._lock:
            entry = self._entries.pop(faction_key, None)
            if entry is None or entry["cancelled"]:
                return None
            # Mark claimed before waiting so an in-flight _build() hands the live session to us
            # instead of treating the popped slot as superseded and closing it.
            entry["claimed"] = True
            fut = entry["fut"]
        try:
            sess = fut.result(timeout=max(0.0, float(wait_s)))
        except FutureTimeoutError:
            with self._lock:
                entry["cancelled"] = True
            self._discard_future(fut)
            return None
        except Exception:  # noqa: BLE001
            return None
        with self._lock:
            closed_now = self._closed
        if closed_now or not _session_is_usable(sess):
            _safe_close_session(sess)
            return None
        return sess

    def close_faction(self, faction_key: str) -> None:
        with self._lock:
            entry = self._entries.pop(faction_key, None)
            if entry is not None:
                entry["cancelled"] = True
        if entry is not None:
            self._discard_future(entry["fut"])

    def close_all(self) -> None:
        with self._lock:
            items = list(self._entries.values())
            self._entries.clear()
            for entry in items:
                entry["cancelled"] = True
        for entry in items:
            self._discard_future(entry["fut"])

    def shutdown(self) -> None:
        with self._lock:
            self._closed = True
            items = list(self._entries.values())
            self._entries.clear()
            for entry in items:
                entry["cancelled"] = True
        for entry in items:
            self._discard_future(entry["fut"])
        self._pool.shutdown(wait=False)


def _extract_planned_war_targets(
    memory: dict[str, Any] | None,
    state_obj: dict[str, Any] | None = None,
    policy: dict[str, Any] | None = None,
) -> set[str]:
    """Collect factions the AI is currently preparing to attack from memory, strategic plan, and policy."""
    targets: set[str] = set()
    if isinstance(policy, dict):
        for fk in policy.get("war_targets") or []:
            if isinstance(fk, str) and fk.strip():
                targets.add(fk.strip())
    if not isinstance(memory, dict):
        return targets

    region_owner: dict[str, str] = {}
    if isinstance(state_obj, dict):
        for reg in state_obj.get("regions") or []:
            if isinstance(reg, dict) and isinstance(reg.get("key"), str) and isinstance(reg.get("owner"), str):
                region_owner[reg["key"]] = reg["owner"]

    sp = memory.get("strategic_plan")
    if isinstance(sp, dict):
        obj = sp.get("objective")
        if isinstance(obj, dict) and isinstance(obj.get("requires_war_with"), str) and obj["requires_war_with"].strip():
            targets.add(obj["requires_war_with"].strip())
        for move in sp.get("diplomacy_moves") or []:
            if isinstance(move, dict) and move.get("intent") == "declare_war":
                fk = move.get("target_faction_key")
                if isinstance(fk, str) and fk.strip():
                    targets.add(fk.strip())
        for directive in sp.get("army_directives") or []:
            if isinstance(directive, dict) and directive.get("role") in ("attack", "siege", "raid"):
                rk = directive.get("target_region_key")
                owner = region_owner.get(rk) if isinstance(rk, str) else None
                if owner:
                    targets.add(owner)

    for order in memory.get("last_orders") or []:
        if not isinstance(order, dict):
            continue
        otype = order.get("type")
        if otype == "declare_war" and isinstance(order.get("target_faction_key"), str):
            targets.add(order["target_faction_key"])
        elif otype in ("attack_settlement", "stage_near_settlement"):
            rk = order.get("target_region_key")
            owner = region_owner.get(rk) if isinstance(rk, str) else None
            if owner:
                targets.add(owner)
    return targets


def evaluate_diplomacy_policy(
    policy: dict[str, Any] | None,
    offer: dict[str, Any],
    *,
    player_faction_key: str | None = None,
    own_war_with: set[str] | list[str] | tuple[str, ...] | None = None,
    planned_war_targets: set[str] | list[str] | tuple[str, ...] | None = None,
    proposer_attitude: int | float | None = None,
) -> tuple[bool, str] | None:
    """Fast deterministic decision for routine non-human offers pre-authorized by this turn's LLM."""
    if not isinstance(policy, dict) or not isinstance(offer, dict):
        return None
    proposer = str(offer.get("proposer") or "").strip()
    if not proposer:
        return None
    if player_faction_key and proposer == player_faction_key:
        return None
    if int(offer.get("demand_gold") or 0) > 0:
        return None
    if own_war_with and proposer in own_war_with:
        return None

    actions = [a.strip() for a in str(offer.get("actions") or "").split(",") if a.strip()]
    if not actions or not all(a in ROUTINE_DIPLOMACY_ACTIONS for a in actions):
        return None

    is_planned_target = bool(planned_war_targets and proposer in planned_war_targets)
    factions_map = policy.get("factions")
    if isinstance(factions_map, dict) and proposer in factions_map:
        verdict = str(factions_map[proposer] or "").strip().lower()
        if verdict in ("accept", "allow", "true") and not is_planned_target:
            return True, f"Pre-authorized policy accepted {offer.get('actions')} from {proposer}."
        if verdict in ("reject", "decline", "deny", "false"):
            return False, f"Pre-authorized policy declined {offer.get('actions')} from {proposer}."

    auto_accept = {str(a).strip() for a in (policy.get("auto_accept") or []) if str(a).strip()}
    auto_reject = {str(a).strip() for a in (policy.get("auto_reject") or []) if str(a).strip()}
    want_accept = all(a in auto_accept for a in actions) and not any(a in auto_reject for a in actions)
    want_reject = any(a in auto_reject for a in actions) and not all(a in auto_accept for a in actions)
    if want_accept:
        if is_planned_target:
            return None
        if any(a in ("non_aggression_pact", "military_access") for a in actions):
            if proposer_attitude is not None and proposer_attitude < 0:
                return None
        return True, f"Pre-authorized policy accepted {offer.get('actions')} from {proposer}."
    if want_reject:
        return False, f"Pre-authorized policy declined {offer.get('actions')} from {proposer}."
    return None


class _DipRpcPipeServer:
    """Win32 Named Pipe server for sub-millisecond in-memory diplomacy RPC with Attila."""

    def __init__(
        self,
        handler: Callable[[dict[str, Any]], dict[str, Any] | None],
        *,
        after_reply: Callable[[dict[str, Any], dict[str, Any]], None] | None = None,
        pipe_name: str = DIP_RPC_PIPE_NAME,
    ) -> None:
        self._handler = handler
        self._after_reply = after_reply
        self._pipe_name = pipe_name.encode("ascii")
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._k32 = ctypes.WinDLL("kernel32", use_last_error=True) if os.name == "nt" else None
        if self._k32 is not None:
            k32 = self._k32
            k32.CreateNamedPipeA.argtypes = [
                wintypes.LPCSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
            ]
            k32.CreateNamedPipeA.restype = wintypes.HANDLE
            k32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
            k32.ConnectNamedPipe.restype = wintypes.BOOL
            k32.ReadFile.argtypes = [
                wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
            ]
            k32.ReadFile.restype = wintypes.BOOL
            k32.WriteFile.argtypes = [
                wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
            ]
            k32.WriteFile.restype = wintypes.BOOL
            k32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
            k32.FlushFileBuffers.restype = wintypes.BOOL
            k32.DisconnectNamedPipe.argtypes = [wintypes.HANDLE]
            k32.DisconnectNamedPipe.restype = wintypes.BOOL
            k32.CreateFileA.argtypes = [
                wintypes.LPCSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
            ]
            k32.CreateFileA.restype = wintypes.HANDLE
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            k32.CloseHandle.restype = wintypes.BOOL

    def start(self) -> bool:
        if os.name != "nt" or self._k32 is None:
            return False
        self._thread = threading.Thread(target=self._serve, name="watch_turns_dip_pipe", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._k32 is not None and self._thread is not None and self._thread.is_alive():
            invalid = ctypes.c_void_p(-1).value
            try:
                h = self._k32.CreateFileA(self._pipe_name, 0xC0000000, 0, None, 3, 0, None)
                if h and h != invalid:
                    self._k32.CloseHandle(h)
            except OSError:
                pass
            self._thread.join(timeout=2.0)

    def _serve(self) -> None:
        k32 = self._k32
        assert k32 is not None
        invalid = ctypes.c_void_p(-1).value
        while not self._stop.is_set():
            h_pipe = k32.CreateNamedPipeA(
                self._pipe_name,
                0x00000003,  # PIPE_ACCESS_DUPLEX
                0x00000000,  # PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT
                16,
                4096,
                4096,
                0,
                None,
            )
            if not h_pipe or h_pipe == invalid:
                if self._stop.wait(0.2):
                    break
                continue
            try:
                ok_conn = bool(k32.ConnectNamedPipe(h_pipe, None)) or (ctypes.get_last_error() == 535)
                if self._stop.is_set():
                    break
                if not ok_conn:
                    continue
                buf = ctypes.create_string_buffer(4096)
                rd = wintypes.DWORD()
                if not k32.ReadFile(h_pipe, buf, 4096, ctypes.byref(rd), None) or rd.value == 0:
                    continue
                raw = buf.raw[: rd.value].decode("utf-8", errors="ignore").strip()
                if not raw:
                    continue
                offer = json.loads(raw)
                resp = self._handler(offer)
                if isinstance(resp, dict):
                    wire = (json.dumps({
                        "request_id": resp["request_id"],
                        "accept": bool(resp["accept"]),
                        "reason": str(resp.get("reason") or ""),
                    }) + "\n").encode("utf-8")
                    wr = wintypes.DWORD()
                    k32.WriteFile(h_pipe, wire, len(wire), ctypes.byref(wr), None)
                    k32.FlushFileBuffers(h_pipe)
                    k32.DisconnectNamedPipe(h_pipe)
                    if self._after_reply is not None:
                        self._after_reply(offer, resp)
                    continue
            except Exception as exc:  # noqa: BLE001
                _log(f"WARNING: diplomacy pipe RPC handler error: {exc}")
            finally:
                try:
                    k32.DisconnectNamedPipe(h_pipe)
                except Exception:  # noqa: BLE001
                    pass
                k32.CloseHandle(h_pipe)


def _log(msg: str) -> None:
    print(f"[watch_turns] {msg}", file=sys.stderr, flush=True)


class _WatchInterrupted(InterruptedError):
    """A launcher pause or stop requested at a cooperative boundary."""


def _release_confirmed(result: dict[str, Any]) -> bool:
    return result.get("status") == "executed" and all(
        action.get("ok") is not False for action in result.get("actions") or []
    )


def build_hold_command(
    faction_key: str,
    *,
    min_turn: int | None = None,
    command_id: str | None = None,
    lite_snap: bool = False,
    skip_before: bool = False,
    prepare_briefing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the FactionTurnStart command that freezes CAI movement and holds End Turn.

    `prepare_briefing`: also describe the campaign at that moment (config.EARLY_ARMY_CHECK).
    """
    return sw_write.build_command(
        [
            {"type": "disable_movement_for_faction", "faction_key": faction_key},
            {"type": "disable_end_turn", "disable": True},
        ],
        command_id=command_id or sw_write.make_command_id("watch_hold"),
        turn_phase="FactionTurnStart",
        faction_key=faction_key,
        min_turn=min_turn,
        lite_snap=lite_snap,
        skip_before=skip_before,
        **({"prepare_briefing": prepare_briefing} if prepare_briefing is not None else {}),
    )


def lock_faction_diplomacy(
    faction_key: str,
    *,
    can_accept: bool = True,
    enable_hook: bool = True,
    hook_faction_key: str | None = None,
    bidirectional: bool = True,
    hook_wait_ms: int = 45000,
    command_path: Path = sw_write.DEFAULT_COMMAND_PATH,
    result_path: Path = sw_write.DEFAULT_RESULT_PATH,
    timeout_s: float = 15.0,
) -> dict[str, Any]:
    """Suppress native CAI outgoing diplomacy and enable the native CAI interception hook."""
    actions: list[dict[str, Any]] = [
        {
            "type": "force_diplomacy",
            "faction_key": faction_key,
            "target_faction_key": "all",
            "diplomacy": "all",
            "can_offer": False,
            "can_accept": bool(can_accept),
            "bidirectional": bidirectional,
            "reverse_can_offer": True,
            "reverse_can_accept": bool(can_accept),
        }
    ]
    if enable_hook:
        hook_spec = hook_faction_key or faction_key
        hook_keys = [k.strip() for k in hook_spec.split(",") if k.strip()]
        hook_action: dict[str, Any] = {
            "type": "enable_diplomacy_hook",
            "rpc_dir": str(command_path.parent),
            "wait_ms": int(hook_wait_ms),
        }
        if len(hook_keys) > 1:
            hook_action["faction_keys"] = hook_keys
        else:
            hook_action["faction_key"] = hook_keys[0] if hook_keys else faction_key
        actions.append(hook_action)
    cmd = sw_write.build_command(
        actions,
        command_id=sw_write.make_command_id("watch_lock_dip"),
        turn_phase="immediate",
        faction_key=faction_key,
    )
    sw_write.write_command(cmd, command_path)
    res = sw_write.wait_for_result(cmd["command_id"], result_path, timeout_s=timeout_s)
    if res.get("status") != "executed":
        raise RuntimeError(f"Failed to lock native diplomacy / hook for {faction_key}: {res}")
    return res


def disable_diplomacy_hook(
    faction_key: str,
    *,
    command_path: Path = sw_write.DEFAULT_COMMAND_PATH,
    result_path: Path = sw_write.DEFAULT_RESULT_PATH,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    """Disable the native CAI diplomacy hook cleanly."""
    cmd = sw_write.build_command(
        [{"type": "disable_diplomacy_hook"}],
        command_id=sw_write.make_command_id("watch_unhook_dip"),
        turn_phase="immediate",
        faction_key=faction_key,
    )
    sw_write.write_command(cmd, command_path)
    return sw_write.wait_for_result(cmd["command_id"], result_path, timeout_s=timeout_s)


def restore_native_diplomacy(
    faction_keys: list[str], *, command_path: Path, result_path: Path,
) -> dict[str, Any]:
    actions = [{"type": "disable_diplomacy_hook"}]
    actions.extend({
        "type": "force_diplomacy",
        "faction_key": key,
        "target_faction_key": "all",
        "diplomacy": "all",
        "can_offer": True,
        "can_accept": True,
        "bidirectional": True,
        "reverse_can_offer": True,
        "reverse_can_accept": True,
    } for key in faction_keys)
    cmd = sw_write.build_command(actions, turn_phase="immediate", faction_key=faction_keys[0])
    sw_write.write_command(cmd, command_path)
    return sw_write.wait_for_result(cmd["command_id"], result_path, timeout_s=10.0)


def pop_incoming_offers(
    faction_key: str,
    *,
    command_path: Path = sw_write.DEFAULT_COMMAND_PATH,
    result_path: Path = sw_write.DEFAULT_RESULT_PATH,
    timeout_s: float = 10.0,
) -> list[dict[str, Any]]:
    """Drain any AI-to-watched-faction diplomacy proposals captured since last turn."""
    cmd = sw_write.build_command(
        [{"type": "pop_incoming_offers"}],
        command_id=sw_write.make_command_id("watch_pop_offers"),
        turn_phase="immediate",
        faction_key=faction_key,
    )
    sw_write.write_command(cmd, command_path)
    res = sw_write.wait_for_result(cmd["command_id"], result_path, timeout_s=timeout_s)
    if res.get("status") != "executed":
        return []
    act_res = (res.get("actions") or [{}])[0]
    rv = act_res.get("return_value")
    if isinstance(rv, list):
        return [item for item in rv if isinstance(item, dict)]
    return []


def handle_pending_diplomacy_request(
    *,
    agent: str,
    faction_key: str,
    player_faction_key: str | None,
    prompt_file: Path,
    memory_file: Path,
    state_file: Path,
    rpc_dir: Path,
    chat_dir: Path | None = None,
    session: TurnSession | None = None,
    model: str | None = None,
    thinking: str | None = None,
    timeout: float = 35.0,
    respond_fn: Callable[..., dict[str, Any]] = plan_diplomacy_response,
    offer: dict[str, Any] | None = None,
    diplomacy_policy: dict[str, Any] | None = None,
    write_response_file: bool = True,
    defer_memory_write: bool = False,
    cached_state: dict[str, Any] | None = None,
    include_faction_lore: bool = config.INCLUDE_FACTION_LORE,
    game_root: Path | None = None,
) -> dict[str, Any] | None:
    """Resolve an incoming CAI/player diplomacy RPC offer (disk file or pipe dict)."""
    if offer is None:
        req_path = rpc_dir / "diplomacy_request.json"
        if not req_path.is_file():
            return None
        try:
            offer = json.loads(req_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
    if not isinstance(offer, dict) or not offer.get("request_id"):
        return None
    if offer.get("recipient") and offer["recipient"] != faction_key:
        return None

    memory = load_memory(memory_file, faction_key)
    proposer = str(offer.get("proposer") or player_faction_key or "")
    own_war_with: list[str] | None = None
    proposer_att: int | float | None = None
    state_obj = cached_state
    if state_obj is None and state_file.is_file():
        try:
            state_obj = json.loads(state_file.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            state_obj = None
    # Offers arrive between turns, often on the same turn number this faction just played. Only an
    # earlier turn means a reloaded save; rolling back on an equal turn erased the turn's own memory.
    state_turn = state_obj.get("turn") if isinstance(state_obj, dict) else None
    if isinstance(state_turn, int) and 0 < state_turn < int(memory.get("last_turn") or 0):
        sync_memory_for_turn(memory, state_turn)
    if isinstance(state_obj, dict) and isinstance(state_obj.get("factions"), list):
        own_fac = next((f for f in state_obj["factions"] if f.get("key") == faction_key), None)
        if own_fac:
            own_war_with = list(own_fac.get("at_war_with") or [])
            att_raw = (own_fac.get("attitudes") or {}).get(proposer)
            if isinstance(att_raw, (int, float)) and not isinstance(att_raw, bool):
                proposer_att = att_raw
    elif isinstance(memory.get("_prev_snapshot"), dict):
        own_war_with = list(memory["_prev_snapshot"].get("at_war_with") or [])

    # Never let a routine auto-accept policy rubber-stamp offers from hostile/hated or planned war-target factions.
    policy_hit: tuple[bool, str] | None = None
    if bool(getattr(config, "FAST_POLICY_DIPLOMACY_ENABLED", True)):
        effective_policy = diplomacy_policy
        if proposer_att is not None and proposer_att <= -25:
            effective_policy = None
        planned_war_targets = _extract_planned_war_targets(memory, state_obj, effective_policy)
        policy_hit = evaluate_diplomacy_policy(
            effective_policy,
            offer,
            player_faction_key=player_faction_key,
            own_war_with=own_war_with,
            planned_war_targets=planned_war_targets,
            proposer_attitude=proposer_att,
        )
    # Native UI offers identify the payment action even when the bridge has
    # no amount or direction. In that case the zero fields are placeholders.
    actions = {part.strip() for part in str(offer.get("actions") or "").split(",")}
    gold_fields = (offer.get("offer_gold"), offer.get("demand_gold"))
    unknown_payment = (
        player_faction_key and proposer == player_faction_key and "payments" in actions
        and not any(type(amount) is int and amount > 0 for amount in gold_fields)
    )
    if unknown_payment:
        policy_hit = (False, "Attila's diplomacy bridge could not verify the payment amount or who pays.")
    if policy_hit is not None:
        p_accept, p_reason = policy_hit
        decision: dict[str, Any] = {
            "accept": p_accept,
            "reason": p_reason,
            "memory_note": p_reason,
        }
        briefing: dict[str, Any] = {
            "turn": int(memory.get("last_turn") or 0) or None,
            "our_faction": {"key": faction_key},
            "notable_factions": [],
        }
    elif offer.get("policy_only"):
        return None
    else:
        personality = prompt_file.read_text(encoding="utf-8") if prompt_file.is_file() else f"You control {faction_key}."
        if include_faction_lore:
            try:
                lore_kw: dict[str, Any] = {"campaign_folder": str((state_obj or {}).get("campaign_name") or "main_attila")}
                if game_root is not None:
                    lore_kw["game_root"] = game_root
                personality = inject_faction_lore(personality, get_faction_description(faction_key, **lore_kw))
            except Exception:  # noqa: BLE001
                pass
        briefing = {
            "turn": None,
            "our_faction": {"key": faction_key},
            "notable_factions": [],
        }
        if isinstance(state_obj, dict):
            try:
                briefing = build_briefing(
                    state_obj,
                    faction_key,
                    player_faction_key=player_faction_key,
                    locked_slots=memory.get("locked_slots"),
                    include_leader_profile=include_faction_lore,
                )
            except Exception:  # noqa: BLE001
                pass

        offer_for_model = dict(offer)
        standing = proposer_diplomatic_standing(state_obj, faction_key, proposer)
        if standing:
            offer_for_model["proposer_standing"] = standing

        conversation: list[dict[str, Any]] | None = None
        if chat_dir is not None and proposer:
            turn_num = int(briefing.get("turn") or 0)
            since_turn = max(1, turn_num - max(0, config.CHAT_HISTORY_TURNS - 1)) if turn_num > 0 else None
            conversation = diplomatic_chat.thread(
                chat_dir, faction_key, proposer, since_turn=since_turn, include_unread=True,
            ) or None

        respond_kw: dict[str, Any] = {
            "agent": agent,
            "personality_prompt": personality,
            "memory": memory,
            "briefing": briefing,
            "offer": offer_for_model,
            "model": model,
            "thinking": thinking,
            "timeout": timeout,
        }
        if respond_fn is plan_diplomacy_response:
            if conversation:
                respond_kw["conversation"] = conversation
            if session is not None:
                respond_kw["session"] = session
        decision = respond_fn(**respond_kw)

    payload: dict[str, Any] = {
        "request_id": offer["request_id"],
        "accept": bool(decision["accept"]),
        "reason": str(decision.get("reason") or ""),
    }
    if write_response_file:
        resp_tmp = rpc_dir / f"diplomacy_response.{os.getpid()}.{threading.get_ident()}.tmp"
        resp_dst = rpc_dir / "diplomacy_response.json"
        resp_text = json.dumps(payload)
        resp_tmp.write_text(resp_text, encoding="utf-8")
        for attempt in range(6):
            try:
                resp_tmp.replace(resp_dst)
                break
            except PermissionError:
                if attempt == 5:
                    try:
                        resp_tmp.unlink(missing_ok=True)
                    except OSError:
                        pass
                    resp_dst.write_text(resp_text, encoding="utf-8")
                else:
                    time.sleep(0.015 * (attempt + 1))

    note = "" if unknown_payment else str(decision.get("memory_note") or decision.get("reason") or "").strip()

    def _commit_memory() -> None:
        if not note and not payload["accept"]:
            return
        turn_num = int(state_turn or briefing.get("turn") or 0)
        latest_memory = load_memory(memory_file, faction_key)
        if 0 < turn_num < int(latest_memory.get("last_turn") or 0):
            sync_memory_for_turn(latest_memory, turn_num)
        if payload["accept"]:
            # An acceptance only becomes a fact once the game confirms the treaty on this faction's next
            # turn: a same-turn save reload would otherwise leave "peace accepted" in memory while the
            # game is still at war.
            acts = [a.strip() for a in str(offer.get("actions") or "").split(",") if a.strip()]
            save_memory(memory_file, note_accepted_offer(
                latest_memory, turn=turn_num, proposer=proposer,
                actions=acts, note=note,
            ))
            return
        updated = apply_memory_update(
            latest_memory,
            {"turn_note": f"Diplomatic deal ({offer.get('actions')}) from {offer.get('proposer')}: REJECTED — {note}"},
            turn=turn_num,
            save_checkpoint=False,
        )
        save_memory(memory_file, updated)

    if defer_memory_write:
        payload["_commit_memory"] = _commit_memory
    else:
        _commit_memory()

    via = " [payment unverified]" if unknown_payment else (" [policy]" if policy_hit is not None else "")
    _log(
        f"Responded to diplomacy offer{via} ({offer.get('proposer')} -> {offer.get('recipient')}: "
        f"{offer.get('actions')}): accept={payload['accept']} ({payload['reason']})"
    )
    return payload


def handle_pending_player_chat(
    *,
    agent: str,
    faction_key: str,
    player_faction_key: str,
    prompt_file: Path,
    memory_file: Path,
    state_file: Path,
    chat_dir: Path,
    model: str | None = None,
    thinking: str | None = None,
    timeout: float = 45.0,
    session_timeout_s: float = 1800.0,
    active_sessions: dict[str, TurnSession] | None = None,
    turn_contexts: dict[str, dict[str, Any]] | None = None,
    refresh_state_fn: Callable[[], None] = refresh_live_state,
    reply_fn: Callable[..., dict[str, Any]] = plan_player_chat_reply,
    commit_lock: Any = None,
    check_cancel: Callable[[], None] | None = None,
    include_faction_lore: bool = config.INCLUDE_FACTION_LORE,
    game_root: Path | None = None,
) -> list[dict[str, Any]]:
    """Reply live to any unread player messages addressed to `faction_key`, refreshing state first."""
    pending = [
        item for item in diplomatic_chat.messages(chat_dir, faction_key)
        if item[1].get("sender") == player_faction_key
    ]
    if not pending:
        return []

    try:
        refresh_state_fn()
    except Exception as exc:  # noqa: BLE001
        _log(f"WARNING: chat state refresh failed for {faction_key}; using latest saved snapshot: {exc}")

    personality = prompt_file.read_text(encoding="utf-8") if prompt_file.is_file() else f"You control {faction_key}."
    memory = load_memory(memory_file, faction_key)
    prev_ctx = (turn_contexts or {}).get(faction_key) or {}
    prev_state: dict[str, Any] = prev_ctx.get("state") or {}
    state: dict[str, Any] = prev_state
    if include_faction_lore:
        try:
            lore_kw_chat: dict[str, Any] = {"campaign_folder": str(state.get("campaign_name") or "main_attila")}
            if game_root is not None:
                lore_kw_chat["game_root"] = game_root
            personality = inject_faction_lore(personality, get_faction_description(faction_key, **lore_kw_chat))
        except Exception:  # noqa: BLE001
            pass
    briefing: dict[str, Any] = {
        "turn": prev_ctx.get("turn"),
        "our_faction": {"key": faction_key},
        "notable_factions": [],
    }
    if state_file.is_file():
        try:
            state = json.loads(state_file.read_text(encoding="utf-8"))
            state_turn = int(state.get("turn") or 0)
            if 0 < state_turn < int(memory.get("last_turn") or 0):  # strictly earlier = reloaded save
                sync_memory_for_turn(memory, state_turn)
            # Preserve query_treaty / world_vassals fields from cached turn state when raw state_reader dump lacks them.
            if prev_state and isinstance(prev_state.get("factions"), list) and isinstance(state.get("factions"), list):
                prev_fac_map = {pf.get("key"): pf for pf in prev_state["factions"] if isinstance(pf, dict) and pf.get("key")}
                for sf in state["factions"]:
                    if not isinstance(sf, dict) or not sf.get("key"):
                        continue
                    pf = prev_fac_map.get(sf["key"])
                    if not pf:
                        continue
                    cur_wars = set(sf.get("at_war_with") or [])
                    for tfld in (
                        "non_aggression_pacts_with",
                        "defensive_allies_with",
                        "military_allies_with",
                        "military_access_with",
                        "vassals",
                        "vassal_of",
                    ):
                        if not sf.get(tfld) and isinstance(pf.get(tfld), list):
                            carried = [x for x in pf[tfld] if x not in cur_wars]
                            if carried:
                                sf[tfld] = carried
            briefing = build_briefing(
                state,
                faction_key,
                player_faction_key=player_faction_key,
                locked_slots=memory.get("locked_slots"),
                include_leader_profile=include_faction_lore,
            )
        except Exception as exc:  # noqa: BLE001
            _log(f"WARNING: could not build chat briefing for {faction_key}: {exc}")

    turn_num = int(briefing.get("turn") or 0)
    since_turn = max(1, turn_num - max(0, config.CHAT_HISTORY_TURNS - 1)) if turn_num > 0 else None
    conversation = diplomatic_chat.thread(
        chat_dir, faction_key, player_faction_key, since_turn=since_turn, include_unread=True,
    )
    new_messages = [
        {**msg, "turn": msg.get("turn") if msg.get("turn") is not None else (turn_num or None)}
        for _, msg in pending
    ]

    prev_briefing = (turn_contexts or {}).get(faction_key, {}).get("briefing")
    state_delta = build_chat_state_delta(prev_briefing, briefing)

    session = active_sessions.get(faction_key) if active_sessions is not None else None
    if session is not None and not session.is_alive:
        session.close()
        active_sessions.pop(faction_key, None)
        session = None
    if session is None and active_sessions is not None and reply_fn is plan_player_chat_reply:
        session = TurnSession(
            agent=agent,
            model=model,
            thinking=thinking,
            timeout=timeout,
            session_timeout_s=session_timeout_s,
            reuse_context=True,
        )
        active_sessions[faction_key] = session

    if check_cancel is not None:
        check_cancel()
    try:
        result = reply_fn(
            agent=agent,
            personality_prompt=personality,
            memory=memory,
            briefing=briefing,
            counterpart=player_faction_key,
            conversation=conversation,
            new_messages=new_messages,
            state_delta=state_delta,
            session=session,
            model=model,
            thinking=thinking,
            timeout=timeout,
        )
    except Exception as exc:  # noqa: BLE001
        if check_cancel is not None:
            check_cancel()
        _log(f"WARNING: live chat reply failed for {faction_key}: {exc}")
        posted = diplomatic_chat.send(
            chat_dir,
            faction_key,
            player_faction_key,
            f"(Envoy could not reach the court: {exc})",
            turn=turn_num or None,
        )
        diplomatic_chat.mark_read(chat_dir, pending, turn=turn_num or None)
        return [posted]

    if check_cancel is not None:
        check_cancel()
    reply_text = str(result.get("reply") or "").strip() or "(The court offers no further reply.)"
    posted = diplomatic_chat.send(
        chat_dir, faction_key, player_faction_key, reply_text, turn=turn_num or None,
    )
    diplomatic_chat.mark_read(chat_dir, pending, turn=turn_num or None)
    memory_note = str(result.get("memory_note") or "").strip()
    with (commit_lock if commit_lock is not None else nullcontext()):
        if memory_note:
            latest_memory = load_memory(memory_file, faction_key)
            if turn_num < int(latest_memory.get("last_turn") or 0):
                sync_memory_for_turn(latest_memory, turn_num)
            updated = apply_memory_update(
                latest_memory,
                {"diplomatic_note": memory_note, "diplomatic_counterpart": player_faction_key},
                turn=turn_num,
                save_checkpoint=False,
            )
            save_memory(memory_file, updated)
        if turn_contexts is not None:
            existing_ctx = turn_contexts.get(faction_key) or {}
            turn_contexts[faction_key] = {**existing_ctx, "turn": turn_num, "briefing": briefing, "state": state}
    _log(f"Live chat reply ({faction_key} -> {player_faction_key}, T{turn_num or '?'}): {reply_text}")
    return [posted]


def arm_faction_hold(
    faction_key: str,
    *,
    min_turn: int | None = None,
    command_path: Path = sw_write.DEFAULT_COMMAND_PATH,
    result_path: Path = sw_write.DEFAULT_RESULT_PATH,
    timeout_s: float = 120.0,
    lite_snap: bool = False,
    skip_before: bool = False,
    prepare_briefing: dict[str, Any] | None = None,
    before_write: Callable[[str, str | None], None] | None = None,
    start_briefing: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Queue the FactionTurnStart hold command (and optional FactionAboutToEndTurn prep) in state_writer."""
    hold_cmd = build_hold_command(
        faction_key,
        min_turn=min_turn,
        lite_snap=lite_snap,
        skip_before=skip_before,
        prepare_briefing=start_briefing,
    )
    if prepare_briefing is not None:
        prep_cmd = sw_write.build_command(
            [{"type": "version"}],
            command_id=sw_write.make_command_id("watch_prep"),
            turn_phase="FactionAboutToEndTurn",
            faction_key=faction_key,
            min_turn=min_turn,
            lite_snap=True,
            skip_before=True,
            prepare_briefing=prepare_briefing,
        )
        bundle = sw_write.build_command_bundle([hold_cmd, prep_cmd], lite_snap=True)
        if before_write is None:
            sw_write.write_command(bundle, command_path)
        else:
            sw_write.write_command(
                bundle, command_path, before_publish=lambda: before_write(hold_cmd["command_id"], prep_cmd["command_id"]),
            )
        ack = sw_write.wait_for_result(bundle["command_id"], result_path, timeout_s=timeout_s)
        if ack.get("status") != "executed":
            raise RuntimeError(f"Failed to arm bundled hold ({bundle['command_id']}): {ack}")
        hold_cmd = {**hold_cmd, "_prep_command_id": prep_cmd["command_id"]}
        return hold_cmd, ack

    if before_write is None:
        sw_write.write_command(hold_cmd, command_path)
    else:
        sw_write.write_command(hold_cmd, command_path, before_publish=lambda: before_write(hold_cmd["command_id"], None))
    ack = sw_write.wait_for_result(
        hold_cmd["command_id"],
        result_path,
        timeout_s=timeout_s,
        accept_queued=True,
    )
    if ack.get("status") not in ("queued", "executed"):
        raise RuntimeError(f"Failed to arm FactionTurnStart hold ({hold_cmd['command_id']}): {ack}")
    return hold_cmd, ack


def read_command_result(
    command_id: str,
    result_path: Path = sw_write.DEFAULT_RESULT_PATH,
) -> dict[str, Any] | None:
    """Return completed result dict for `command_id` if present on disk, else None."""
    per_cmd_path = result_path.parent / "results" / f"{sw_write._sanitize_id_filename(command_id)}.json"
    for cand in (per_cmd_path, result_path):
        try:
            res = json.loads(cand.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            continue
        if res.get("command_id") == command_id and res.get("status") != "queued":
            return res
    return None


def detect_blocking_popup(snap: dict[str, Any] | None) -> str | None:
    """Return blocker description if a battle or blocking UI popup is active."""
    if not isinstance(snap, dict):
        return None
    pb = snap.get("pending_battle") or {}
    if isinstance(pb, dict) and pb.get("is_active") is True:
        return "pending_battle_active"
    blocking = snap.get("blocking_ui") or []
    if blocking:
        ids = ",".join(str(b.get("id", "unknown")) for b in blocking)
        return f"blocking_popup_visible:{ids}"
    return None


def wait_for_hold_trigger(
    hold_cmd_id: str,
    *,
    poll_interval_s: float = 0.03,
    max_wait_s: float | None = None,
    check_running: bool = True,
    is_running_fn: Callable[[], bool] = lc_mod.is_attila_running,
    result_path: Path = sw_write.DEFAULT_RESULT_PATH,
    sleep_fn: Callable[[float], None] = time.sleep,
    tick_fn: Callable[[], Any] | None = None,
    pending: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Wait until `hold_cmd_id` executes on FactionTurnStart or Attila exits."""
    deadline = (time.monotonic() + max_wait_s) if max_wait_s is not None else None
    while True:
        if check_running and not is_running_fn():
            return {"status": "game_exited", "reason": "Attila.exe is no longer running"}

        for faction, command_id in (pending or {"": hold_cmd_id}).items():
            res = read_command_result(command_id, result_path)
            if res is None:
                continue
            identity = {"faction_key": faction} if faction else {}
            if res.get("status") == "executed":
                return {"status": "held", "hold_result": res, **identity}
            return {
                "status": "hold_error",
                "reason": f"Hold command {command_id} finished with status={res.get('status')}",
                "hold_result": res,
                **identity,
            }

        if tick_fn is not None:
            try:
                tick_fn()
            except (KeyboardInterrupt, InterruptedError, sw_write.NativeBridgeError):
                raise
            except Exception as exc:  # noqa: BLE001
                _log(f"WARNING: hold poll handler failed: {exc}")

        if deadline is not None and time.monotonic() >= deadline:
            waiting_for = ", ".join(pending) if pending else hold_cmd_id
            return {"status": "timeout", "reason": f"Timed out waiting for {waiting_for}"}

        sleep_fn(poll_interval_s)


def wait_for_any_hold_trigger(
    pending: dict[str, str],
    **kwargs: Any,
) -> dict[str, Any]:
    """Wait until the engine executes any armed faction hold."""
    return wait_for_hold_trigger("", pending=pending, **kwargs)


_HUMAN_PRE_BATTLE_BUTTON_IDS = frozenset({
    "button_attack",
    "button_autoresolve",
    "button_retreat",
    "button_withdraw",
    "button_continue_siege",
    "button_maintain_siege",
    "button_set_siege",
    "button_break_siege",
    "button_balanced",
    "button_aggressive",
    "button_protective",
    "button_ok",
    "button_dismiss",
    "button_release",
    "button_kill",
    "button_enslave",
    "button_fight",
    "button_sally",
    "button_encircle",
    "button_battle",
    "button_accept",
    "button_decline",
    "button_cancel",
})


def _is_non_interactive_ai_siege_popup(snap: dict[str, Any], faction_key: str) -> bool:
    """Detect Attila's AI-turn siege encirclement panel (`popup_pre_battle`) with zero clickable human buttons."""
    if not isinstance(snap, dict) or snap.get("is_player_turn") is not False:
        return False
    active_fac = snap.get("active_faction")
    if active_fac and faction_key and active_fac != faction_key:
        return False
    blocking = snap.get("blocking_ui") or []
    ids = {p.get("id") for p in blocking if isinstance(p, dict)}
    if "popup_pre_battle" not in ids:
        return False
    if "popup_battle_results" in ids or "autoresolve_panel" in ids:
        return False
    pre_panel = next((p for p in blocking if isinstance(p, dict) and p.get("id") == "popup_pre_battle"), None)
    if not pre_panel or not pre_panel.get("children"):
        return False

    def _has_human_action_btn(node: dict[str, Any]) -> bool:
        nid = str(node.get("id") or "")
        if node.get("visible") and node.get("interactive") and nid in _HUMAN_PRE_BATTLE_BUTTON_IDS:
            return True
        return any(
            _has_human_action_btn(ch)
            for ch in (node.get("children") or [])
            if isinstance(ch, dict)
        )

    return not _has_human_action_btn(pre_panel)


def _wait_for_interactive_popup_clear(
    snap: dict[str, Any],
    *,
    faction_key: str,
    probe_fn: Callable[[float], tuple[dict[str, Any], dict[str, Any]]] | None,
    command_path: Path,
    result_path: Path,
    poll_interval_s: float,
    check_running: bool,
    is_running_fn: Callable[[], bool],
    sleep_fn: Callable[[float], None],
    tick_fn: Callable[[], Any] | None = None,
    check_cancel: Callable[[], None] | None = None,
    on_popup: Callable[[str], None] | None = None,
) -> tuple[bool, dict[str, Any] | None, str | None]:
    """Pause cleanly while a human player resolves an active battle/diplomacy popup (#22)."""
    cur_snap = snap
    blocker = detect_blocking_popup(cur_snap)
    if not blocker:
        return True, cur_snap, None
    _log(f"Interactive mode: waiting on popup ({blocker}) for human player to resolve...")
    if on_popup is not None:
        on_popup(blocker)
    wait_step = min(max(float(poll_interval_s or 0.5), 0.1), 1.5)
    stuck_ai_siege_polls = 1 if _is_non_interactive_ai_siege_popup(cur_snap, faction_key) else 0
    ai_siege_clears = 0
    panel_less_polls = 0
    panel_less_limit = max(1, int(round(PANEL_LESS_BATTLE_INTERACTIVE_WAIT_S / wait_step)))
    while blocker:
        if check_cancel is not None:
            check_cancel()
        if check_running and not is_running_fn():
            return False, cur_snap, "game_exited"
        if stuck_ai_siege_polls >= 2 and ai_siege_clears < 3:
            stuck_ai_siege_polls = 0
            ai_siege_clears += 1
            _log(
                f"Interactive mode: detected non-interactive AI siege panel for {faction_key}; "
                "dispatching build_siege_equipment + maintain_siege to clear deadlock..."
            )
            try:
                siege_cmd = sw_write.build_command(
                    [
                        {
                            "type": "build_siege_equipment",
                            "faction_key": faction_key,
                            "item_key": "auto",
                            "only_if_besieging": True,
                        },
                        {
                            "type": "maintain_siege",
                            "faction_key": faction_key,
                            "only_if_besieging": True,
                        },
                    ],
                    command_id=sw_write.make_command_id("ai_siege_clear"),
                    turn_phase="immediate",
                    faction_key=faction_key,
                    lite_snap=True,
                    skip_before=True,
                )
                sw_write.write_command(siege_cmd, command_path)
                sw_write.wait_for_result(siege_cmd["command_id"], result_path, timeout_s=10.0)
            except Exception as exc:  # noqa: BLE001
                _log(f"WARNING: AI siege deadlock clear attempt failed: {exc}")
        if tick_fn is not None:
            try:
                tick_fn()
            except (KeyboardInterrupt, InterruptedError):
                raise
            except Exception as exc:  # noqa: BLE001
                _log(f"WARNING: interactive RPC poll handler failed: {exc}")
        sleep_fn(wait_step)
        try:
            cur_snap, _ = _probe(probe_fn, command_path, result_path, timeout_s=10.0)
        except TimeoutError:
            continue
        blocker = detect_blocking_popup(cur_snap)
        if blocker and _is_non_interactive_ai_siege_popup(cur_snap, faction_key):
            stuck_ai_siege_polls += 1
        else:
            stuck_ai_siege_polls = 0
        # A pending AI-versus-AI battle never shows a panel for the human to answer; do not wait on it forever.
        panel_less_polls = panel_less_polls + 1 if _is_panel_less_pending_battle(cur_snap) else 0
        if panel_less_polls >= panel_less_limit:
            _log(f"Interactive mode: pending battle for {faction_key} has no battle panel; continuing.")
            break
    _log(f"Interactive mode: popup cleared; resuming {faction_key} turn.")
    return True, cur_snap, None


PREP_RESULT_GRACE_S = 2.0
# How long Attila keeps a faction when its AI app failed twice, or is out of usage without saying until when.
AI_FAILURE_PAUSE = timedelta(minutes=5)
AI_UNKNOWN_LIMIT_PAUSE = timedelta(minutes=30)


def wait_for_faction_about_to_end_turn(
    faction_key: str,
    *,
    timeout_s: float = 45.0,
    poll_interval_s: float = 0.25,
    probe_fn: Callable[[float], tuple[dict[str, Any], dict[str, Any]]] | None = None,
    check_running: bool = True,
    is_running_fn: Callable[[], bool] = lc_mod.is_attila_running,
    command_path: Path = sw_write.DEFAULT_COMMAND_PATH,
    result_path: Path = sw_write.DEFAULT_RESULT_PATH,
    sleep_fn: Callable[[float], None] = time.sleep,
    interactive: bool = False,
    tick_fn: Callable[[], Any] | None = None,
    prep_command_id: str | None = None,
    check_cancel: Callable[[], None] | None = None,
    on_popup: Callable[[str], None] | None = None,
    expected_lua_session_id: str | None = None,
) -> dict[str, Any]:
    """Wait until FactionBeginTurnPhaseNormal finishes and Attila rests at FactionAboutToEndTurn."""
    deadline = time.monotonic() + timeout_s
    last_snap: dict[str, Any] | None = None
    last_probe_ts = (time.monotonic() + 2.15) if (prep_command_id and probe_fn is None) else float("-inf")
    probe_step_s = max(0.35, float(poll_interval_s or 0.25))

    def _probe_local(rem: float) -> tuple[dict[str, Any], dict[str, Any]]:
        if probe_fn is not None:
            return probe_fn(rem)
        return et_mod.probe_live_snapshot(
            command_path=command_path,
            result_path=result_path,
            timeout_s=min(10.0, max(2.0, rem)),
        )

    while time.monotonic() <= deadline:
        if check_cancel is not None:
            check_cancel()
        if check_running and not is_running_fn():
            return {"status": "game_exited", "reason": "Attila.exe is no longer running", "snapshot": last_snap}

        if prep_command_id:
            prep_res = read_command_result(prep_command_id, result_path)
            if prep_res is not None and prep_res.get("status") == "executed":
                snap = prep_res.get("after") or {}
                if (
                    expected_lua_session_id
                    and isinstance(snap.get("lua_session_id"), str)
                    and snap["lua_session_id"]
                    and snap["lua_session_id"] != expected_lua_session_id
                ):
                    return {
                        "status": "vm_reset",
                        "reason": "Campaign Lua VM restarted during battle or reload",
                        "snapshot": snap,
                    }
                blocker = detect_blocking_popup(snap)
                if not blocker:
                    out_ready: dict[str, Any] = {"status": "ready", "snapshot": snap}
                    if isinstance(prep_res.get("prepared"), dict):
                        out_ready["prepared"] = prep_res["prepared"]
                    return out_ready
            now = time.monotonic()
            if now - last_probe_ts < probe_step_s:
                sleep_fn(min(0.04, max(0.01, deadline - now)))
                continue
            last_probe_ts = now

        rem = max(1.0, deadline - time.monotonic())
        try:
            snap, _ = _probe_local(rem)
        except TimeoutError:
            sleep_fn(min(poll_interval_s, max(0.05, deadline - time.monotonic())))
            continue

        last_snap = snap
        blocker = detect_blocking_popup(snap)
        if blocker:
            if not interactive:
                return {"status": "interrupted_popup", "reason": blocker, "snapshot": snap}
            cleared, cur_snap, err_status = _wait_for_interactive_popup_clear(
                snap,
                faction_key=faction_key,
                probe_fn=probe_fn,
                command_path=command_path,
                result_path=result_path,
                poll_interval_s=poll_interval_s,
                check_running=check_running,
                is_running_fn=is_running_fn,
                sleep_fn=sleep_fn,
                tick_fn=tick_fn,
                check_cancel=check_cancel,
                on_popup=on_popup,
            )
            last_snap = cur_snap
            if not cleared:
                return {
                    "status": err_status or "game_exited",
                    "reason": "Attila.exe exited while waiting for interactive popup",
                    "snapshot": cur_snap,
                }
            # Reset deadline after human battle/popup wait so AI phase still gets full timeout.
            deadline = time.monotonic() + timeout_s
            snap = cur_snap or snap

        if (
            expected_lua_session_id
            and isinstance(snap.get("lua_session_id"), str)
            and snap["lua_session_id"]
            and snap["lua_session_id"] != expected_lua_session_id
        ):
            return {
                "status": "vm_reset",
                "reason": "Campaign Lua VM restarted during battle or reload",
                "snapshot": snap,
            }

        if (
            snap.get("is_player_turn") is False
            and snap.get("active_faction") == faction_key
            and snap.get("active_phase") == "FactionAboutToEndTurn"
        ):
            out_ready = {"status": "ready", "snapshot": snap}
            if prep_command_id:
                # Attila answers this probe before it runs the prep command of the same turn event, so the
                # prep result (exact build options, busy slots, incoming offers) can be a moment behind.
                prep_res = read_command_result(prep_command_id, result_path)
                for _ in range(round(PREP_RESULT_GRACE_S / 0.04)):
                    if prep_res is not None:
                        break
                    if check_cancel is not None:
                        check_cancel()
                    sleep_fn(0.04)
                    prep_res = read_command_result(prep_command_id, result_path)
                if prep_res is not None and isinstance(prep_res.get("prepared"), dict):
                    out_ready["prepared"] = prep_res["prepared"]
                else:
                    _log(f"WARNING: no turn preparation from Attila for {faction_key}; build options are estimated.")
            return out_ready

        if snap.get("is_player_turn") is True:
            return {"status": "missed_turn", "reason": "Turn already returned to player", "snapshot": snap}

        sleep_fn(min(poll_interval_s, max(0.05, deadline - time.monotonic())))

    return {
        "status": "timeout",
        "reason": f"Timed out waiting for {faction_key} at FactionAboutToEndTurn",
        "snapshot": last_snap,
    }


def release_faction_turn(
    faction_key: str,
    *,
    clear_command_id: str | None = None,
    unlock_faction: bool = True,
    unpause_end_turn: bool = True,
    force_end_turn: bool = False,
    command_path: Path = sw_write.DEFAULT_COMMAND_PATH,
    result_path: Path = sw_write.DEFAULT_RESULT_PATH,
    check_running: bool = True,
    is_running_fn: Callable[[], bool] = lc_mod.is_attila_running,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    """Fail-safe cleanup/release: cancel pending holds, unlock movement, and unpause End Turn."""
    if check_running and not is_running_fn():
        return {"status": "game_exited", "reason": "Attila.exe is no longer running"}

    actions: list[dict[str, Any]] = []
    if clear_command_id:
        actions.append({"type": "clear_pending", "target_command_id": clear_command_id})
    if unlock_faction:
        actions.append({"type": "enable_movement_for_faction", "faction_key": faction_key})
    if unpause_end_turn:
        actions.append({"type": "disable_end_turn", "disable": False})
    if force_end_turn:
        actions.append({"type": "force_end_turn", "force": True})

    if not actions:
        return {"status": "noop"}

    cmd = sw_write.build_command(
        actions,
        command_id=sw_write.make_command_id("watch_release"),
        turn_phase="immediate",
        faction_key=faction_key,
    )
    try:
        sw_write.write_command(cmd, command_path)
        res = sw_write.wait_for_result(cmd["command_id"], result_path, timeout_s=timeout_s)
        return res
    except Exception as exc:  # noqa: BLE001
        _log(f"WARNING: release/recovery command failed: {exc}")
        return {"status": "release_error", "error": str(exc), "command_id": cmd["command_id"]}


def recover_faction_turns(
    hold_commands: dict[str, str],
    pending_commands: list[str],
    *,
    held_faction: str | None = None,
    held_turn: int | None = None,
    advance_held_turn: bool = True,
    command_path: Path = sw_write.DEFAULT_COMMAND_PATH,
    result_path: Path = sw_write.DEFAULT_RESULT_PATH,
    is_running_fn: Callable[[], bool] = lc_mod.is_attila_running,
) -> dict[str, Any]:
    """Clear queued commands, then release the verified hold in one game command."""
    if not is_running_fn():
        return {"status": "game_exited"}
    ids = list(dict.fromkeys([*hold_commands, *pending_commands]))
    factions = list(dict.fromkeys([*hold_commands.values(), *([held_faction] if held_faction else [])]))
    if not ids and not factions:
        return {"status": "noop"}
    if ids:
        clear = sw_write.build_command(
            [{"type": "clear_pending", "target_command_id": cmd_id} for cmd_id in ids],
            turn_phase="immediate",
        )
        sw_write.write_command(clear, command_path)
        result = sw_write.wait_for_result(clear["command_id"], result_path, timeout_s=10.0)
    elif advance_held_turn:
        snapshot, _ = _probe(None, command_path, result_path, timeout_s=5.0)
        result = {"status": "executed", "after": snapshot}
    else:
        result = {"status": "executed"}
    if not factions:
        return result

    actions = [{"type": "enable_movement_for_faction", "faction_key": key} for key in factions]
    actions.append({"type": "disable_end_turn", "disable": False})
    after = result.get("after") or {}
    active = after.get("active_faction")
    active_turn = after.get("turn_number")
    blocking_popup = detect_blocking_popup(after)
    already_held = (
        held_faction is not None
        and held_turn is not None
        and active_turn == held_turn
        and (active == held_faction or active is None)
    )
    fired_during_stop = isinstance(active_turn, int) and bool(active) and any(
        (done := read_command_result(cmd_id, result_path)) is not None
        and done.get("status") == "executed"
        and (done.get("after") or {}).get("turn_number") == active_turn
        for cmd_id, key in hold_commands.items() if key == active
    )
    needs_advance = (
        advance_held_turn
        and _release_confirmed(result)
        and after.get("is_player_turn") is False
        and (already_held or fired_during_stop)
    )
    if needs_advance and not blocking_popup:
        actions.append({"type": "force_end_turn", "force": True})
    if not is_running_fn():
        return {"status": "game_exited"}
    cmd = sw_write.build_command(actions, turn_phase="immediate", faction_key=active)
    sw_write.write_command(cmd, command_path)
    released = sw_write.wait_for_result(cmd["command_id"], result_path, timeout_s=10.0)
    if needs_advance and blocking_popup and _release_confirmed(released):
        return {**released, "status": "blocked_by_popup", "popup": blocking_popup}
    return released if _release_confirmed(result) else result


def _probe(
    probe_fn: Callable[[float], tuple[dict[str, Any], dict[str, Any]]] | None,
    command_path: Path,
    result_path: Path,
    timeout_s: float = 10.0,
    *,
    skip_before: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if probe_fn is not None:
        return probe_fn(timeout_s)
    return et_mod.probe_live_snapshot(
        command_path=command_path,
        result_path=result_path,
        timeout_s=timeout_s,
        skip_before=skip_before,
    )


PANEL_LESS_BATTLE_INTERACTIVE_WAIT_S = 9.0


def _is_panel_less_pending_battle(snap: dict[str, Any] | None) -> bool:
    """True when Attila reports a pending battle but shows no UI for it.

    That happens when an LLM faction attacks a force of another AI faction: no human takes part, so no
    pre-battle panel opens and the engine resolves the fight itself once the turn continues.
    """
    if not isinstance(snap, dict):
        return False
    pb = snap.get("pending_battle") or {}
    return bool(isinstance(pb, dict) and pb.get("is_active") is True and not (snap.get("blocking_ui") or []))


def _clear_configured_popups(
    snap: dict[str, Any],
    *,
    auto_diplomacy: str | None,
    auto_battle: str | None,
    probe_fn: Callable[[float], tuple[dict[str, Any], dict[str, Any]]] | None,
    respond_diplomacy_fn: Callable[..., dict[str, Any]],
    command_path: Path,
    result_path: Path,
    poll_interval_s: float,
    sleep_fn: Callable[[float], None],
    check_cancel: Callable[[], None] | None = None,
) -> tuple[dict[str, Any], str | None]:
    """Dismiss configured diplomacy/battle popups using the provided snapshot."""
    if auto_diplomacy and et_mod._is_only_diplomacy_popup(snap):
        if check_cancel is not None:
            check_cancel()
        respond_diplomacy_fn(choice=auto_diplomacy, command_path=command_path, result_path=result_path)
        sleep_fn(poll_interval_s)
        snap, _ = _probe(probe_fn, command_path, result_path, timeout_s=10.0)
    popup = detect_blocking_popup(snap)
    if auto_battle and popup:
        for attempt_idx in range(1, 10):
            # AI-versus-AI battles also set pending_battle and can resolve
            # before a player-facing panel ever appears.
            if not any(panel.get("id") in BATTLE_POPUP_IDS for panel in snap.get("blocking_ui") or []):
                if _is_panel_less_pending_battle(snap):
                    popup = None  # AI-vs-AI battle: nothing to answer and no reason to stop the watcher
                break
            if check_cancel is not None:
                check_cancel()
            et_mod.respond_battle_popup(
                choice=auto_battle,
                attempt=attempt_idx,
                command_path=command_path,
                result_path=result_path,
            )
            sleep_fn(max(poll_interval_s, 1.5))
            snap, _ = _probe(probe_fn, command_path, result_path, timeout_s=10.0)
            popup = detect_blocking_popup(snap)
            if not popup:
                break
    return snap, popup


def watch_turns(
    *,
    agent: str = config.AGENT,
    faction_key: str = config.FACTION_KEY,
    player_faction_key: str | None = config.PLAYER_FACTION_KEY,
    model: str | None = config.MODEL,
    thinking: str | None = config.THINKING,
    timeout: float = config.TIMEOUT_S,
    state_file: Path = DEFAULT_STATE_FILE,
    prompt_file: Path = DEFAULT_PROMPT_FILE,
    memory_file: Path | None = None,
    additional_factions: dict[str, tuple[Path, Path]] | None = None,
    chat_dir: Path | None = None,
    chat_console: bool = False,
    max_turns: int | None = None,
    max_steps: int = config.MAX_TURN_STEPS,
    once: bool = False,
    dry_run: bool = False,
    poll_interval_s: float = 0.25,
    post_execute_wait_s: float = 2.0,
    continue_on_error: bool = False,
    native_ai_fallback: bool = False,
    lock_native_diplomacy: bool = True,
    auto_diplomacy: str | None = None,
    auto_battle: str | None = None,
    interactive: bool = False,
    debug_reasons: bool | None = None,
    imperial_mode: str | None = None,
    parallel_fanout: bool = True,
    turn_planning: str = "current",
    directed_movement: bool = False,
    native_construction: bool = False,
    check_running: bool = True,
    command_path: Path = sw_write.DEFAULT_COMMAND_PATH,
    result_path: Path = sw_write.DEFAULT_RESULT_PATH,
    is_running_fn: Callable[[], bool] = lc_mod.is_attila_running,
    probe_fn: Callable[[float], tuple[dict[str, Any], dict[str, Any]]] | None = None,
    lock_diplomacy_fn: Callable[..., dict[str, Any]] = lock_faction_diplomacy,
    arm_fn: Callable[..., tuple[dict[str, Any], dict[str, Any]]] = arm_faction_hold,
    wait_hold_fn: Callable[..., dict[str, Any]] = wait_for_hold_trigger,
    wait_any_hold_fn: Callable[..., dict[str, Any]] = wait_for_any_hold_trigger,
    wait_phase_fn: Callable[..., dict[str, Any]] = wait_for_faction_about_to_end_turn,
    run_turn_fn: Callable[..., dict[str, Any]] = run_faction_turn,
    release_fn: Callable[..., dict[str, Any]] = release_faction_turn,
    respond_diplomacy_fn: Callable[..., dict[str, Any]] = et_mod.respond_diplomacy_popup,
    pop_offers_fn: Callable[..., list[dict[str, Any]]] | None = None,
    respond_offer_fn: Callable[..., dict[str, Any]] = plan_diplomacy_response,
    refresh_state_fn: Callable[[], None] = refresh_live_state,
    reply_chat_fn: Callable[..., dict[str, Any]] = plan_player_chat_reply,
    on_turn_fn: Callable[[dict[str, Any]], None] | None = None,
    on_event_fn: Callable[[dict[str, Any]], None] | None = None,
    on_audit_fn: Callable[[dict[str, Any]], None] | None = None,
    on_player_turn_fn: Callable[[int], bool] | None = None,
    verification_telemetry: bool = False,
    stop_event: threading.Event | None = None,
    pause_event: threading.Event | None = None,
    ai_settings_by_faction: dict[str, config.AISettings] | None = None,
    emperor_ai_override: config.AISettings | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    include_faction_lore: bool = config.INCLUDE_FACTION_LORE,
    game_root: Path | None = None,
    plan_ahead: str | None = None,
) -> dict[str, Any]:
    """Intercept and play AI turns. A custom hold waiter may compose the supplied tick_fn.

    `native_ai_fallback`: when an AI app is unavailable, leave its factions to Attila's own AI (no hold, so
    their armies move) until it works again, instead of stopping or freezing them every turn.
    `on_player_turn_fn`: called with the turn number while the player is in control. Returning True releases
    everything and ends the watch with status "roster_changed", so the caller can start it with other factions.
    """
    if turn_planning not in config.TURN_PLANNING_MODES:
        raise ValueError(f"Unknown turn planning mode: {turn_planning!r}")
    plan_ahead = config.PLAN_AHEAD if plan_ahead is None else plan_ahead
    if plan_ahead not in config.PLAN_AHEAD_MODES:
        raise ValueError(f"Unknown plan-ahead mode: {plan_ahead!r}")
    def emit(event: str, **fields: Any) -> None:
        if on_event_fn is not None:
            try:
                on_event_fn({"event": event, **fields})
            except Exception as exc:  # noqa: BLE001
                _log(f"WARNING: event callback failed: {exc}")

    audit_lock = threading.Lock()

    def emit_audit(event: str, **fields: Any) -> None:
        if on_audit_fn is not None:
            try:
                with audit_lock:
                    on_audit_fn({"event": event, **fields})
            except Exception as exc:  # noqa: BLE001
                _log(f"WARNING: turn audit callback failed: {exc}")

    controlled = stop_event is not None or pause_event is not None

    def check_cancel() -> None:
        if stop_event is not None and stop_event.is_set():
            raise _WatchInterrupted("stopped")
        if pause_event is not None and pause_event.is_set():
            raise _WatchInterrupted("paused")
        if controlled and check_running and not is_running_fn():
            raise _WatchInterrupted("game_exited")

    primary_faction = faction_key
    additional_factions = additional_factions or {}
    if primary_faction in additional_factions:
        raise ValueError(f"Faction is configured twice: {primary_faction}")
    primary_memory = memory_file or default_memory_path(primary_faction)
    profiles = {primary_faction: (prompt_file, primary_memory), **additional_factions}
    config.LLM_CONTROLLED_FACTIONS = set(profiles)  # read by the neutral-army warning in briefing.py
    if player_faction_key in profiles:
        raise ValueError("The player faction cannot also be controlled by the watcher")
    if len({path.resolve() for _, path in profiles.values()}) != len(profiles):
        raise ValueError("Each controlled faction needs a separate memory file")
    for path, _ in profiles.values():
        if not path.is_file():
            raise FileNotFoundError(f"Personality prompt file not found: {path}")
    multi = len(profiles) > 1
    defaults = config.AISettings(agent, model, thinking)
    ai_settings = {
        key: (
            ai_settings_by_faction.get(key, defaults)
            if ai_settings_by_faction is not None
            else config.ai_for_faction(key, defaults)
        )
        for key in profiles
    }
    primary_ai = ai_settings[primary_faction]

    target_turns = 1 if once else max_turns
    if max_steps < 1:
        raise ValueError("max_steps must be >= 1")
    if target_turns is not None and target_turns < 1:
        raise ValueError("max_turns must be >= 1")

    mem_path = primary_memory

    if dry_run:
        sample_hold = build_hold_command(faction_key, min_turn=1)
        return {
            "status": "dry_run",
            **asdict(primary_ai),
            "faction_key": faction_key,
            "player_faction_key": player_faction_key,
            "prompt_file": str(prompt_file),
            "memory_file": str(mem_path),
            "state_file": str(state_file),
            "max_turns": target_turns,
            "max_steps": max_steps,
            "lock_native_diplomacy": lock_native_diplomacy,
            "construction": "native" if native_construction else "llm",
            "auto_diplomacy": auto_diplomacy,
            "auto_battle": auto_battle,
            "interactive": interactive,
            "attila_running": is_running_fn() if check_running else None,
            "planned_hold_command": sample_hold,
            **({"factions": {
                key: {"prompt_file": str(prompt), "memory_file": str(memory), **asdict(ai_settings[key])}
                for key, (prompt, memory) in profiles.items()
            }} if multi else {}),
        }

    if check_running and not is_running_fn():
        return {"status": "not_running", "reason": "Attila.exe is not running", "turns_handled": 0, "turns": []}

    # Stop before issuing even the first probe when the UI cancelled at startup.
    try:
        check_cancel()
        snap_init, _ = _probe(probe_fn, command_path, result_path, timeout_s=15.0)
    except _WatchInterrupted as exc:
        status = str(exc)
        release_status = "game_exited" if status == "game_exited" else "not_needed"
        emit("stopped", status=status, release_status=release_status)
        return {"status": status, "release_status": release_status, "turns_handled": 0, "turns": []}
    next_min_turn: int | None = snap_init.get("turn_number") if isinstance(snap_init.get("turn_number"), int) else None
    min_turns = dict.fromkeys(profiles, next_min_turn)
    pending: dict[str, str] = {}
    ai_paused: dict[str, datetime] = {}  # factions Attila plays until this local time
    ai_resume = False
    roster = ", ".join(f"{key}={ai.agent}/{ai.model or 'default'}" for key, ai in ai_settings.items())
    _log(
        f"Connected to Attila (turn={next_min_turn}, is_player_turn={snap_init.get('is_player_turn')}, "
        f"factions={roster}, "
        f"lock_native_diplomacy={lock_native_diplomacy}, "
        f"construction={'native' if native_construction else 'llm'})."
    )

    hook_active = False
    active_sessions: dict[str, TurnSession] = {}
    court_sessions: dict[str, TurnSession] = {}
    court_sessions_turn: int | None = None
    court_locks: dict[str, threading.Lock] = {}
    turn_contexts: dict[str, dict[str, Any]] = {}
    session_timeout_s = max(timeout * max_steps, 1800.0)
    prewarm_pool = _SessionPrewarmPool(max_workers=2)
    distinct_ollama_models = {ai.model for ai in ai_settings.values() if ai.agent == "ollama"}
    if config.WAR_MODEL and any(ai.agent == "ollama" and fk not in config.FACTION_AI for fk, ai in ai_settings.items()):
        distinct_ollama_models.add(config.WAR_MODEL)

    def _faction_known_at_war(fkey: str) -> bool:
        ctx = turn_contexts.get(fkey)
        if isinstance(ctx, dict):
            return bool(((ctx.get("briefing") or {}).get("our_faction") or {}).get("at_war_with"))
        if state_file.is_file():
            try:
                raw_st = json.loads(state_file.read_text(encoding="utf-8"))
                for fac in raw_st.get("factions") or []:
                    if isinstance(fac, dict) and fac.get("key") == fkey:
                        return bool(fac.get("at_war_with"))
            except (OSError, ValueError):
                pass
        return False

    def _effective_prewarm_ai(fkey: str) -> config.AISettings:
        fai = ai_settings[fkey]
        if (
            fkey not in config.FACTION_AI
            and (config.WAR_MODEL is not None or config.WAR_THINKING is not None)
            and _faction_known_at_war(fkey)
        ):
            return _resolve_ai_override(
                fai,
                model_override=config.WAR_MODEL,
                thinking_override=config.WAR_THINKING,
                only_when_matching=defaults,
            )
        return fai

    def _detect_campaign_folder(fkey: str) -> str:
        ctx = turn_contexts.get(fkey)
        if isinstance(ctx, dict):
            cname = (ctx.get("briefing") or {}).get("campaign_name")
            if isinstance(cname, str) and cname.strip():
                return cname.strip()
        if state_file.is_file():
            try:
                raw_st = json.loads(state_file.read_text(encoding="utf-8"))
                cname = raw_st.get("campaign_name")
                if isinstance(cname, str) and cname.strip():
                    return cname.strip()
            except (OSError, ValueError):
                pass
        return "main_attila"

    def _can_prewarm_faction(fkey: str, *, early: bool = False) -> bool:
        if run_turn_fn is not run_faction_turn or fkey in ai_paused:
            return False
        fai = ai_settings.get(fkey)
        if fai is None or fai.agent not in config.AGENTS:
            return False
        if early and fai.agent == "ollama" and len(distinct_ollama_models) > 1:
            return False  # Never thrash GPU VRAM by loading multiple distinct local models ahead of time.
        eff_mode = imperial_mode or config.IMPERIAL_MODE_BY_FACTION.get(fkey, config.IMPERIAL_MODE)
        if config.IMPERIAL_SCALING_ENABLED and eff_mode == "council":
            return False
        if turn_planning != "split_turn" and fkey in spec_futures:
            return False
        return callable(getattr(_rt_mod.TurnSession, "prestart", None))

    def _schedule_prewarm(fkey: str, *, early: bool = False) -> None:
        if not _can_prewarm_faction(fkey, early=early):
            return
        fai = _effective_prewarm_ai(fkey)
        pfile, _mpath = profiles[fkey]
        split_tactical = turn_planning == "split_turn" and fkey in spec_futures
        sys_prompt: str | None = None
        try:
            pers_text = _rt_mod._load_personality_text(
                pfile,
                fkey,
                include_faction_lore=include_faction_lore,
                game_root=game_root,
                campaign_folder=_detect_campaign_folder(fkey),
            )
            sys_prompt = _rt_mod.build_turn_system_prompt(
                pers_text,
                debug_reasons=debug_reasons,
                directed_movement=directed_movement,
                split_tactical=split_tactical,
                native_construction=native_construction,
            )
        except Exception:  # noqa: BLE001
            sys_prompt = None

        key = (fai.agent, fai.model, fai.thinking, sys_prompt, fkey)

        def _make_session() -> Any:
            kwargs: dict[str, Any] = {
                **asdict(fai),
                "timeout": timeout,
                "steps_budget": max_steps,
                "session_timeout_s": session_timeout_s,
                "reuse_context": True,
            }
            if sys_prompt is not None:
                kwargs["system_prompt"] = sys_prompt
                kwargs["workdir_key"] = fkey
            return _rt_mod.TurnSession(**kwargs)

        prewarm_pool.schedule(fkey, key=key, factory=_make_session)

    def _prewarm_eligible_factions() -> None:
        if run_turn_fn is not run_faction_turn:
            return
        # When peer fan-out (`spec_pool`) is active, avoid pre-booting peers that speculative Step 1
        # will replace or that split_turn will re-key once peer preparation launches.
        if drafting:
            # Drafts bring their own session: warm up the faction that starts the round (any of them in round one).
            targets = [] if plan_ahead in ("click", "economy") or (plan_ahead == "early" and hold_order) else hold_order[:1] or list(profiles)[:MAX_EARLY_PREWARM_FACTIONS]
        elif spec_pool is not None:
            targets = list(profiles)[:1]
        else:
            targets = list(profiles)[:MAX_EARLY_PREWARM_FACTIONS]
        for fk in targets:
            _schedule_prewarm(fk, early=True)
    chat_proc: subprocess.Popen[str] | None = None
    rpc_lock = threading.Lock()
    strat_lock = threading.Lock()
    ready_strategic: dict[str, tuple[int, str, dict[str, Any]]] = {}
    inflight_strategic: dict[str, threading.Thread] = {}
    reload_epoch = {"val": 0}
    handled_rpc_ids: set[str] = set()

    def _take_ready_strategic(fkey: str, turn: int | None) -> tuple[int, str, dict[str, Any]] | None:
        with strat_lock:
            ready = ready_strategic.get(fkey)
            if ready is None or not isinstance(turn, int) or turn < ready[0]:
                return None
            return ready_strategic.pop(fkey)
    current_turn_faction: str | None = None
    current_chat_faction: str | None = None
    buffered_offers: dict[str, list[dict[str, Any]]] = {k: [] for k in profiles}
    diplomacy_policies: dict[str, dict[str, Any]] = {}

    def _resolve_offer_obj(
        req_obj: dict[str, Any] | None,
        *,
        write_response_file: bool,
        defer_memory_write: bool = False,
    ) -> dict[str, Any] | None:
        with rpc_lock:
            if rpc_stop.is_set():
                return None
            target_faction = primary_faction
            req_id: str | None = None
            request = req_obj
            if req_obj is not None:
                if not isinstance(req_obj, dict) or not req_obj.get("request_id"):
                    return None
                req_id = str(req_obj["request_id"])
                if req_id in handled_rpc_ids:
                    return None
                recip = req_obj.get("recipient")
                if isinstance(recip, str) and recip in profiles:
                    target_faction = recip
                policy = diplomacy_policies.get(target_faction)
                rpc_ctx = turn_contexts.get(target_faction)
                cached_state = rpc_ctx.get("state") if isinstance(rpc_ctx, dict) else None
            else:
                req_path = command_path.parent / "diplomacy_request.json"
                if req_path.is_file():
                    try:
                        disk_obj = json.loads(req_path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        return None
                    if not isinstance(disk_obj, dict) or not disk_obj.get("request_id"):
                        return None
                    request = disk_obj
                    req_id = str(disk_obj["request_id"])
                    if req_id in handled_rpc_ids:
                        return None
                    recip = disk_obj.get("recipient")
                    if isinstance(recip, str) and recip in profiles:
                        target_faction = recip
                policy = diplomacy_policies.get(target_faction)
                rpc_ctx = turn_contexts.get(target_faction)
                cached_state = rpc_ctx.get("state") if isinstance(rpc_ctx, dict) else None

            rpc_prompt, rpc_memory = profiles[target_faction]
            rpc_ai = ai_settings[target_faction]
            rpc_session = (
                None if target_faction in (current_turn_faction, current_chat_faction)
                else active_sessions.get(target_faction)
            )
            resp = handle_pending_diplomacy_request(
                **asdict(rpc_ai),
                faction_key=target_faction,
                player_faction_key=player_faction_key,
                prompt_file=rpc_prompt,
                memory_file=rpc_memory,
                state_file=state_file,
                rpc_dir=command_path.parent,
                chat_dir=chat_dir,
                session=rpc_session,
                timeout=min(timeout, 35.0),
                respond_fn=respond_offer_fn,
                offer=request,
                diplomacy_policy=policy,
                write_response_file=write_response_file,
                defer_memory_write=defer_memory_write,
                cached_state=cached_state,
                include_faction_lore=include_faction_lore,
                game_root=game_root,
            )
            if req_id and resp is not None:
                handled_rpc_ids.add(req_id)
            if resp is not None:
                emit(
                    "diplomacy_decision", faction_key=target_faction,
                    accepted=resp["accept"], reason=resp["reason"],
                    offer_gold=(request or {}).get("offer_gold"),
                    demand_gold=(request or {}).get("demand_gold"),
                )
            return resp

    def _poll_rpc_only() -> None:
        _resolve_offer_obj(None, write_response_file=True, defer_memory_write=False)

    rpc_stop = threading.Event()
    rpc_thread: threading.Thread | None = None
    rpc_pipe_server: _DipRpcPipeServer | None = None
    def _poll_rpc_offer() -> None:
        nonlocal current_chat_faction
        check_cancel()
        if not hook_active:
            _poll_rpc_only()
        if chat_dir is None or not player_faction_key:
            return
        for key, (c_prompt, c_memory) in profiles.items():
            check_cancel()
            with rpc_lock:
                if key == current_turn_faction:
                    continue
                current_chat_faction = key
            try:
                handle_pending_player_chat(
                    **asdict(ai_settings[key]),
                    faction_key=key,
                    player_faction_key=player_faction_key,
                    prompt_file=c_prompt,
                    memory_file=c_memory,
                    state_file=state_file,
                    chat_dir=chat_dir,
                    timeout=timeout,
                    session_timeout_s=session_timeout_s,
                    active_sessions=active_sessions,
                    turn_contexts=turn_contexts,
                    refresh_state_fn=refresh_state_fn,
                    reply_fn=reply_chat_fn,
                    commit_lock=rpc_lock,
                    check_cancel=check_cancel,
                    include_faction_lore=include_faction_lore,
                    game_root=game_root,
                )
            finally:
                with rpc_lock:
                    current_chat_faction = None
    last_popup_poll = (
        time.monotonic()
        if (probe_fn is None or not (auto_diplomacy or auto_battle or interactive))
        else float("-inf")
    )
    hold_popup: str | None = None
    reloaded_turn: int | None = None
    vm_reset_detected = False
    vm_reset_turn: int | None = None
    vm_reset_live_pending: set[str] | None = None
    waiting_hold_ids: set[str] = set()
    session_id_path = command_path.parent / "session_id.txt"

    def _read_lua_session_file() -> str | None:
        if probe_fn is not None:
            return None
        try:
            text = session_id_path.read_text(encoding="utf-8").strip()
            return text or None
        except OSError:
            return None

    known_lua_session_id: str | None = (
        snap_init.get("lua_session_id")
        if isinstance(snap_init.get("lua_session_id"), str) and snap_init.get("lua_session_id")
        else _read_lua_session_file()
    )

    def _invalidate_campaign_caches() -> None:
        with rpc_lock:
            for sess in active_sessions.values():
                try:
                    sess.close()
                except Exception:  # noqa: BLE001
                    pass
            active_sessions.clear()
            for cs in court_sessions.values():
                try:
                    cs.close()
                except Exception:  # noqa: BLE001
                    pass
            court_sessions.clear()
            turn_contexts.clear()
            diplomacy_policies.clear()
        with strat_lock:
            reload_epoch["val"] += 1
            ready_strategic.clear()
        for bk in list(buffered_offers):
            buffered_offers[bk] = []
        _cancel_speculative()
        click_prep.clear()
        draft_timing.reset_round()
        late_offers.clear()
        native_spend.clear()
        prewarm_pool.close_all()

    def _clear_live_pending_in_lua(live_ids: set[str] | None = None) -> None:
        stale_ids = list(pending.values()) + list(prep_pending.values())
        stale_ids.extend(click_prep.values())
        if live_ids is not None:
            stale_ids = [cid for cid in stale_ids if cid in live_ids]
        if not stale_ids:
            return
        try:
            clr = sw_write.build_command(
                [{"type": "clear_pending", "target_command_id": cid} for cid in stale_ids],
                turn_phase="immediate",
            )
            sw_write.write_command(clr, command_path)
            sw_write.wait_for_result(clr["command_id"], result_path, timeout_s=10.0)
        except Exception:  # noqa: BLE001
            pass

    def _recover_mid_turn_vm_reset(
        snap: dict[str, Any] | None,
        *,
        current_faction: str | None = None,
        rearm_peers: bool = True,
    ) -> bool:
        nonlocal known_lua_session_id
        snap_sid = snap.get("lua_session_id") if isinstance(snap, dict) else None
        disk_sid = _read_lua_session_file()
        cur_sid = snap_sid if (isinstance(snap_sid, str) and snap_sid) else disk_sid
        if not cur_sid or not known_lua_session_id or cur_sid == known_lua_session_id:
            if cur_sid and not known_lua_session_id:
                known_lua_session_id = cur_sid
            return False
        known_lua_session_id = cur_sid
        _log(
            f"Detected campaign Lua VM reset during turn (e.g. after manual 3D battle); "
            f"re-applying diplomacy locks{' and re-arming peer holds' if rearm_peers else ''}."
        )
        if lock_native_diplomacy:
            for lock_attempt in range(2):
                try:
                    _apply_native_diplomacy_locks()
                    break
                except Exception as lock_exc:  # noqa: BLE001
                    if lock_attempt == 0:
                        sleep_fn(0.3)
                    else:
                        _log(f"WARNING: failed to re-apply native diplomacy locks after mid-turn Lua VM reset: {lock_exc}")
        _cancel_speculative()
        click_prep.clear()
        draft_timing.reset_round()
        peer_keys = [k for k in list(pending) if k != current_faction]
        for pk in peer_keys:
            old_hid = pending.pop(pk, None)
            old_pid = prep_pending.pop(pk, None)
            if old_hid:
                owned_holds.pop(old_hid, None)
                owned_pending.discard(old_hid)
            if old_pid:
                owned_pending.discard(old_pid)
        if rearm_peers and peer_keys:
            for pk in peer_keys:
                try:
                    p_arm_kw: dict[str, Any] = {}
                    if start_briefing is not None:
                        p_arm_kw["start_briefing"] = start_briefing
                    if controlled and arm_fn is arm_faction_hold:
                        p_arm_kw["before_write"] = lambda hold, prep, _pk=pk: register_hold(_pk, hold, prep)
                    if use_bundle_pipeline:
                        p_cmd, _ = arm_fn(
                            pk,
                            min_turn=min_turns[pk],
                            command_path=command_path,
                            result_path=result_path,
                            lite_snap=True,
                            skip_before=True,
                            prepare_briefing={"focus_factions": focus_factions_list},
                            **p_arm_kw,
                        )
                        if isinstance(p_cmd.get("_prep_command_id"), str):
                            prep_pending[pk] = p_cmd["_prep_command_id"]
                    else:
                        p_cmd, _ = arm_fn(
                            pk,
                            min_turn=min_turns[pk],
                            command_path=command_path,
                            result_path=result_path,
                            **p_arm_kw,
                        )
                    pending[pk] = p_cmd["command_id"]
                    if controlled:
                        owned_holds[pending[pk]] = pk
                    emit("hold_armed", faction_key=pk, turn=min_turns[pk], command_id=pending[pk])
                    _log(f"Re-armed peer FactionTurnStart hold for {pk} (min_turn={min_turns[pk]}, id={pending[pk]}).")
                except Exception as peer_exc:  # noqa: BLE001
                    _log(f"WARNING: failed to re-arm peer hold for {pk} after mid-turn Lua VM reset: {peer_exc}")
        return True

    def _pause_ai(failed_faction: str, turn: int | None, error: str) -> None:
        """Leave the factions of an unavailable AI app to Attila. Call while this turn is still held."""
        now, limit = datetime.now(), is_usage_limit(error)
        until = now + AI_FAILURE_PAUSE
        affected = [failed_faction]
        if limit:
            until = max((reset_time(error, now) or now + AI_UNKNOWN_LIMIT_PAUSE) + timedelta(minutes=1), until)
            family, failed_ai = limited_model(error), ai_settings[failed_faction]
            affected = [
                key for key, ai in ai_settings.items()
                if key == failed_faction or (ai.agent == failed_ai.agent and (family is None or family in str(ai.model)))
            ]
        # Peers are already armed for their next turn. Without this their armies would be frozen too.
        armed = {key: [cid for cid in (pending.get(key), prep_pending.get(key)) if cid] for key in affected}
        stale = [cid for ids in armed.values() for cid in ids]
        if stale and getattr(arm_fn, "__wrapped__", arm_fn) is arm_faction_hold:
            try:
                clear = sw_write.build_command(
                    [{"type": "clear_pending", "target_command_id": cid} for cid in stale], turn_phase="immediate",
                )
                sw_write.write_command(clear, command_path)
                cleared = sw_write.wait_for_result(clear["command_id"], result_path, timeout_s=10.0).get("status") == "executed"
            except (OSError, RuntimeError) as exc:
                _log(f"WARNING: could not cancel armed holds of {affected}: {exc}")
                cleared = False
            # A hold that is still armed, or that fired before it was cleared, must stay watched: it stops the game.
            affected = [
                key for key in affected
                if (cleared or not armed[key]) and not (pending.get(key) and read_command_result(pending[key], result_path))
            ]
        for key in affected:
            for ids, owned in ((pending, owned_holds), (prep_pending, None)):
                cid = ids.pop(key, None)
                if cid and owned is not None:
                    owned.pop(cid, None)
                owned_pending.discard(cid)
            ai_paused[key] = until
        if affected:
            _log(f"{ai_settings[failed_faction].agent} is unavailable; Attila plays {affected} until {until:%d %b %H:%M}: {error}")
            emit("ai_unavailable", faction_key=failed_faction, turn=turn, factions=affected, limit=limit,
                 agent=ai_settings[failed_faction].agent, until=until.isoformat(timespec="minutes"), reason=error)

    def _resume_ai() -> bool:
        """Take back factions whose pause is over. False while their time has not come or the game is busy."""
        due = [key for key, until in ai_paused.items() if until <= datetime.now()]
        if not due or (probe_fn is None and sw_write.is_command_pending_on_disk(command_path)):
            return False
        try:
            snap, _ = _probe(probe_fn, command_path, result_path, timeout_s=5.0)
        except TimeoutError:
            return False
        if not isinstance(snap.get("turn_number"), int):
            return False
        for key in due:
            del ai_paused[key]
            # During the AI turns this one may already have moved: start with its next full turn.
            min_turns[key] = snap["turn_number"] + (0 if snap.get("is_player_turn") is True else 1)
        _log(f"Trying the AI again for {due}.")
        emit("ai_available", factions=due, still_paused=list(ai_paused))
        return True

    # Player's turn as last seen by the poll below, and when it was first seen over.
    player_turn: dict[str, Any] = {"turn": None, "last_seen": None, "over_at": None}

    def _note_player_turn_over() -> None:
        if player_turn["last_seen"] is not None and player_turn["over_at"] is None:
            player_turn["over_at"] = time.monotonic()

    def _note_player_turn(turn: Any, poll_step: float) -> None:
        """Log how long the End Turn took once the player is back in control."""
        now = time.monotonic()
        last_seen, over_at = player_turn["last_seen"], player_turn["over_at"]
        if over_at is not None and isinstance(turn, int) and turn == (player_turn["turn"] or 0) + 1:
            # Counted from the last poll that still saw the player's turn, so up to margin_s too long.
            emit_audit("end_turn_finished", turn=player_turn["turn"], seconds=round(now - last_seen, 1),
                       margin_s=round(over_at - last_seen + poll_step, 1))
        player_turn.update(turn=turn, last_seen=now, over_at=None)

    def _poll_until_hold() -> None:
        nonlocal last_popup_poll, hold_popup, reloaded_turn, vm_reset_detected, vm_reset_turn, vm_reset_live_pending, known_lua_session_id
        nonlocal ai_resume
        if ai_paused and _resume_ai():
            ai_resume = True
            raise InterruptedError("ai_available_again")
        _draft_after_click()
        _poll_rpc_offer()
        now = time.monotonic()
        disk_sid = _read_lua_session_file()
        session_file_changed = bool(disk_sid and known_lua_session_id and disk_sid != known_lua_session_id)
        idle_step = (
            max(6.0, poll_interval_s)
            if (probe_fn is None and not interactive)
            else (max(2.5, poll_interval_s) if probe_fn is None else max(1.5, poll_interval_s))
        )
        if not session_file_changed and (now - last_popup_poll < idle_step):
            return
        if probe_fn is None and sw_write.is_command_pending_on_disk(command_path):
            return
        last_popup_poll = now
        try:
            snap_mid, _ = _probe(probe_fn, command_path, result_path, timeout_s=5.0)
        except TimeoutError:
            return
        mid_turn_num = snap_mid.get("turn_number")
        snap_sid = snap_mid.get("lua_session_id")
        session_changed = bool(
            isinstance(snap_sid, str)
            and snap_sid
            and known_lua_session_id
            and snap_sid != known_lua_session_id
        )
        if isinstance(snap_sid, str) and snap_sid:
            known_lua_session_id = snap_sid
        elif disk_sid:
            known_lua_session_id = disk_sid
        active_mins = [t for t in min_turns.values() if isinstance(t, int)]
        max_expected = max(active_mins) if active_mins else None
        if (
            isinstance(mid_turn_num, int)
            and max_expected is not None
            and (
                (snap_mid.get("is_player_turn") is True and mid_turn_num < max_expected)
                or mid_turn_num < max_expected - 1
            )
        ):
            reloaded_turn = mid_turn_num
            raise InterruptedError(f"save_reload_turn_{mid_turn_num}")
        snap_pending = snap_mid.get("pending_command_ids")
        live_pending = set(snap_pending) if isinstance(snap_pending, list) else None
        missing_holds = (
            [
                cid
                for cid in waiting_hold_ids
                if cid not in live_pending and read_command_result(cid, result_path) is None
            ]
            if (
                waiting_hold_ids
                and live_pending is not None
                and not (snap_mid.get("is_player_turn") is False and snap_mid.get("active_faction") in profiles)
            )
            else []
        )
        if session_changed or session_file_changed or missing_holds:
            vm_reset_detected = True
            vm_reset_turn = mid_turn_num if isinstance(mid_turn_num, int) else None
            vm_reset_live_pending = live_pending
            raise InterruptedError(f"lua_vm_reset_turn_{vm_reset_turn}")
        if snap_mid.get("is_player_turn") is True:
            _note_player_turn(mid_turn_num, idle_step)
            if on_player_turn_fn is not None and isinstance(mid_turn_num, int) and on_player_turn_fn(mid_turn_num):
                raise _WatchInterrupted("roster_changed")
        elif snap_mid.get("is_player_turn") is False:
            _note_player_turn_over()
        if not (auto_diplomacy or auto_battle or interactive):
            return
        if snap_mid.get("is_player_turn") is False:
            if auto_diplomacy or auto_battle:
                try:
                    snap_mid, _ = _clear_configured_popups(
                        snap_mid,
                        auto_diplomacy=auto_diplomacy,
                        auto_battle=auto_battle,
                        probe_fn=probe_fn,
                        respond_diplomacy_fn=respond_diplomacy_fn,
                        command_path=command_path,
                        result_path=result_path,
                        poll_interval_s=poll_interval_s,
                        sleep_fn=sleep_fn,
                        check_cancel=check_cancel,
                    )
                except TimeoutError:
                    pass
        blocker = detect_blocking_popup(snap_mid)
        if interactive and blocker and blocker != hold_popup:
            _log(f"Interactive mode: waiting on popup ({blocker}) before a controlled turn.")
            emit("popup_wait", popup=blocker, turn=mid_turn_num, faction_key=snap_mid.get("active_faction"))
        elif interactive and hold_popup and not blocker:
            _log("Interactive mode: popup cleared; resuming wait for a controlled turn.")
        hold_popup = blocker

    handled_turns: list[dict[str, Any]] = []
    final_status = "completed"
    final_reason: str | None = None
    prep_pending: dict[str, str] = {}
    use_bundle_pipeline = (
        getattr(arm_fn, "__wrapped__", arm_fn) is arm_faction_hold
        and wait_phase_fn is wait_for_faction_about_to_end_turn
        and release_fn is release_faction_turn
        and probe_fn is None
    )
    prev_serial_writes = sw_write.serialized_writes_config()
    focus_factions_list = list(profiles)
    drafting = plan_ahead != "off" and use_bundle_pipeline and run_turn_fn is run_faction_turn and turn_planning == "current"
    drafting = drafting and not (plan_ahead == "economy" and native_construction)  # nothing to build early
    all_ollama = bool(profiles) and all(ai_settings[k].agent == "ollama" for k in profiles)
    spec_pool: ThreadPoolExecutor | None = (
        ThreadPoolExecutor(
            max_workers=1 if all_ollama else (len(profiles) if drafting else min(3, max(1, len(profiles) - 1))),
            thread_name_prefix="watch_spec",
        )
        if drafting or (parallel_fanout and multi and run_turn_fn is run_faction_turn)
        else None
    )
    draft_prep_config = {  # describes every LLM faction, reads only
        "focus_factions": list(profiles), "peer_factions": list(profiles),
        "pop_incoming_offers": False, "prevent_cai_muster": False,
    }
    # plan_ahead "early": what the hold command describes at the faction's turn start, for the army check
    start_briefing = {
        "focus_factions": list(profiles), "pop_incoming_offers": False, "prevent_cai_muster": False,
    } if drafting and plan_ahead == "early" and config.EARLY_ARMY_CHECK and arm_fn is arm_faction_hold else None
    check_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="watch_check") if start_briefing is not None else None
    # Snapshots for drafts, by the event of the player's turn that takes them -> id of the queued command. "early" takes
    # one when the turn starts (faction that plays first) and one at its end (later factions that need the time).
    click_prep: dict[str, str] = {}
    draft_timing = DraftTiming()
    hold_order: list[str] = []  # LLM factions in the order they were last held
    late_offers: dict[str, list[dict[str, Any]]] = {}  # came with a turn that only took army orders; for the next draft
    native_spend: dict[str, list[float]] = {}  # share of the treasury Attila's AI spent before our last holds
    spec_futures: dict[str, tuple[int, Any, int]] = {}
    draft_dropped: dict[str, threading.Event] = {}  # tells a running draft that nobody will use it
    derived_cache: dict[str, Any] = {}

    def _cancel_speculative(target_key: str | None = None) -> None:
        keys = [target_key] if target_key is not None else list(spec_futures.keys())
        for fk in keys:
            entry = spec_futures.pop(fk, None)
            if entry is None:
                continue
            _st, fut, _ep = entry
            if fk in draft_dropped:
                draft_dropped.pop(fk).set()
            fut.cancel()
            def close_result(done: Any) -> None:
                if not done.cancelled():
                    try:
                        res_spec = done.result()
                        if isinstance(res_spec, dict) and res_spec.get("session") is not None:
                            res_spec["session"].close()
                    except Exception:  # noqa: BLE001
                        pass

            fut.add_done_callback(close_result)

    def _launch_drafts(factions: list[str], turn: int, prepared: dict[str, Any], state: dict[str, Any]) -> None:
        """Plan these factions' coming turns in the background from one campaign snapshot."""
        terrain = _rt_mod.load_or_probe_terrain_map(state, refresh_state=False)
        shared_cache: dict[str, Any] = {}
        launched = []
        for key in factions:
            mode = imperial_mode or config.IMPERIAL_MODE_BY_FACTION.get(key, config.IMPERIAL_MODE)
            if key in spec_futures and spec_futures[key][0] != turn:
                _cancel_speculative(key)  # left over from a turn that was not played with it
            if (
                key in spec_futures or key in ai_paused or min_turns.get(key) != turn
                or key not in (prepared.get("peers") or {})
                or (config.IMPERIAL_SCALING_ENABLED and mode == "council")
            ):
                continue
            check_cancel()
            prompt_path, memory_path = profiles[key]
            with strat_lock:
                ready_plan = ready_strategic.get(key)
            spent = sorted(native_spend.get(key) or [0.0])
            prewarm_pool.close_faction(key)
            with rpc_lock:
                rolling_prev = active_sessions.pop(key, None)
            draft_dropped[key] = threading.Event()

            def _run_draft(
                *,
                _key: str = key,
                _kwargs: dict[str, Any] = {
                    "faction_key": key,
                    "ai_settings": ai_settings[key],
                    "prompt_file": prompt_path,
                    "memory_file": memory_path,
                    "state": state,
                    "prepared_peer": {
                        **prepared["peers"][key],
                        "siege_by_region": prepared.get("siege_by_region") or {},
                        **({"world_vassals": prepared["world_vassals"]} if isinstance(prepared.get("world_vassals"), dict) else {}),
                    },
                    "player_faction_key": player_faction_key,
                    "terrain_map": terrain,
                    "imperial_mode": imperial_mode,
                    "timeout": timeout,
                    "steps_budget": max_steps,
                    "session_timeout_s": session_timeout_s,
                    "debug_reasons": debug_reasons,
                    "chat_dir": chat_dir,
                    "chat_recipients": (
                        (set(profiles) - {key}) | ({player_faction_key} if player_faction_key else set())
                        if chat_dir is not None else None
                    ),
                    "ready_strategic_plan": ready_plan,
                    "live_chat": chat_dir is not None,
                    "derived_cache": shared_cache,
                    "include_faction_lore": include_faction_lore,
                    "game_root": game_root,
                    "directed_movement": directed_movement,
                    "native_construction": native_construction,
                    "native_spend_share": 0.0 if plan_ahead == "economy" else spent[len(spent) // 2],
                    "economy_only": plan_ahead == "economy",
                    "early_draft": plan_ahead == "early",
                    "incoming_offers": list(late_offers.get(key) or []) or None,
                    "dropped": draft_dropped[key],
                    "court_profiles": {k: p for k, p in profiles.items() if k != key},
                    "court_settings": ai_settings,
                    "rolling_prev_session": rolling_prev,
                    "faction_count": len(profiles),
                },
            ) -> dict[str, Any]:
                started = time.monotonic()
                result = _rt_mod.speculative_plan_step1(**_kwargs)
                draft_timing.draft_took(_key, time.monotonic() - started)
                return result

            spec_futures[key] = (turn, spec_pool.submit(_run_draft), reload_epoch["val"])
            launched.append(key)
            emit_audit("draft_launched", faction_key=key, turn=turn, **asdict(ai_settings[key]))
        if launched:
            _log(f"Turn {turn}: drafting ahead for {launched}.")

    def _start_army_check(key: str, turn: Any, hold_result: dict[str, Any]) -> Any:
        """Let the session that drafted this turn check its army orders during Attila's start of the turn."""
        entry, prepared = spec_futures.get(key), hold_result.get("prepared")
        if check_pool is None or entry is None or entry[0] != turn or entry[2] != reload_epoch["val"] or not isinstance(prepared, dict):
            return None
        try:
            state = json.loads(state_file.read_text(encoding="utf-8"))
            if state.get("request_id") != prepared.get("state_request_id"):
                raise ValueError("no matching campaign snapshot")
            with strat_lock:
                ready_plan = ready_strategic.get(key)
            spent = sorted(native_spend.get(key) or [0.0])
            return check_pool.submit(
                _rt_mod.check_early_draft, entry[1], faction_key=key, memory_file=profiles[key][1], state=state,
                prepared_peer=prepared, player_faction_key=player_faction_key,
                terrain_map=_rt_mod.load_or_probe_terrain_map(state, refresh_state=False), imperial_mode=imperial_mode,
                chat_dir=chat_dir,
                chat_recipients=(
                    (set(profiles) - {key}) | ({player_faction_key} if player_faction_key else set())
                    if chat_dir is not None else None
                ),
                ready_strategic_plan=ready_plan, derived_cache={}, include_faction_lore=include_faction_lore,
                directed_movement=directed_movement, native_construction=native_construction,
                native_spend_share=spent[len(spent) // 2],
            )
        except Exception as exc:  # noqa: BLE001
            _log(f"WARNING: no early army check for {key} ({exc}); checking after Attila's start of the turn.")
            return None

    def _arm_click_prep() -> None:
        """Ask Lua to describe every LLM faction when the player ends the turn ("early": also when it starts). Reads only."""
        turns = [t for t in min_turns.values() if isinstance(t, int)]
        if not turns or not player_faction_key:
            return
        phases = ["FactionTurnEnd"] if plan_ahead != "early" else ["FactionTurnStart", "FactionTurnEnd"]
        for phase in phases:
            if phase in click_prep:
                continue
            command = sw_write.build_command(
                [{"type": "version"}],
                command_id=sw_write.make_command_id("watch_click_prep"),
                turn_phase=phase,
                faction_key=player_faction_key,
                min_turn=min(turns),
                lite_snap=True,
                skip_before=True,
                prepare_briefing=draft_prep_config,
            )
            if controlled:
                sw_write.write_command(
                    command, command_path, before_publish=lambda cid=command["command_id"]: owned_pending.add(cid))
            else:
                sw_write.write_command(command, command_path)
            ack = sw_write.wait_for_result(command["command_id"], result_path, timeout_s=10.0, accept_queued=True)
            if ack.get("status") in ("queued", "executed"):
                click_prep[phase] = command["command_id"]

    def _draft_after_click() -> None:
        for phase, command_id in list(click_prep.items()):
            done = read_command_result(command_id, result_path)
            if isinstance(done, dict) and done.get("status") != "queued":
                del click_prep[phase]
                _draft_from_snapshot(phase, done)

    def _draft_from_snapshot(phase: str, done: dict[str, Any]) -> None:
        prepared = done.get("prepared")
        turn = (done.get("after") or {}).get("turn_number")
        try:
            state = json.loads(state_file.read_text(encoding="utf-8"))
            if not isinstance(prepared, dict) or state.get("request_id") != prepared.get("state_request_id"):
                raise ValueError("no matching campaign snapshot")
            targets = list(profiles)
            if plan_ahead == "early":
                if phase == "FactionTurnEnd" and isinstance(turn, int):
                    draft_timing.end_turn_clicked(turn, time.monotonic())
                order = [k for k in hold_order if min_turns.get(k) == turn and k not in ai_paused]
                if not order:
                    # First round before play order is known: draft at End Turn click so even Round 1 is fast.
                    targets = [k for k in profiles if min_turns.get(k) == turn and k not in ai_paused] if phase == "FactionTurnEnd" else []
                elif phase == "FactionTurnStart":
                    targets = [k for i, k in enumerate(order) if draft_timing.start_for(k, order[:i]) == PLAYER_START]
                else:
                    # End Turn click: launch factions scheduled for CLICK (plus any PLAYER_START ones not started yet).
                    targets = [
                        k for i, k in enumerate(order)
                        if draft_timing.start_for(k, order[:i]) in (PLAYER_START, CLICK)
                    ]
            _launch_drafts(targets, turn, prepared, state)
        except _WatchInterrupted:
            raise
        except Exception as exc:  # noqa: BLE001
            _log(f"WARNING: could not draft ahead ({exc}); the factions plan at their own turn.")

    owned_holds: dict[str, str] = {}
    owned_pending: set[str] = set()
    cleanup_held_faction: str | None = None
    cleanup_held_turn: int | None = None
    diplomacy_attempted = False
    native_bridge_failed = False
    release_status = "not_needed"
    recovery: dict[str, Any] = {}

    def note_release(result: dict[str, Any], **fields: Any) -> None:
        nonlocal release_status
        status = result.get("status")
        if status == "game_exited":
            release_status = "game_exited"
        elif _release_confirmed(result):
            if release_status != "unconfirmed":
                release_status = "released"
        elif status != "noop":
            release_status = "unconfirmed"
        emit("turn_released", release_status="released" if _release_confirmed(result) else status, **fields)

    def register_hold(key: str, hold_id: str, prep_id: str | None) -> None:
        check_cancel()
        owned_holds[hold_id] = key
        if prep_id:
            owned_pending.add(prep_id)

    def before_order_write(batches: list[dict[str, Any]]) -> None:
        check_cancel()
        owned_pending.update(batch["command_id"] for batch in batches if batch["turn_phase"] != "immediate")

    try:
        check_cancel()
        if use_bundle_pipeline:
            sw_write.enable_serialized_writes(True, ack_timeout_s=10.0)
        def _apply_native_diplomacy_locks() -> None:
            nonlocal diplomacy_attempted, hook_active
            diplomacy_attempted = lock_diplomacy_fn is lock_faction_diplomacy
            hook_csv = ",".join(profiles) if multi else primary_faction
            if multi and lock_diplomacy_fn is lock_faction_diplomacy:
                lock_actions: list[dict[str, Any]] = [
                    {
                        "type": "force_diplomacy",
                        "faction_key": key,
                        "target_faction_key": "all",
                        "diplomacy": "all",
                        "can_offer": False,
                        "can_accept": True,
                        "bidirectional": False,
                        "reverse_can_offer": True,
                        "reverse_can_accept": True,
                    }
                    for key in profiles
                ]
                lock_actions.append(
                    {
                        "type": "enable_diplomacy_hook",
                        "rpc_dir": str(command_path.parent),
                        "wait_ms": 45000,
                        "faction_keys": list(profiles),
                    }
                )
                lock_cmd = sw_write.build_command(
                    lock_actions,
                    command_id=sw_write.make_command_id("watch_lock_dip"),
                    turn_phase="immediate",
                    faction_key=primary_faction,
                    lite_snap=True,
                    skip_before=True,
                )
                sw_write.write_command(lock_cmd, command_path)
                lock_res = sw_write.wait_for_result(lock_cmd["command_id"], result_path, timeout_s=15.0)
                if lock_res.get("status") != "executed":
                    raise RuntimeError(f"Failed to lock native diplomacy / hook for {profiles}: {lock_res}")
                hook_active = True
                for idx_k, key in enumerate(profiles):
                    acts = lock_res.get("actions") or []
                    lmsg = acts[idx_k].get("message") if idx_k < len(acts) else "ok"
                    _log(f"Locked native CAI outgoing diplomacy for {key}: {lmsg}")
            else:
                for key in profiles:
                    lock_kw: dict[str, Any] = (
                        {
                            "enable_hook": key == primary_faction,
                            "hook_faction_key": hook_csv,
                            "bidirectional": False,
                        }
                        if multi
                        else {}
                    )
                    lock_res = lock_diplomacy_fn(
                        key, command_path=command_path, result_path=result_path, **lock_kw,
                    )
                    lock_msg = ((lock_res.get("actions") or [{}])[0]).get("message")
                    if key == primary_faction and lock_diplomacy_fn is lock_faction_diplomacy:
                        hook_active = True
                    _log(f"Locked native CAI outgoing diplomacy for {key}: {lock_msg}")

        if lock_native_diplomacy:
            _apply_native_diplomacy_locks()

        if hook_active:
            def _after_pipe_reply(_offer: dict[str, Any], resp: dict[str, Any]) -> None:
                commit_fn = resp.pop("_commit_memory", None)
                if callable(commit_fn):
                    with rpc_lock:
                        if not rpc_stop.is_set():
                            commit_fn()

            rpc_pipe_server = _DipRpcPipeServer(
                lambda offer: _resolve_offer_obj(offer, write_response_file=False, defer_memory_write=True),
                after_reply=_after_pipe_reply,
            )
            rpc_pipe_server.start()

            def _rpc_worker() -> None:
                while not rpc_stop.wait(0.15):
                    try:
                        _poll_rpc_only()
                    except Exception as exc:  # noqa: BLE001
                        _log(f"WARNING: background diplomacy RPC poll error: {exc}")

            rpc_thread = threading.Thread(target=_rpc_worker, name="watch_turns_rpc", daemon=True)
            rpc_thread.start()

        if chat_dir is not None:
            chat_dir.mkdir(parents=True, exist_ok=True)
            if chat_console:
                console_cmd = app_paths.diplomatic_chat_command(
                    chat_dir,
                    str(player_faction_key or config.PLAYER_FACTION_KEY),
                    list(profiles),
                )
                chat_proc = subprocess.Popen(
                    console_cmd,
                    creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
                )
                _log(f"Opened interactive diplomatic chat console for {list(profiles)}.")
            else:
                _log(
                    f"Live chat enabled in {chat_dir}. Open console with: "
                    f"python -m ai_agent.faction_ai.diplomatic_chat {chat_dir} --interactive"
                )

        emit("ready", turn=next_min_turn, faction_keys=list(profiles))
        while target_turns is None or len(handled_turns) < target_turns:
            check_cancel()
            active_hold_id: str | None = None
            prep_cmd_id: str | None = None
            armed_cmd_id: str | None = None
            hold_active = False
            held_turn_num: int | None = next_min_turn
            timing: TurnTiming | None = None
            timing_reported = False
            reloaded_turn = None
            vm_reset_detected = False
            vm_reset_turn = None
            vm_reset_live_pending = None
            mid_turn_vm_reset_snap: dict[str, Any] | None = None
            waiting_hold_ids.clear()
            prewarm_sess: TurnSession | None = None
            draft_sess: TurnSession | None = None
            speculation: dict[str, Any] = {"status": "not_scheduled"}

            def audit_turn(event: str, **fields: Any) -> None:
                if on_audit_fn is not None:
                    with timing.measure("audit_write", step=fields.get("step")):
                        emit_audit(event, faction_key=faction_key, turn=held_turn_num,
                                   hold_command_id=active_hold_id, **fields)

            try:
                for key in profiles:
                    check_cancel()
                    if key in pending or key in ai_paused:
                        continue
                    arm_options: dict[str, Any] = {"start_briefing": start_briefing} if start_briefing is not None else {}
                    if controlled and arm_fn is arm_faction_hold:
                        arm_options["before_write"] = lambda hold, prep: register_hold(key, hold, prep)
                    if use_bundle_pipeline:
                        peer_list = (
                            [p for p in focus_factions_list
                             if p != key and p not in ai_paused and min_turns.get(p) == min_turns.get(key)]
                            if spec_pool is not None
                            else []
                        )
                        prep_cfg: dict[str, Any] = {"focus_factions": focus_factions_list}
                        if peer_list:
                            prep_cfg["peer_factions"] = peer_list
                        hold_cmd, _ = arm_fn(
                            key,
                            min_turn=min_turns[key],
                            command_path=command_path,
                            result_path=result_path,
                            lite_snap=True,
                            skip_before=True,
                            prepare_briefing=prep_cfg,
                            **arm_options,
                        )
                        if isinstance(hold_cmd.get("_prep_command_id"), str):
                            prep_pending[key] = hold_cmd["_prep_command_id"]
                    else:
                        hold_cmd, _ = arm_fn(
                            key, min_turn=min_turns[key], command_path=command_path, result_path=result_path,
                            **arm_options,
                        )
                    pending[key] = hold_cmd["command_id"]
                    if controlled:
                        owned_holds[pending[key]] = key
                    emit("hold_armed", faction_key=key, turn=min_turns[key], command_id=pending[key])
                    _log(f"Armed FactionTurnStart hold for {key} (min_turn={min_turns[key]}, id={pending[key]}).")

                if drafting and plan_ahead in ("click", "economy", "early"):
                    try:
                        _arm_click_prep()
                    except (OSError, RuntimeError) as exc:
                        _log(f"WARNING: could not prepare drafting ahead: {exc}")
                _prewarm_eligible_factions()

                hold_kw: dict[str, Any] = {
                    "poll_interval_s": min(poll_interval_s, 0.05) if (probe_fn is None and use_bundle_pipeline) else poll_interval_s,
                    "check_running": check_running,
                    "is_running_fn": is_running_fn,
                    "result_path": result_path,
                    "sleep_fn": sleep_fn,
                }
                try:
                    waiting_hold_ids.clear()
                    while not pending:  # Attila plays all of them for now; the tick ends this wait
                        check_cancel()
                        if check_running and not is_running_fn():
                            break
                        _poll_until_hold()
                        sleep_fn(0.5)
                    if not pending:
                        hold_wait = {"status": "game_exited", "reason": "Attila.exe is no longer running"}
                    elif multi:
                        waiting_hold_ids.update(pending.values())
                        hold_wait = wait_any_hold_fn(pending, tick_fn=_poll_until_hold, **hold_kw)
                        if hold_wait.get("faction_key") in pending:
                            faction_key = hold_wait["faction_key"]
                            held_turn_num = min_turns[faction_key]
                            armed_cmd_id = pending.pop(faction_key)
                    else:
                        armed_cmd_id = pending.pop(primary_faction)
                        waiting_hold_ids.add(armed_cmd_id)
                        hold_wait = wait_hold_fn(armed_cmd_id, tick_fn=_poll_until_hold, **hold_kw)
                    waiting_hold_ids.clear()
                except _WatchInterrupted:
                    waiting_hold_ids.clear()
                    raise
                except InterruptedError:
                    waiting_hold_ids.clear()
                    if ai_resume:
                        ai_resume = False
                        if armed_cmd_id is not None:
                            pending[primary_faction] = armed_cmd_id
                            armed_cmd_id = None
                        continue
                    if vm_reset_detected:
                        if armed_cmd_id is not None and primary_faction not in pending:
                            pending[primary_faction] = armed_cmd_id
                        _clear_live_pending_in_lua(vm_reset_live_pending)
                        pending.clear()
                        prep_pending.clear()
                        owned_holds.clear()
                        owned_pending.clear()
                        armed_cmd_id = None
                        _invalidate_campaign_caches()
                        if lock_native_diplomacy:
                            for lock_attempt in range(2):
                                try:
                                    _apply_native_diplomacy_locks()
                                    break
                                except Exception as lock_exc:  # noqa: BLE001
                                    if lock_attempt == 0:
                                        sleep_fn(0.3)
                                    else:
                                        _log(f"WARNING: failed to re-apply native diplomacy locks after Lua VM reset: {lock_exc}")
                        if isinstance(vm_reset_turn, int):
                            for k, cur_min in list(min_turns.items()):
                                if isinstance(cur_min, int) and vm_reset_turn > cur_min:
                                    min_turns[k] = vm_reset_turn
                            if isinstance(next_min_turn, int) and vm_reset_turn > next_min_turn:
                                next_min_turn = vm_reset_turn
                        _log(
                            f"Detected campaign Lua VM reset (lost armed holds on Turn {vm_reset_turn} — "
                            "e.g. after a manual battle or save reload); re-arming holds and diplomacy locks."
                        )
                        continue
                    if reloaded_turn is not None:
                        if armed_cmd_id is not None and primary_faction not in pending:
                            pending[primary_faction] = armed_cmd_id
                        _clear_live_pending_in_lua(None)
                        armed_cmd_id = None
                        pending.clear()
                        prep_pending.clear()
                        owned_holds.clear()
                        owned_pending.clear()
                        _invalidate_campaign_caches()
                        if chat_dir is not None:
                            diplomatic_chat.prune_future_turns(chat_dir, reloaded_turn)
                        if lock_native_diplomacy:
                            try:
                                _apply_native_diplomacy_locks()
                            except Exception as lock_exc:  # noqa: BLE001
                                _log(f"WARNING: failed to re-apply native diplomacy locks after reload: {lock_exc}")
                        next_min_turn = reloaded_turn
                        min_turns = dict.fromkeys(profiles, reloaded_turn)
                        _log(f"Detected save reload back to Turn {reloaded_turn}; reset watcher min_turns and re-arming holds.")
                        continue
                    raise

                if hold_wait["status"] == "game_exited":
                    final_status = "game_exited"
                    final_reason = hold_wait.get("reason")
                    _log("Attila.exe closed while waiting for turn; stopping cleanly.")
                    break

                if hold_wait["status"] != "held":
                    raise RuntimeError(hold_wait.get("reason") or f"Unexpected hold status: {hold_wait}")
                if armed_cmd_id is None:
                    raise RuntimeError("The hold waiter did not identify an armed faction")

                hold_active = True
                active_hold_id = armed_cmd_id
                _draft_after_click()
                timing = TurnTiming()
                held_since = timing.started
                armed_cmd_id = None
                prompt_file, mem_path = profiles[faction_key]
                held_turn_num = min_turns[faction_key]
                if interactive and hold_popup:
                    _log(f"Interactive mode: {faction_key}'s turn started; resuming the turn watcher.")
                hold_popup = None
                hold_res = hold_wait.get("hold_result") or {}
                after_hold = hold_res.get("after") or {}
                before_hold = hold_res.get("before") or {}
                if isinstance(after_hold.get("turn_number"), int):
                    held_turn_num = after_hold["turn_number"]
                cleanup_held_faction = faction_key
                cleanup_held_turn = held_turn_num
                _note_player_turn_over()
                emit("turn_held", faction_key=faction_key, turn=held_turn_num, command_id=active_hold_id)
                audit_turn("turn_held", personality=prompt_file.name, **asdict(ai_settings[faction_key]))
                check_cancel()
                army_check = _start_army_check(faction_key, held_turn_num, hold_res)
                treasury_turn_start = (
                    (after_hold.get("faction") or {}).get("treasury")
                    if isinstance((after_hold.get("faction") or {}).get("treasury"), int)
                    else (before_hold.get("faction") or {}).get("treasury")
                )

                faction_ai_pre = ai_settings[faction_key]
                if _can_prewarm_faction(faction_key, early=False):
                    _schedule_prewarm(faction_key, early=False)
                    # For non-blocking Popen CLIs (agy/claude/ollama), let the quick spawn finish before
                    # wait_phase_fn; for codex, let synchronous RPC handshake overlap with wait_phase_fn.
                    if faction_ai_pre.agent != "codex":
                        prewarm_pool.wait_started(faction_key, timeout_s=0.25)

                phase_kw: dict[str, Any] = {
                    "probe_fn": probe_fn,
                    "check_running": check_running,
                    "is_running_fn": is_running_fn,
                    "command_path": command_path,
                    "result_path": result_path,
                    "sleep_fn": sleep_fn,
                }
                prep_cmd_id = prep_pending.pop(faction_key, None) if use_bundle_pipeline else None
                if prep_cmd_id:
                    phase_kw["prep_command_id"] = prep_cmd_id
                def on_popup(popup: str) -> None:
                    emit("popup_wait", faction_key=faction_key, turn=held_turn_num, popup=popup)
                    audit_turn("popup_wait", popup=popup)

                if wait_phase_fn is wait_for_faction_about_to_end_turn:
                    if interactive:
                        phase_kw["interactive"] = True
                        phase_kw["tick_fn"] = _poll_rpc_offer
                    if controlled:
                        phase_kw["check_cancel"] = check_cancel
                    if on_event_fn is not None or on_audit_fn is not None:
                        phase_kw["on_popup"] = on_popup
                    if wait_phase_fn is wait_for_faction_about_to_end_turn and known_lua_session_id:
                        phase_kw["expected_lua_session_id"] = known_lua_session_id
                with timing.measure("native_turn_and_preparation_wait"):
                    phase_res = wait_phase_fn(faction_key, **phase_kw)
                    check_cancel()

                    if phase_res["status"] == "interrupted_popup" and auto_diplomacy and et_mod._is_only_diplomacy_popup(phase_res.get("snapshot") or {}):
                        respond_diplomacy_fn(choice=auto_diplomacy, command_path=command_path, result_path=result_path)
                        sleep_fn(poll_interval_s)
                        phase_res = wait_phase_fn(faction_key, **phase_kw)

                    if phase_res["status"] == "interrupted_popup" and interactive:
                        cleared, cur_snap, err_status = _wait_for_interactive_popup_clear(
                            phase_res.get("snapshot") or {"blocking_ui": [{"id": phase_res.get("reason")}]},
                            faction_key=faction_key,
                            probe_fn=probe_fn,
                            command_path=command_path,
                            result_path=result_path,
                            poll_interval_s=poll_interval_s,
                            check_running=check_running,
                            is_running_fn=is_running_fn,
                            sleep_fn=sleep_fn,
                            tick_fn=_poll_rpc_offer,
                            check_cancel=check_cancel,
                            on_popup=on_popup,
                        )
                        if not cleared:
                            phase_res = {"status": err_status or "game_exited", "reason": "Attila.exe closed during popup"}
                        else:
                            phase_res = wait_phase_fn(faction_key, **phase_kw)

                if phase_res["status"] == "game_exited":
                    hold_active = False
                    final_status = "game_exited"
                    final_reason = phase_res.get("reason")
                    _log("Attila.exe closed during turn hold; stopping cleanly.")
                    break

                if phase_res["status"] == "interrupted_popup":
                    final_status = "stopped_on_popup"
                    final_reason = phase_res.get("reason")
                    _log(f"Blocking popup interrupted {faction_key}'s turn ({final_reason}); releasing hold and stopping.")
                    break

                if phase_res["status"] in ("missed_turn", "vm_reset"):
                    hold_active = False
                    cleanup_held_faction = None
                    cleanup_held_turn = None
                    if active_hold_id is not None:
                        owned_holds.pop(active_hold_id, None)
                    snap = phase_res.get("snapshot") or {}
                    was_vm_reset = phase_res["status"] == "vm_reset" or _recover_mid_turn_vm_reset(
                        snap, current_faction=faction_key, rearm_peers=False,
                    )
                    if phase_res["status"] == "vm_reset":
                        _recover_mid_turn_vm_reset(snap, current_faction=faction_key, rearm_peers=False)
                    if was_vm_reset:
                        pending.clear()
                        prep_pending.clear()
                        owned_holds.clear()
                        owned_pending.clear()
                        if not check_running or is_running_fn():
                            try:
                                release_fn(
                                    faction_key,
                                    unlock_faction=True,
                                    unpause_end_turn=True,
                                    force_end_turn=False,
                                    command_path=command_path,
                                    result_path=result_path,
                                    check_running=check_running,
                                    is_running_fn=is_running_fn,
                                )
                            except Exception:  # noqa: BLE001
                                pass
                        _log(
                            f"Lua VM reset during {faction_key} turn preparation "
                            f"(turn={snap.get('turn_number')}); re-arming all holds."
                        )
                    else:
                        _log(f"Missed {faction_key} turn window (now player turn {snap.get('turn_number')}); re-arming.")
                    if isinstance(snap.get("turn_number"), int):
                        next_min_turn = snap["turn_number"]
                        if was_vm_reset:
                            for k, cur_min in list(min_turns.items()):
                                if isinstance(cur_min, int) and snap["turn_number"] > cur_min:
                                    min_turns[k] = snap["turn_number"]
                        else:
                            min_turns[faction_key] = next_min_turn
                    continue

                if phase_res["status"] != "ready":
                    raise RuntimeError(phase_res.get("reason") or f"Failed waiting for FactionAboutToEndTurn: {phase_res}")

                prepared_data = phase_res.get("prepared") if isinstance(phase_res.get("prepared"), dict) else None
                if verification_telemetry and isinstance(prepared_data, dict):
                    emit(
                        "prepared_telemetry", faction_key=faction_key, turn=held_turn_num,
                        data={key: prepared_data[key] for key in ("finance", "world_vassals") if key in prepared_data},
                    )
                if isinstance(prepared_data, dict) and prepared_data.get("restored_cai_muster"):
                    _log(f"Turn {held_turn_num}: restored {len(prepared_data['restored_cai_muster'])} army(s) from involuntary native CAI stance: {prepared_data['restored_cai_muster']}")
                faction_ai = ai_settings[faction_key]
                audit_turn("turn_prepared", prepare_command_id=prep_cmd_id,
                           prepared_request_id=(prepared_data or {}).get("state_request_id"))
                _log(f"Turn {held_turn_num}: {faction_key} held at FactionAboutToEndTurn. "
                     f"Refreshing state and running {faction_ai.agent}...")

                following: list[str] = []
                if drafting and plan_ahead in ("next", "early"):
                    # Late enough that little changes before their turn, early enough to be ready. Factions act in the
                    # same order every round; the first round only drafts when there is no doubt who is left.
                    if faction_key in hold_order:
                        following = hold_order[hold_order.index(faction_key) + 1:]
                        hold_order.remove(faction_key)
                    elif len(profiles) - len(hold_order) == 2:
                        following = [k for k in profiles if k != faction_key and k not in hold_order]
                    if plan_ahead == "early":
                        # Launch every later faction scheduled to start at `faction_key` (or earlier as a safety net).
                        following = [k for k in following if min_turns.get(k) == held_turn_num]
                        following = [
                            k for i, k in enumerate(following)
                            if draft_timing.start_for(k, [faction_key, *following[:i]]) in (PLAYER_START, CLICK, faction_key)
                        ]
                    else:
                        following = [k for k in following if min_turns.get(k) == held_turn_num][:PLAN_AHEAD_FACTIONS]
                    hold_order.append(faction_key)
                if following and isinstance(prepared_data, dict) and isinstance(held_turn_num, int):
                    try:
                        draft_state = json.loads(state_file.read_text(encoding="utf-8"))
                        if draft_state.get("request_id") != prepared_data.get("state_request_id"):
                            raise ValueError("no matching campaign snapshot")
                        _launch_drafts(following, held_turn_num, prepared_data, draft_state)
                    except _WatchInterrupted:
                        raise
                    except Exception as exc:  # noqa: BLE001
                        _log(f"WARNING: could not draft ahead ({exc}); the factions plan at their own turn.")
                elif (
                    spec_pool is not None and not drafting
                    and isinstance(prepared_data, dict)
                    and isinstance(prepared_data.get("peers"), dict)
                    and isinstance(held_turn_num, int)
                    and state_file.is_file()
                ):
                    spec_peers = [
                        p for p in profiles
                        if p != faction_key
                        and p not in spec_futures
                        and p not in ai_paused
                        and min_turns.get(p) == held_turn_num
                        and p in prepared_data["peers"]
                    ]
                    if spec_peers:
                        try:
                            spec_base_state = json.loads(state_file.read_text(encoding="utf-8"))
                            if turn_planning == "split_turn" and (
                                spec_base_state.get("turn") != held_turn_num
                                or not prepared_data.get("state_request_id")
                                or spec_base_state.get("request_id") != prepared_data["state_request_id"]
                            ):
                                raise ValueError("peer preparation does not match the held-turn state dump")
                            spec_tmap = (
                                _rt_mod.load_or_probe_terrain_map(spec_base_state, refresh_state=False)
                                if turn_planning != "split_turn" else None
                            )
                            spec_derived_cache: dict[str, Any] = {}
                            ep_snap = reload_epoch["val"]
                            launched_peers: list[str] = []
                            for pkey in spec_peers:
                                check_cancel()
                                p_mode = imperial_mode or config.IMPERIAL_MODE_BY_FACTION.get(pkey, config.IMPERIAL_MODE)
                                if config.IMPERIAL_SCALING_ENABLED and p_mode == "council" and turn_planning != "split_turn":
                                    continue
                                p_prompt, p_mem = profiles[pkey]
                                p_prep = {
                                    **prepared_data["peers"][pkey],
                                    "siege_by_region": prepared_data.get("siege_by_region") or {},
                                    **({"world_vassals": prepared_data["world_vassals"]} if isinstance(prepared_data.get("world_vassals"), dict) else {}),
                                }
                                p_strat_worker = inflight_strategic.get(pkey)
                                p_strat_alive = bool(p_strat_worker is not None and p_strat_worker.is_alive())
                                with strat_lock:
                                    p_ready_plan = ready_strategic.get(pkey)
                                if turn_planning != "split_turn" and p_ready_plan is None and p_strat_alive:
                                    _log(
                                        f"Turn {held_turn_num}: skipped speculative Step 1 for {pkey} "
                                        "(background strategic review in flight)."
                                    )
                                    continue
                                p_recips = set(profiles) - {pkey}
                                if player_faction_key:
                                    p_recips.add(player_faction_key)
                                if turn_planning == "split_turn":
                                    fut = spec_pool.submit(
                                        _rt_mod.plan_turn_preparation, faction_key=pkey, ai_settings=ai_settings[pkey],
                                        prompt_file=p_prompt, memory_file=p_mem, state=spec_base_state, prepared_peer=p_prep,
                                        timeout=min(timeout, 30.0), native_construction=native_construction,
                                    )
                                    spec_futures[pkey] = (held_turn_num, fut, ep_snap)
                                    if prewarm_pool.active_count() < MAX_EARLY_PREWARM_FACTIONS:
                                        _schedule_prewarm(pkey, early=True)
                                    launched_peers.append(pkey)
                                    audit_turn("split_planning_launched", target_faction=pkey, **asdict(ai_settings[pkey]))
                                    continue
                                prewarm_pool.close_faction(pkey)
                                fut = spec_pool.submit(
                                    _rt_mod.speculative_plan_step1,
                                    faction_key=pkey,
                                    ai_settings=ai_settings[pkey],
                                    prompt_file=p_prompt,
                                    memory_file=p_mem,
                                    state=spec_base_state,
                                    prepared_peer=p_prep,
                                    player_faction_key=player_faction_key,
                                    terrain_map=spec_tmap,
                                    imperial_mode=imperial_mode,
                                    timeout=timeout,
                                    steps_budget=max_steps,
                                    session_timeout_s=session_timeout_s,
                                    debug_reasons=debug_reasons,
                                    chat_dir=chat_dir,
                                    chat_recipients=p_recips if chat_dir is not None else None,
                                    ready_strategic_plan=p_ready_plan,
                                    live_chat=bool(chat_dir is not None),
                                    derived_cache=spec_derived_cache,
                                    include_faction_lore=include_faction_lore,
                                    game_root=game_root,
                                    building_shortlist=turn_planning == "building_shortlist",
                                    directed_movement=directed_movement,
                                    native_construction=native_construction,
                                )
                                spec_futures[pkey] = (held_turn_num, fut, ep_snap)
                                launched_peers.append(pkey)
                                audit_turn("speculative_launched", target_faction=pkey, **asdict(ai_settings[pkey]))
                            stage_name = "split preparation" if turn_planning == "split_turn" else "speculative Step 1"
                            if launched_peers:
                                _log(f"Turn {held_turn_num}: launched {stage_name} for {launched_peers}.")
                        except _WatchInterrupted:
                            raise
                        except Exception as exc:  # noqa: BLE001
                            _log(f"WARNING: parallel Step-1 fan-out skipped: {exc}")

                check_cancel()
                incoming_offers: list[dict[str, Any]] = []
                if pop_offers_fn is not None:
                    incoming_offers = pop_offers_fn(
                        faction_key,
                        command_path=command_path,
                        result_path=result_path,
                    )
                elif hook_active:
                    if prepared_data is not None and isinstance(prepared_data.get("incoming_offers"), list):
                        drained = prepared_data["incoming_offers"]
                    else:
                        drained = pop_incoming_offers(
                            faction_key,
                            command_path=command_path,
                            result_path=result_path,
                        )
                    for item in drained:
                        recip = item.get("recipient")
                        dest = recip if isinstance(recip, str) and recip in buffered_offers else faction_key
                        buffered_offers[dest].append(item)
                    incoming_offers = buffered_offers.pop(faction_key, [])
                    buffered_offers[faction_key] = []
                if incoming_offers:
                    _log(f"Turn {held_turn_num}: forwarded {len(incoming_offers)} captured AI offer(s) into briefing.")

                turn_kwargs: dict[str, Any] = {
                    **asdict(faction_ai),
                    "faction_key": faction_key,
                    "player_faction_key": player_faction_key,
                    "timeout": timeout,
                    "state_file": state_file,
                    "prompt_file": prompt_file,
                    "memory_file": mem_path,
                    "refresh_state": True,
                    "execute": True,
                    "save_mem": True,
                    "mid_turn": True,
                }
                if run_turn_fn is run_faction_turn:
                    turn_kwargs["defer_post_writes"] = True
                    turn_kwargs["timing"] = timing
                    turn_kwargs["building_shortlist"] = turn_planning != "current"
                    turn_kwargs["directed_movement"] = directed_movement
                    turn_kwargs["native_construction"] = native_construction
                    if on_audit_fn is not None:
                        turn_kwargs["audit"] = audit_turn
                    if prepared_data is not None:
                        turn_kwargs["prepared_briefing"] = prepared_data
                if run_turn_fn is run_faction_turn or max_steps != config.MAX_TURN_STEPS:
                    turn_kwargs["max_steps"] = max_steps
                if incoming_offers:
                    turn_kwargs["incoming_offers"] = incoming_offers
                if debug_reasons is not None:
                    turn_kwargs["debug_reasons"] = debug_reasons
                if imperial_mode is not None and run_turn_fn is run_faction_turn:
                    turn_kwargs["imperial_mode"] = imperial_mode

                if run_turn_fn is run_faction_turn:
                    ready_plan = _take_ready_strategic(faction_key, held_turn_num)
                    turn_kwargs["ready_strategic_plan"] = ready_plan
                    spec_entry = spec_futures.pop(faction_key, None)
                    if spec_entry is not None and turn_planning == "split_turn":
                        spec_turn, future, spec_epoch = spec_entry
                        result = None
                        if spec_turn != held_turn_num or spec_epoch != reload_epoch["val"]:
                            speculation["status"] = "split_stale"
                        elif not future.done():
                            speculation["status"] = "split_late"
                            if on_audit_fn is not None:
                                def audit_late_preparation(done, actor=faction_key, turn=held_turn_num, hold_id=active_hold_id):
                                    if done.cancelled():
                                        return
                                    try:
                                        late = done.result()
                                        details = {"seconds": late["seconds"], "usage": late.get("usage")}
                                    except Exception as exc:  # noqa: BLE001
                                        details = {"error": str(exc)}
                                    emit_audit("split_planning_late_completion", faction_key=actor, turn=turn,
                                               hold_command_id=hold_id, **details)

                                future.add_done_callback(audit_late_preparation)
                        else:
                            try:
                                result = future.result()
                                hold_snapshot = phase_res.get("snapshot") or {}
                                hold_verified = matches_held_turn(hold_snapshot, faction_key, held_turn_num)
                                turn_kwargs["turn_preparation"] = result["plan"]
                                if hold_verified:
                                    turn_kwargs["preparation_hold"] = hold_snapshot
                                    turn_kwargs["watched_factions"] = set(profiles)
                                speculation.update(status="split_ready", seconds=result["seconds"], usage=result.get("usage"),
                                                   hold_verified=hold_verified)
                            except Exception as exc:  # noqa: BLE001
                                speculation.update(status="split_failed", reason=str(exc))
                        future.cancel()
                        audit_turn("split_planning_result", **speculation, prompt=(result or {}).get("prompt"),
                                   plan=(result or {}).get("plan"))
                        spec_entry = None
                    draft_wait_s = 0.0
                    if spec_entry is not None and drafting:
                        draft_turn, draft_future, draft_epoch = spec_entry
                        if draft_turn == held_turn_num and draft_epoch == reload_epoch["val"]:
                            try:
                                with timing.measure("draft_wait") as draft_wait_span:
                                    drafted = draft_future.result(
                                        timeout=max(5.0, config.provider_timeout(faction_ai.agent, timeout)),
                                    )
                                draft_wait_s = float(draft_wait_span.get("duration_ms") or 0.0) / 1000.0
                                draft_sess = drafted["session"]
                                if not drafted["session"].is_alive or not drafted["session"].uses_native_session:
                                    raise RuntimeError("the drafting session is gone")
                                turn_kwargs["precomputed_step1"] = {
                                    **drafted,
                                    "check": army_check,
                                    "mode": plan_ahead if plan_ahead in ("economy", "early")
                                    else "shadow" if config.PLAN_AHEAD_SHADOW else "review",
                                }
                                speculation.update(status="drafted", seconds=drafted["seconds"])
                            except Exception as exc:  # noqa: BLE001
                                speculation.update(status="draft_failed", reason=str(exc))
                                _log(f"WARNING: no usable draft for {faction_key} ({exc}); planning now.")
                        else:
                            speculation.update(status="stale", candidate_turn=draft_turn)
                        if "precomputed_step1" not in turn_kwargs:
                            spec_futures[faction_key] = spec_entry
                            _cancel_speculative(faction_key)
                        spec_entry = None
                    if drafting and isinstance(held_turn_num, int):
                        draft_timing.turn_reached(
                            faction_key, held_turn_num, held_since,
                            drafted="precomputed_step1" in turn_kwargs, draft_wait_s=draft_wait_s,
                        )
                    if plan_ahead in ("economy", "early"):
                        if "precomputed_step1" in turn_kwargs:
                            late_offers[faction_key] = incoming_offers
                        elif earlier := late_offers.pop(faction_key, None):
                            turn_kwargs["incoming_offers"] = [*[o for o in earlier if o not in incoming_offers], *incoming_offers]
                    if spec_entry is not None:
                        spec_turn, spec_fut, spec_ep = spec_entry
                        if spec_turn == held_turn_num and spec_ep == reload_epoch["val"]:
                            spec_out = None
                            try:
                                with timing.measure("speculative_model_wait"):
                                    spec_agent = getattr(ai_settings.get(faction_key), "agent", None)
                                    spec_out = spec_fut.result(
                                        timeout=max(5.0, config.provider_timeout(spec_agent, timeout))
                                    )
                                spec_sess = spec_out.get("session")
                                live_mem = load_memory(mem_path, faction_key)
                                live_prev = live_mem.get("_prev_snapshot") if isinstance(live_mem.get("_prev_snapshot"), dict) else {}
                                live_state, live_briefing, live_probe_ok = _rt_mod._load_and_probe_briefing(
                                    state_file,
                                    faction_key,
                                    courts=profiles if chat_dir is not None else (),
                                    player_faction_key=player_faction_key,
                                    incoming_offers=incoming_offers or None,
                                    refresh_state=True,
                                    memory=live_mem,
                                    imperial_mode_override=imperial_mode,
                                    prepared_briefing=prepared_data,
                                    derived_cache=derived_cache,
                                    include_leader_profile=include_faction_lore,
                                    timing=timing,
                                )
                                if (
                                    isinstance(live_prev.get("treasury"), (int, float))
                                    and isinstance((live_briefing.get("our_faction") or {}).get("treasury"), (int, float))
                                ):
                                    live_briefing["our_faction"]["treasury_change_last_turn"] = (
                                        int(live_briefing["our_faction"]["treasury"]) - int(live_prev["treasury"])
                                    )
                                live_tnum = int(live_briefing.get("turn") or 0)
                                _rt_mod.sync_memory_for_turn(live_mem, live_tnum)
                                live_mem_obs = _rt_mod.record_turn_observations(
                                    live_mem, live_briefing, turn=live_tnum, state=live_state,
                                )
                                apply_ready_strategic_plan(live_mem_obs, ready_plan, live_briefing)
                                fp_briefing, _live_inbox, live_inbox_sig = _rt_mod.attach_chat_context(
                                    live_briefing,
                                    chat_dir=chat_dir,
                                    faction_key=faction_key,
                                    player_faction_key=player_faction_key,
                                    turn_num=live_tnum,
                                    since_court_turn=int(live_mem_obs.get("last_turn") or 0),
                                    include_court_chat=bool(profiles),
                                )
                                live_fp = _rt_mod.compute_turn_invalidation_fingerprint(
                                    fp_briefing,
                                    incoming_offers=incoming_offers or None,
                                    inbox_sig=live_inbox_sig,
                                    strategic_plan=live_mem_obs.get("strategic_plan"),
                                )
                                turn_kwargs["preloaded_state_briefing"] = (live_state, live_briefing, live_probe_ok)
                                turn_kwargs["preloaded_memory_updates"] = {"_trade_probe": live_mem.get("_trade_probe")}
                                if live_fp == spec_out["fingerprint"]:
                                    _log(
                                        f"Turn {held_turn_num}: {faction_key} speculative Step-1 CACHE HIT "
                                        f"(saved {spec_out.get('seconds', 0.0):.2f}s)."
                                    )
                                    turn_kwargs["precomputed_step1"] = {"mode": "hit", **spec_out}
                                    speculation["status"] = "exact_hit"
                                else:
                                    can_val, val_reason = _rt_mod.can_fast_validate_speculative_plan(
                                        spec_out["briefing"],
                                        fp_briefing,
                                        spec_out["plan"],
                                        terrain_map=spec_tmap,
                                        spec_inbox_sig=spec_out.get("inbox_sig"),
                                        live_inbox_sig=live_inbox_sig,
                                        spec_strategic_plan=spec_out.get("strategic_plan"),
                                        live_strategic_plan=live_mem_obs.get("strategic_plan"),
                                    )
                                    if can_val:
                                        _log(
                                            f"Turn {held_turn_num}: {faction_key} speculative Step-1 VALIDATED HIT "
                                            f"(saved {spec_out.get('seconds', 0.0):.2f}s)."
                                        )
                                        turn_kwargs["precomputed_step1"] = {"mode": "hit", "validated_hit": True, **spec_out}
                                        speculation["status"] = "validated_hit"
                                    else:
                                        speculation["reason"] = val_reason
                                        replan_spec = (
                                            _rt_mod.shortlist_buildings(spec_out["briefing"])
                                            if turn_planning == "building_shortlist"
                                            else spec_out["briefing"]
                                        )
                                        replan_live = (
                                            _rt_mod.shortlist_buildings(fp_briefing)
                                            if turn_planning == "building_shortlist"
                                            else fp_briefing
                                        )
                                        if native_construction:
                                            replan_spec = _rt_mod.hand_construction_to_native_ai(replan_spec)
                                            replan_live = _rt_mod.hand_construction_to_native_ai(replan_live)
                                        replan_prompt, major_reset = _rt_mod.build_invalidation_replan_prompt(
                                            replan_spec,
                                            replan_live,
                                        )
                                        if (
                                            not major_reset
                                            and spec_out.get("strategic_plan") == live_mem_obs.get("strategic_plan")
                                            and replan_prompt
                                            and spec_sess is not None
                                            and spec_sess.is_alive
                                            and spec_sess.uses_native_session
                                        ):
                                            _log(
                                                f"Turn {held_turn_num}: {faction_key} speculative plan invalidated ({val_reason}); "
                                                f"running warm delta replan."
                                            )
                                            turn_kwargs["precomputed_step1"] = {
                                                "mode": "replan",
                                                "replan_prompt": replan_prompt,
                                                **spec_out,
                                            }
                                            speculation["status"] = "warm_replan"
                                        else:
                                            speculation["status"] = "discarded"
                                            _log(
                                                f"Turn {held_turn_num}: {faction_key} speculative plan invalidated "
                                                f"(major change: {val_reason}); running fresh Step 1."
                                            )
                                            if spec_sess is not None:
                                                spec_sess.close()
                            except Exception as exc:  # noqa: BLE001
                                speculation.update(status="error", reason=str(exc))
                                _log(f"WARNING: speculative Step 1 unavailable for {faction_key} ({exc}); falling back.")
                            if isinstance(spec_out, dict):
                                speculation["seconds"] = spec_out.get("seconds")
                            if on_audit_fn is not None:
                                audit_turn("speculative_result", **speculation,
                                           prompt=(spec_out or {}).get("initial_prompt"),
                                           plan=(spec_out or {}).get("plan"))
                        else:
                            speculation.update(status="stale", candidate_turn=spec_turn)
                            audit_turn("speculative_result", **speculation)
                            spec_fut.cancel()
                            if spec_fut.done() and not spec_fut.cancelled():
                                try:
                                    stale_out = spec_fut.result(timeout=0.0)
                                    if isinstance(stale_out, dict) and stale_out.get("session") is not None:
                                        stale_out["session"].close()
                                except Exception:  # noqa: BLE001
                                    pass
                    if config.STRATEGIC_PLAN_ASYNC:
                        turn_kwargs["defer_strategic_review"] = True
                    watched_order = list(ai_settings.keys()) if isinstance(ai_settings, dict) else []
                    if len(watched_order) > 1 and faction_key in watched_order and config.STRATEGIC_PLAN_INTERVAL > 0:
                        idx = watched_order.index(faction_key)
                        turn_kwargs["strategic_stagger_offset"] = (
                            idx * config.STRATEGIC_PLAN_INTERVAL
                        ) // len(watched_order)

                    settle_state = {"done": False}

                    def _snapshot_left_held_turn(snap_obj: dict[str, Any] | None) -> bool:
                        return bool(
                            isinstance(snap_obj, dict)
                            and (
                                snap_obj.get("is_player_turn") is True
                                or (
                                    snap_obj.get("active_faction") is not None
                                    and snap_obj.get("active_faction") != faction_key
                                )
                                or (
                                    isinstance(snap_obj.get("turn_number"), int)
                                    and isinstance(held_turn_num, int)
                                    and snap_obj["turn_number"] != held_turn_num
                                )
                            )
                        )

                    def _after_step_settle(step_orders: list[dict[str, Any]], expected: dict[str, Any] | None = None, *, verify_hold: bool = False) -> str | None:
                        nonlocal mid_turn_vm_reset_snap
                        check_cancel()
                        settle_state["done"] = False
                        if post_execute_wait_s > 0:
                            has_combat = any(o.get("type") in ("attack_settlement", "attack_army") for o in step_orders)
                            has_move = any(o.get("type") == "move_army" for o in step_orders)
                            has_stance = any(o.get("type") == "set_stance" for o in step_orders)
                            if probe_fn is not None:
                                expected = None  # a replaced game probe has no characters to read

                            def settle_wait(limit_s: float) -> None:
                                settle.wait_until_settled(
                                    expected, limit_s, sleep_fn=sleep_fn,
                                    read=lambda cqis: settle.read_characters(cqis, command_path=command_path, result_path=result_path),
                                )

                            if has_combat:
                                settle_wait(post_execute_wait_s)
                            elif has_move or has_stance:
                                has_war_or_human = any(
                                    o.get("type") in ("declare_war", "offer_peace")
                                    or (o.get("type") == "propose_deal" and o.get("is_human_target"))
                                    for o in step_orders
                                )
                                settle_wait(post_execute_wait_s if has_war_or_human else min(post_execute_wait_s, 0.85))
                        try:
                            snap_s, _ = _probe(probe_fn, command_path, result_path, timeout_s=10.0, skip_before=True)
                            if verify_hold and (
                                snap_s.get("turn_number") != held_turn_num or snap_s.get("active_faction") != faction_key
                                or snap_s.get("is_player_turn") is not False
                            ):
                                raise RuntimeError("Held faction changed while settling early diplomacy.")
                            snap_c, blocker = _clear_configured_popups(
                                snap_s,
                                auto_diplomacy=auto_diplomacy,
                                auto_battle=auto_battle,
                                probe_fn=probe_fn,
                                respond_diplomacy_fn=respond_diplomacy_fn,
                                command_path=command_path,
                                result_path=result_path,
                                poll_interval_s=poll_interval_s,
                                sleep_fn=sleep_fn,
                                check_cancel=check_cancel,
                            )
                            if blocker and interactive:
                                cleared, clear_snapshot, err_status = _wait_for_interactive_popup_clear(
                                    snap_c,
                                    faction_key=faction_key,
                                    probe_fn=probe_fn,
                                    command_path=command_path,
                                    result_path=result_path,
                                    poll_interval_s=poll_interval_s,
                                    check_running=check_running,
                                    is_running_fn=is_running_fn,
                                    sleep_fn=sleep_fn,
                                    tick_fn=_poll_rpc_offer,
                                    check_cancel=check_cancel,
                                    on_popup=on_popup,
                                )
                                if cleared:
                                    if _recover_mid_turn_vm_reset(clear_snapshot, current_faction=faction_key, rearm_peers=True):
                                        mid_turn_vm_reset_snap = clear_snapshot or {}
                                    if verify_hold and not matches_held_turn(clear_snapshot or {}, faction_key, held_turn_num):
                                        raise RuntimeError("Held faction changed while clearing the early diplomacy popup.")
                                    settle_state["done"] = True
                                    if _snapshot_left_held_turn(clear_snapshot):
                                        mid_turn_vm_reset_snap = clear_snapshot or {}
                                        return "turn_advanced"
                                    return None
                                return err_status or "game_exited"
                            if blocker is None:
                                if _recover_mid_turn_vm_reset(snap_c, current_faction=faction_key, rearm_peers=True):
                                    mid_turn_vm_reset_snap = snap_c or {}
                                if not verify_hold and _snapshot_left_held_turn(snap_c):
                                    mid_turn_vm_reset_snap = snap_c or {}
                                    settle_state["done"] = True
                                    return "turn_advanced"
                            if blocker is None and _is_panel_less_pending_battle(snap_c):
                                # Own attack started an AI-vs-AI battle: stop re-planning this turn (as before),
                                # but the watcher keeps running and releases the hold normally.
                                return "pending_battle_active"
                            if blocker is None:
                                if verify_hold and not matches_held_turn(snap_c, faction_key, held_turn_num):
                                    raise RuntimeError("Could not verify the held faction after early diplomacy.")
                                settle_state["done"] = True
                                if verification_telemetry:
                                    cqis = sorted({
                                        o["cqi"] for o in step_orders
                                        if o.get("type") == "set_stance" and o.get("stance") == "DEFAULT"
                                        and isinstance(o.get("cqi"), int)
                                    })
                                    if cqis:
                                        inspect_cmd = sw_write.build_command(
                                            [{"type": "inspect", "character_cqi": cqi} for cqi in cqis],
                                            turn_phase="immediate", lite_snap=True, skip_before=True,
                                        )
                                        sw_write.write_command(inspect_cmd, command_path)
                                        inspected = sw_write.wait_for_result(
                                            inspect_cmd["command_id"], result_path, timeout_s=8.0,
                                        )
                                        emit(
                                            "step_telemetry", faction_key=faction_key, turn=held_turn_num,
                                            data={
                                                "stance_probe": {
                                                    row["cqi"]: row for a in (inspected.get("actions") or [])
                                                    if isinstance(row := (a.get("return_value") or {}).get("character"), dict)
                                                    and isinstance(row.get("cqi"), int)
                                                },
                                                "probe_turn": (inspected.get("after") or {}).get("turn_number"),
                                                "orders": step_orders,
                                            },
                                        )
                            return blocker
                        except TimeoutError:
                            if verify_hold:
                                raise RuntimeError("Timed out verifying the held faction after early diplomacy.") from None
                            return None

                    if prewarm_sess is None and _can_prewarm_faction(faction_key, early=False):
                        prewarm_sess = prewarm_pool.take(faction_key, wait_s=min(10.0, float(timeout)))
                    with rpc_lock:
                        if isinstance(held_turn_num, int):
                            if court_sessions_turn is not None and court_sessions_turn != held_turn_num and court_sessions:
                                for cs in court_sessions.values():
                                    try:
                                        cs.close()
                                    except Exception:  # noqa: BLE001
                                        pass
                                court_sessions.clear()
                            court_sessions_turn = held_turn_num
                        for ck in profiles:
                            if ck not in court_locks:
                                court_locks[ck] = threading.Lock()
                        turn_kwargs["after_execute_fn"] = _after_step_settle
                        if "preparation_hold" in turn_kwargs:
                            turn_kwargs["after_early_diplomacy_fn"] = lambda orders: _after_step_settle(orders, verify_hold=True)
                        turn_kwargs["active_sessions"] = active_sessions
                        turn_kwargs["turn_contexts"] = turn_contexts
                        turn_kwargs["session_timeout_s"] = session_timeout_s
                        turn_kwargs["derived_cache"] = derived_cache
                        turn_kwargs["court_sessions"] = court_sessions
                        turn_kwargs["court_locks"] = court_locks
                        if prewarm_sess is not None:
                            turn_kwargs["prewarmed_session"] = prewarm_sess
                else:
                    settle_state = {"done": False}
                    with rpc_lock:
                        old_sess = active_sessions.pop(faction_key, None)
                        if old_sess is not None:
                            old_sess.close()
                if chat_dir is not None:
                    turn_kwargs["chat_dir"] = chat_dir
                    turn_kwargs["chat_profiles"] = {key: profile for key, profile in profiles.items() if key != faction_key}
                    turn_kwargs["chat_ai_settings"] = ai_settings
                    turn_kwargs["chat_recipients"] = set(profiles) - {faction_key}
                    if player_faction_key:
                        turn_kwargs["chat_recipients"].add(player_faction_key)
                with rpc_lock:
                    current_turn_faction = faction_key
                try:
                    check_cancel()
                    if run_turn_fn is run_faction_turn:
                        if controlled:
                            turn_kwargs["check_cancel"] = check_cancel
                            turn_kwargs["before_order_write"] = before_order_write
                        if ai_settings_by_faction is not None:
                            turn_kwargs["ai_settings_override"] = faction_ai
                        if emperor_ai_override is not None:
                            turn_kwargs["emperor_ai_override"] = emperor_ai_override
                        turn_kwargs["include_faction_lore"] = include_faction_lore
                        if game_root is not None:
                            turn_kwargs["game_root"] = game_root
                    emit("planning_started", faction_key=faction_key, turn=held_turn_num, **asdict(faction_ai))
                    check_cancel()
                    if run_turn_fn is run_faction_turn:
                        turn_res = run_turn_fn(**turn_kwargs)
                    else:
                        with timing.measure("turn_handler"):
                            turn_res = run_turn_fn(**turn_kwargs)
                finally:
                    with rpc_lock:
                        current_turn_faction = None
                if turn_res.get("model_error"):
                    emit_audit("model_unavailable", faction_key=faction_key, turn=held_turn_num, error=turn_res["model_error"])
                    if native_ai_fallback:
                        _pause_ai(faction_key, held_turn_num, str(turn_res["model_error"]))
                if isinstance(turn_res.get("diplomacy_policy"), dict):
                    with rpc_lock:
                        diplomacy_policies[faction_key] = turn_res["diplomacy_policy"]

                valid_orders = turn_res.get("valid_orders") or []
                rejected_orders = turn_res.get("rejected_orders") or []
                emit(
                    "orders_acknowledged", faction_key=faction_key, turn=turn_res.get("turn", held_turn_num),
                    valid_count=len(valid_orders), rejected_count=len(rejected_orders),
                    acknowledgements=[ack.get("status") for ack in turn_res.get("state_writer_acks") or []],
                    planning=turn_res.get("planning") or [],
                )
                check_cancel()
                treasury_after_cai = turn_res.get("treasury_before")
                cai_treasury_info: dict[str, Any] | None = None
                if isinstance(treasury_turn_start, int) and isinstance(treasury_after_cai, int):
                    cai_spent = max(0, treasury_turn_start - treasury_after_cai)
                    if treasury_turn_start > 0:
                        native_spend[faction_key] = [*native_spend.get(faction_key, []), cai_spent / treasury_turn_start][-3:]
                    cai_treasury_info = {
                        "turn_start": treasury_turn_start,
                        "after_cai": treasury_after_cai,
                        "spent": cai_spent,
                        "delta": treasury_after_cai - treasury_turn_start,
                    }
                    _log(
                        f"Turn {turn_res.get('turn')} native CAI treasury: "
                        f"{treasury_turn_start} -> {treasury_after_cai} (spent={cai_spent})"
                    )

                _log(
                    f"Turn {turn_res.get('turn')}: {turn_res.get('thought_summary') or ''} "
                    f"(valid={len(valid_orders)}, rejected={len(rejected_orders)}, "
                    f"steps={turn_res.get('steps_executed', 1)}, "
                    f"session={turn_res.get('session_kind') or 'single'}, "
                    f"triggers={turn_res.get('followup_triggers') or []})"
                )

                popup_after: str | None = None
                interactive_exited = False
                already_settled = (run_turn_fn is run_faction_turn) and settle_state["done"]
                with timing.measure("final_settle_and_popups"):
                    if not already_settled:
                        if post_execute_wait_s > 0 and any(o.get("type") in ASYNC_ORDER_TYPES for o in valid_orders):
                            sleep_fn(post_execute_wait_s)
                        try:
                            post_snap, _ = _probe(probe_fn, command_path, result_path, timeout_s=10.0)
                            post_snap_c, popup_after = _clear_configured_popups(
                                post_snap,
                                auto_diplomacy=auto_diplomacy,
                                auto_battle=auto_battle,
                                probe_fn=probe_fn,
                                respond_diplomacy_fn=respond_diplomacy_fn,
                                command_path=command_path,
                                result_path=result_path,
                                poll_interval_s=poll_interval_s,
                                sleep_fn=sleep_fn,
                                check_cancel=check_cancel,
                            )
                            if popup_after and interactive:
                                cleared, post_clear_snap, err_status = _wait_for_interactive_popup_clear(
                                    post_snap_c,
                                    faction_key=faction_key,
                                    probe_fn=probe_fn,
                                    command_path=command_path,
                                    result_path=result_path,
                                    poll_interval_s=poll_interval_s,
                                    check_running=check_running,
                                    is_running_fn=is_running_fn,
                                    sleep_fn=sleep_fn,
                                    tick_fn=_poll_rpc_offer,
                                    check_cancel=check_cancel,
                                    on_popup=on_popup,
                                )
                                if cleared:
                                    popup_after = None
                                    if _recover_mid_turn_vm_reset(post_clear_snap, current_faction=faction_key, rearm_peers=True):
                                        mid_turn_vm_reset_snap = post_clear_snap or {}
                                    elif isinstance(post_clear_snap, dict) and (
                                        post_clear_snap.get("is_player_turn") is True
                                        or (
                                            post_clear_snap.get("active_faction") is not None
                                            and post_clear_snap.get("active_faction") != faction_key
                                        )
                                        or (
                                            isinstance(post_clear_snap.get("turn_number"), int)
                                            and isinstance(held_turn_num, int)
                                            and post_clear_snap["turn_number"] != held_turn_num
                                        )
                                    ):
                                        mid_turn_vm_reset_snap = post_clear_snap
                                elif err_status == "game_exited":
                                    interactive_exited = True
                            elif not popup_after:
                                if _recover_mid_turn_vm_reset(post_snap_c, current_faction=faction_key, rearm_peers=True):
                                    mid_turn_vm_reset_snap = post_snap_c or {}
                                elif isinstance(post_snap_c, dict) and (
                                    post_snap_c.get("is_player_turn") is True
                                    or (
                                        post_snap_c.get("active_faction") is not None
                                        and post_snap_c.get("active_faction") != faction_key
                                    )
                                    or (
                                        isinstance(post_snap_c.get("turn_number"), int)
                                        and isinstance(held_turn_num, int)
                                        and post_snap_c["turn_number"] != held_turn_num
                                    )
                                ):
                                    mid_turn_vm_reset_snap = post_snap_c
                        except TimeoutError:
                            pass

                if isinstance(turn_res.get("turn"), int):
                    next_min_turn = int(turn_res["turn"]) + 1
                elif isinstance(held_turn_num, int):
                    next_min_turn = held_turn_num + 1
                min_turns[faction_key] = next_min_turn

                check_cancel()
                rearm_needed_now = (
                    use_bundle_pipeline
                    and not popup_after
                    and not interactive_exited
                    and faction_key not in ai_paused
                    and isinstance(next_min_turn, int)
                    and (target_turns is None or len(handled_turns) + 1 < target_turns)
                )
                turn_already_advanced = bool(
                    isinstance(mid_turn_vm_reset_snap, dict)
                    and (
                        mid_turn_vm_reset_snap.get("is_player_turn") is True
                        or (
                            mid_turn_vm_reset_snap.get("active_faction") is not None
                            and mid_turn_vm_reset_snap.get("active_faction") != faction_key
                        )
                        or (
                            isinstance(mid_turn_vm_reset_snap.get("turn_number"), int)
                            and isinstance(held_turn_num, int)
                            and mid_turn_vm_reset_snap["turn_number"] != held_turn_num
                        )
                    )
                )
                with timing.measure("turn_release_and_rearm"):
                    if rearm_needed_now and (not check_running or is_running_fn()):
                        next_hold_cmd = build_hold_command(
                            faction_key,
                            min_turn=next_min_turn,
                            lite_snap=True,
                            skip_before=True,
                            prepare_briefing=start_briefing,
                        )
                        next_peer_list = (
                            [p for p in focus_factions_list if p != faction_key and p not in ai_paused]
                            if spec_pool is not None
                            else []
                        )
                        next_prep_cfg: dict[str, Any] = {"focus_factions": focus_factions_list}
                        if next_peer_list:
                            next_prep_cfg["peer_factions"] = next_peer_list
                        next_prep_cmd = sw_write.build_command(
                            [{"type": "version"}],
                            command_id=sw_write.make_command_id("watch_prep"),
                            turn_phase="FactionAboutToEndTurn",
                            faction_key=faction_key,
                            min_turn=next_min_turn,
                            lite_snap=True,
                            skip_before=True,
                            prepare_briefing=next_prep_cfg,
                        )
                        rel_actions: list[dict[str, Any]] = [
                            {"type": "enable_movement_for_faction", "faction_key": faction_key},
                            {"type": "disable_end_turn", "disable": False},
                        ]
                        if not turn_already_advanced:
                            rel_actions.append({"type": "force_end_turn", "force": True})
                        rel_cmd = sw_write.build_command(
                            rel_actions,
                            command_id=sw_write.make_command_id("watch_release"),
                            turn_phase="immediate",
                            faction_key=faction_key,
                            lite_snap=True,
                            skip_before=True,
                        )
                        bundle = sw_write.build_command_bundle(
                            [next_hold_cmd, next_prep_cmd, rel_cmd],
                            lite_snap=True,
                        )
                        if controlled:
                            sw_write.write_command(
                                bundle, command_path,
                                before_publish=lambda: register_hold(
                                    faction_key, next_hold_cmd["command_id"], next_prep_cmd["command_id"],
                                ),
                            )
                        else:
                            sw_write.write_command(bundle, command_path)
                        rel_res = sw_write.wait_for_result(bundle["command_id"], result_path, timeout_s=10.0)
                        if rel_res.get("status") == "executed":
                            pending[faction_key] = next_hold_cmd["command_id"]
                            prep_pending[faction_key] = next_prep_cmd["command_id"]
                            emit("hold_armed", faction_key=faction_key, turn=next_min_turn, command_id=pending[faction_key])
                            _log(
                                f"Armed FactionTurnStart hold for {faction_key} "
                                f"(min_turn={next_min_turn}, id={pending[faction_key]})."
                            )
                        else:
                            # If the bundle partially executed (e.g. hold/prep queued before release failed),
                            # track those command IDs so shutdown cleanup clears them cleanly.
                            sub_results = rel_res.get("results") if isinstance(rel_res.get("results"), list) else []
                            queued_ids = {
                                r.get("command_id") for r in sub_results
                                if isinstance(r, dict) and r.get("status") in ("queued", "executed")
                            }
                            if next_hold_cmd["command_id"] in queued_ids or read_command_result(next_hold_cmd["command_id"], result_path) is not None:
                                pending[faction_key] = next_hold_cmd["command_id"]
                                if controlled:
                                    owned_holds[next_hold_cmd["command_id"]] = faction_key
                            if next_prep_cmd["command_id"] in queued_ids or read_command_result(next_prep_cmd["command_id"], result_path) is not None:
                                prep_pending[faction_key] = next_prep_cmd["command_id"]
                                if controlled:
                                    owned_pending.add(next_prep_cmd["command_id"])
                            rel_res = {"status": "release_error", "bundle": rel_res}
                    else:
                        rel_res = release_fn(
                            faction_key,
                            unlock_faction=True,
                            unpause_end_turn=True,
                            force_end_turn=not turn_already_advanced,
                            command_path=command_path,
                            result_path=result_path,
                            check_running=check_running,
                            is_running_fn=is_running_fn,
                        )
                note_release(rel_res or {}, faction_key=faction_key, turn=held_turn_num)
                if (rel_res or {}).get("status") == "release_error" or (
                    controlled and not _release_confirmed(rel_res or {})
                ):
                    # A lost acknowledgement can mean the engine already advanced.
                    try:
                        release_snap, _ = _probe(probe_fn, command_path, result_path, timeout_s=5.0)
                    except TimeoutError:
                        if not controlled:
                            hold_active = False
                        raise RuntimeError(f"Could not confirm release of {faction_key}: {rel_res}") from None
                    hold_active = (
                        release_snap.get("is_player_turn") is False
                        and release_snap.get("active_faction") == faction_key
                    )
                    raise RuntimeError(f"Could not confirm release of {faction_key}: {rel_res}")
                released_at = time.monotonic()
                hold_active = False
                cleanup_held_faction = None
                cleanup_held_turn = None
                if active_hold_id is not None:
                    owned_holds.pop(active_hold_id, None)
                owned_pending.difference_update(
                    cmd_id for cmd_id in list(owned_pending)
                    if read_command_result(cmd_id, result_path) is not None
                )

                post_write_fn = turn_res.get("post_write_fn")
                if callable(post_write_fn):
                    post_write_fn()
                    mem_saved_val = True
                else:
                    mem_saved_val = turn_res.get("memory_saved")

                turn_report = {
                        "turn": turn_res.get("turn"),
                        "faction_key": faction_key,
                        "imperial_mode": turn_res.get("imperial_mode"),
                        "construction": turn_res.get("construction"),
                        **asdict(faction_ai),
                        "thought_summary": turn_res.get("thought_summary"),
                        "valid_orders": valid_orders,
                        "rejected_orders": rejected_orders,
                        "build_retry_attempted": bool(turn_res.get("build_retry_attempted")),
                        "steps_executed": turn_res.get("steps_executed", 1),
                        "step_limit_reached": turn_res.get("step_limit_reached", False),
                        "followup_triggers_at_limit": turn_res.get("followup_triggers_at_limit") or [],
                        "combat_updates": turn_res.get("combat_updates") or [],
                        "session_kind": turn_res.get("session_kind"),
                        **({"ai_build": turn_res["ai_build"]} if turn_res.get("ai_build") else {}),
                        "followup_triggers": turn_res.get("followup_triggers") or [],
                        "model_error": turn_res.get("model_error"),
                        "native_cai_treasury": cai_treasury_info,
                        "muster_guard_audit": (prepared_data or {}).get("muster_guard_audit"),
                        "state_writer_acks": turn_res.get("state_writer_acks"),
                        "memory_saved": mem_saved_val,
                        "release_status": (rel_res or {}).get("status"),
                        "hold_command_id": active_hold_id,
                        "speculative": speculation,
                        "popup_after_orders": popup_after,
                        "held_seconds": released_at - held_since,
                        "timing": timing.spans,
                        "speculative_hit": any(
                            isinstance(p, dict) and p.get("speculative_hit")
                            for p in (turn_res.get("planning") or [])
                        ),
                        "planning": turn_res.get("planning") or [],
                        "diplomatic_messages": turn_res.get("diplomatic_messages") or [],
                    }
                handled_turns.append(turn_report)
                timing_reported = True

                emit_audit("turn_finished", faction_key=faction_key, turn=held_turn_num,
                           hold_command_id=active_hold_id, release_status=turn_report["release_status"],
                           popup=popup_after, held_seconds=turn_report["held_seconds"],
                           memory_saved=mem_saved_val, steps_executed=turn_report["steps_executed"],
                           remaining_triggers=turn_report["followup_triggers_at_limit"],
                           speculative=speculation)

                if on_turn_fn is not None:
                    on_turn_fn(turn_report)

                if (
                    run_turn_fn is run_faction_turn
                    and config.STRATEGIC_PLAN_ASYNC
                    and not (stop_event is not None and stop_event.is_set())
                    and not (pause_event is not None and pause_event.is_set())
                    and not popup_after
                    and not interactive_exited
                    and not turn_res.get("model_error")
                ):
                    upd_mem = turn_res.get("updated_memory")
                    done_turn = turn_res.get("turn")
                    ctx = turn_contexts.get(faction_key)
                    if isinstance(upd_mem, dict) and isinstance(done_turn, int) and isinstance(ctx, dict):
                        stagger_off = int(turn_kwargs.get("strategic_stagger_offset") or 0)
                        deferred_meta = (
                            turn_res.get("strategic_review")
                            if isinstance(turn_res.get("strategic_review"), dict)
                            and turn_res["strategic_review"].get("status") == "deferred"
                            else None
                        )
                        next_due, next_trig = should_run_strategic_review(
                            upd_mem,
                            done_turn + 1,
                            stagger_offset=stagger_off,
                            execute=True,
                        )
                        if deferred_meta or next_due:
                            cur_worker = inflight_strategic.get(faction_key)
                            if cur_worker is None or not cur_worker.is_alive():
                                target_turn = int(deferred_meta.get("turn") or done_turn) if deferred_meta else (done_turn + 1)
                                target_trig = str((deferred_meta or {}).get("trigger") or next_trig or "periodic")
                                strat_ai = _resolve_ai_override(
                                    faction_ai,
                                    model_override=config.STRATEGIC_MODEL,
                                    thinking_override=config.STRATEGIC_THINKING,
                                )
                                mem_snap = json.loads(json.dumps(upd_mem))
                                brief_snap = ctx["briefing"]
                                if native_construction and isinstance(brief_snap, dict):
                                    brief_snap = _rt_mod.hand_construction_to_native_ai(brief_snap)
                                state_snap = ctx.get("state")
                                tmap_snap = ctx.get("terrain_map")
                                pers_txt = _rt_mod._load_personality_text(
                                    prompt_file,
                                    faction_key,
                                    include_faction_lore=include_faction_lore,
                                    game_root=game_root,
                                    campaign_folder=str(brief_snap.get("campaign_name") or "main_attila"),
                                )
                                strat_timeout = max(float(timeout), config.STRATEGIC_TIMEOUT_S)
                                ep_snap = reload_epoch["val"]
                                fk_cap = faction_key

                                def _bg_strategic(
                                    faction=fk_cap, review_turn=target_turn, trigger=target_trig,
                                    ai=strat_ai, personality=pers_txt, memory=mem_snap, briefing=brief_snap,
                                    state_ctx=state_snap, tmap_ctx=tmap_snap,
                                    deadline=strat_timeout, epoch=ep_snap,
                                ) -> None:
                                    review_timing = TurnTiming()
                                    review_status = "failed"
                                    call_info: dict[str, Any] = {}
                                    try:
                                        with review_timing.measure("background_strategist_call"), ollama_client.background_calls():
                                            sout = plan_strategic_review(
                                                agent=ai.agent,
                                                personality_prompt=personality,
                                                memory=memory,
                                                briefing=briefing,
                                                model=ai.model,
                                                thinking=ai.thinking,
                                                timeout=deadline,
                                                trigger_reason=trigger,
                                                state=state_ctx,
                                                terrain_map=tmap_ctx,
                                            )
                                        call_info = sout.get("call_info") or {}
                                        emit_audit("strategic_review", faction_key=faction, turn=review_turn, trigger=trigger,
                                                   system_prompt=sout.get("system_prompt"), prompt=sout["prompt"],
                                                   plan=sout["plan"], call_info=call_info, **asdict(ai))
                                        proposal = bind_strategic_plan(sout["plan"], memory, briefing)
                                        review_status = "completed"
                                    except Exception as exc:  # noqa: BLE001
                                        _log(f"Background strategic review skipped cleanly for {faction}: {exc}")
                                        return
                                    finally:
                                        emit(
                                            "background_strategy_timing", faction_key=faction, turn=review_turn,
                                            status=review_status, trigger=trigger, timing=review_timing.spans, **asdict(ai), **call_info,
                                        )
                                    with strat_lock:
                                        if reload_epoch["val"] == epoch:
                                            ready_strategic[faction] = (review_turn, trigger, proposal)

                                worker = threading.Thread(
                                    target=_bg_strategic,
                                    name=f"watch_strat_{faction_key}",
                                    daemon=True,
                                )
                                inflight_strategic[faction_key] = worker
                                worker.start()

                if interactive_exited:
                    final_status = "game_exited"
                    final_reason = "Attila.exe closed while waiting for interactive popup"
                    _log("Attila.exe closed while waiting for popup after orders; stopping cleanly.")
                    break

                if popup_after:
                    final_status = "stopped_on_popup"
                    final_reason = popup_after
                    _log(f"Blocking popup active after orders ({popup_after}); released hold and stopping cleanly.")
                    break

            except _WatchInterrupted as exc:
                final_status = str(exc)
                final_reason = "Launcher requested cleanup" if final_status != "game_exited" else "Attila.exe exited"
                break
            except KeyboardInterrupt:
                final_status = "interrupted_by_user"
                final_reason = "KeyboardInterrupt"
                _log("Interrupted by user (Ctrl+C); cleaning up and releasing game state...")
                break

            except Exception as exc:  # noqa: BLE001
                _log(f"Error handling {faction_key} turn {held_turn_num}: {exc}")
                skip_turn = native_ai_fallback and hold_active and isinstance(exc, (ModelUnavailableError, StateReadTimeout))
                if not skip_turn:
                    emit("error", faction_key=faction_key, turn=held_turn_num, error=str(exc))
                elif isinstance(exc, StateReadTimeout):
                    emit("turn_skipped", faction_key=faction_key, turn=held_turn_num, reason=str(exc))
                if timing is not None:
                    audit_turn("turn_error", error=str(exc))
                native_bridge_failed = isinstance(exc, sw_write.NativeBridgeError)
                if skip_turn and isinstance(exc, ModelUnavailableError):
                    _pause_ai(faction_key, held_turn_num, str(exc))
                if (
                    (continue_on_error or skip_turn) and not native_bridge_failed
                    and (not multi or armed_cmd_id is not None or hold_active)
                    and (not check_running or is_running_fn())
                ):
                    if isinstance(held_turn_num, int):
                        next_min_turn = held_turn_num + 1
                        min_turns[faction_key] = next_min_turn
                    error_report = {"turn": held_turn_num, "faction_key": faction_key, "status": "error", "error": str(exc)}
                    handled_turns.append(error_report)
                    if on_turn_fn is not None:
                        on_turn_fn(error_report)
                    continue
                final_status = "error"
                final_reason = str(exc)
                break

            finally:
                if timing is not None and not timing_reported:
                    status = final_status if final_status != "completed" else "incomplete"
                    audit_turn("turn_interrupted", status=status)
                    emit(
                        "turn_timing", turn=held_turn_num, faction_key=faction_key,
                        status=status, timing=timing.spans, hold_command_id=active_hold_id,
                        speculative=speculation,
                    )
                for early_sess in (prewarm_sess, draft_sess):
                    if early_sess is None:
                        continue
                    with rpc_lock:
                        kept_open = active_sessions.get(faction_key) is early_sess
                    if not kept_open:
                        try:
                            early_sess.close()
                        except Exception:  # noqa: BLE001
                            pass
                # Cancel the whole queue before advancing any held turn on shutdown.
                if controlled and release_fn is release_faction_turn and final_status != "completed":
                    if hold_active:
                        cleanup_held_faction, cleanup_held_turn = faction_key, held_turn_num
                    armed_cmd_id = None
                    hold_active = False
                # Close any tiny race where hold_cmd fired just as Ctrl+C/error occurred.
                if armed_cmd_id is not None:
                    done_res = read_command_result(armed_cmd_id, result_path)
                    if done_res is not None and done_res.get("status") == "executed":
                        hold_active = True
                        armed_cmd_id = None
                    elif not check_running or is_running_fn():
                        try:
                            cur_snap, _ = _probe(probe_fn, command_path, result_path, timeout_s=5.0)
                            if cur_snap.get("is_player_turn") is False and cur_snap.get("active_faction") == faction_key:
                                hold_active = True
                                armed_cmd_id = None
                        except Exception:  # noqa: BLE001
                            pass

                if armed_cmd_id is not None or hold_active:
                    clear_ids_extra = [armed_cmd_id] if armed_cmd_id is not None else []
                    stray_prep = prep_pending.pop(faction_key, None)
                    if stray_prep:
                        clear_ids_extra.append(stray_prep)
                    _log(
                        f"Fail-safe cleanup: clear_pending={armed_cmd_id}, "
                        f"unlock={faction_key}, disable_end_turn=false, force_end_turn={hold_active}"
                    )
                    release_result = release_fn(
                        faction_key,
                        clear_command_id=armed_cmd_id,
                        unlock_faction=True,
                        unpause_end_turn=True,
                        force_end_turn=hold_active and not native_bridge_failed,
                        command_path=command_path,
                        result_path=result_path,
                        check_running=check_running,
                        is_running_fn=is_running_fn,
                    )
                    note_release(release_result, faction_key=faction_key, turn=held_turn_num)
                    if _release_confirmed(release_result):
                        cleanup_held_faction = cleanup_held_turn = None
                        owned_holds.pop(str(active_hold_id), None)
                    elif controlled:
                        raise RuntimeError(f"Could not confirm release of {faction_key}: {release_result}")
                    if len(clear_ids_extra) > (1 if armed_cmd_id is not None else 0):
                        try:
                            c_extra = sw_write.build_command(
                                [{"type": "clear_pending", "target_command_id": stray_prep}],
                                turn_phase="immediate",
                                lite_snap=True,
                                skip_before=True,
                            )
                            sw_write.write_command(c_extra, command_path)
                        except Exception:  # noqa: BLE001
                            pass

    except _WatchInterrupted as exc:
        final_status = str(exc)
        final_reason = "Launcher requested cleanup" if final_status != "game_exited" else "Attila.exe exited"
    except KeyboardInterrupt:
        final_status = "interrupted_by_user"
        final_reason = "KeyboardInterrupt"
    except Exception as exc:
        final_status = "error"
        final_reason = str(exc)
        emit("error", error=final_reason)
        if not controlled:
            raise
    finally:
        # Stop the diplomacy RPC pipe/thread FIRST so if Attila's main thread is blocked inside
        # Hook_CAI_RespondToNeg waiting for a reply, it unblocks immediately before restore_native_diplomacy().
        rpc_stop.set()
        if rpc_pipe_server is not None:
            try:
                rpc_pipe_server.stop()
            except Exception as exc:  # noqa: BLE001
                emit("error", error=f"Could not stop the diplomacy server: {exc}")
        if rpc_thread is not None:
            rpc_thread.join(timeout=2.0)

        game_running = not check_running or is_running_fn()
        if diplomacy_attempted and game_running:
            try:
                restored = restore_native_diplomacy(list(profiles), command_path=command_path, result_path=result_path)
                if not _release_confirmed(restored):
                    raise RuntimeError(f"Diplomacy reset returned {restored.get('status')}")
                if release_status == "not_needed":
                    release_status = "released"
            except Exception as exc:  # noqa: BLE001
                release_status = "unconfirmed"
                recovery["diplomacy_factions"] = list(profiles)
                _log(f"WARNING: could not restore native diplomacy: {exc}")
                emit("error", error=f"Could not restore native diplomacy: {exc}")
        if not game_running:
            release_status = "game_exited"
        elif controlled and release_fn is release_faction_turn:
            extra_ids = set(prep_pending.values())
            if final_status != "completed" or owned_holds:
                extra_ids.update(owned_pending)
            turn_recovery = {
                "hold_commands": dict(owned_holds),
                "pending_commands": sorted(extra_ids),
                "held_faction": cleanup_held_faction,
                "held_turn": cleanup_held_turn,
                "advance_held_turn": not native_bridge_failed,
            }
            if owned_holds or extra_ids or cleanup_held_faction:
                try:
                    released = recover_faction_turns(
                        **turn_recovery, command_path=command_path, result_path=result_path,
                        is_running_fn=is_running_fn if check_running else lambda: True,
                    )
                    note_release(released, faction_key=cleanup_held_faction, turn=cleanup_held_turn)
                    if _release_confirmed(released):
                        if not recovery:
                            release_status = "released"
                    elif released.get("status") != "game_exited":
                        recovery.update(turn_recovery)
                except Exception as exc:  # noqa: BLE001
                    release_status = "unconfirmed"
                    recovery.update(turn_recovery)
                    emit("error", error=f"Could not confirm control recovery: {exc}")
        else:
            if (pending or prep_pending) and (not check_running or is_running_fn()):
                # Cancel the whole queue before releasing any hold that won the race
                # with shutdown. Releasing first could let the next queued hold fire.
                try:
                    clear_ids = list(pending.values()) + list(prep_pending.values())
                    clear = sw_write.build_command([
                        {"type": "clear_pending", "target_command_id": command_id}
                        for command_id in clear_ids
                    ], turn_phase="immediate")
                    sw_write.write_command(clear, command_path)
                    cleared = sw_write.wait_for_result(clear["command_id"], result_path, timeout_s=10.0)
                    before_clear = cleared.get("before") or {}
                    active = before_clear.get("active_faction")
                    active_result = read_command_result(pending[active], result_path) if active in pending else None
                    note_release(cleared)
                    if (
                        not native_bridge_failed and before_clear.get("is_player_turn") is False
                        and (active_result or {}).get("status") == "executed"
                    ):
                        released = release_fn(active, force_end_turn=True, command_path=command_path, result_path=result_path,
                                   check_running=check_running, is_running_fn=is_running_fn)
                        note_release(released, faction_key=active)
                except Exception as exc:  # noqa: BLE001
                    release_status = "unconfirmed"
                    _log(f"WARNING: could not cancel pending faction holds: {exc}")

        _cancel_speculative()
        prewarm_pool.shutdown()
        if spec_pool is not None:
            spec_pool.shutdown(wait=False)
        if check_pool is not None:
            check_pool.shutdown(wait=False)
        for worker in inflight_strategic.values():
            worker.join(timeout=1.0)
        if not controlled:
            for key, ctx in turn_contexts.items():
                proposal = _take_ready_strategic(key, ctx.get("turn"))
                if proposal is None or key not in profiles:
                    continue
                _, path = profiles[key]
                try:
                    mem_obj = load_memory(path, key)
                    apply_ready_strategic_plan(mem_obj, proposal, ctx["briefing"])
                    save_memory(path, mem_obj)
                except Exception as exc:  # noqa: BLE001
                    _log(f"WARNING: failed saving background strategic plan for {key}: {exc}")
        for sess in active_sessions.values():
            try:
                sess.close()
            except Exception:  # noqa: BLE001
                pass
        active_sessions.clear()
        for cs in court_sessions.values():
            try:
                cs.close()
            except Exception:  # noqa: BLE001
                pass
        court_sessions.clear()
        if chat_proc is not None and chat_proc.poll() is None:
            try:
                chat_proc.terminate()
            except OSError:
                pass

        if not dry_run and use_bundle_pipeline:
            sw_write.enable_serialized_writes(prev_serial_writes[0], ack_timeout_s=prev_serial_writes[1])

        config.LLM_CONTROLLED_FACTIONS = frozenset()
        config.reset_hostile_staging_ring()

        emit("stopped", status=final_status, reason=final_reason, release_status=release_status, recovery=recovery)

    return {
        "status": final_status,
        "reason": final_reason,
        "release_status": release_status,
        "recovery": recovery,
        **asdict(primary_ai),
        "faction_key": primary_faction,
        "memory_file": str(primary_memory),
        **({"faction_keys": list(profiles)} if multi else {}),
        "turns_handled": len(handled_turns),
        "turns": handled_turns,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Watch Attila turns and run faction_ai automatically.")
    parser.add_argument("--agent", choices=config.AGENTS, help="Default AI CLI for factions without an assignment.")
    parser.add_argument("--model", help="Default model for factions without an assignment.")
    parser.add_argument("--thinking", help="Default reasoning effort for factions without an assignment.")
    parser.add_argument("--faction", default=config.FACTION_KEY, help="AI-controlled faction key.")
    parser.add_argument("--also-watch", action="append", default=[], metavar="FACTION",
                        help="Watch an additional faction using its personality in config.FACTION_PROMPTS.")
    parser.add_argument("--player-faction", default=config.PLAYER_FACTION_KEY, help="Human player faction key.")
    parser.add_argument("--prompt-file", type=Path, help="Override the primary faction's personality prompt.")
    parser.add_argument("--memory-file", type=Path, default=None, help="Override memory JSON path.")
    parser.add_argument("--memory-dir", type=Path, help="Use a separate directory of faction memories for this campaign.")
    parser.add_argument("--chat-dir", type=Path, help="Enable campaign diplomacy chat for the watched factions.")
    parser.add_argument("--chat-console", action="store_true", help="Pop open an interactive chat console window when --chat-dir is set.")
    parser.add_argument("--state-file", type=Path, default=DEFAULT_STATE_FILE, help="Path to state_reader/state.json.")
    parser.add_argument("--once", action="store_true", help="Handle a single AI turn and exit (same as --max-turns 1).")
    parser.add_argument("--max-turns", type=int, default=None, help="Maximum number of AI turns to handle before exiting.")
    parser.add_argument("--max-steps", type=int, default=config.MAX_TURN_STEPS,
                        help="Maximum planning calls per faction turn.")
    parser.add_argument("--dry-run", action="store_true", help="Validate config and print planned hold command without touching Attila.")
    parser.add_argument("--debug-reasons", action="store_true", default=config.DEBUG_ORDER_REASONS, help="Include per-order 'reason' fields in prompt schema.")
    parser.add_argument(
        "--imperial-mode",
        choices=("auto", "full", "hybrid", "council"),
        default=None,
        help="Override mega-empire scaling mode (default uses config.IMPERIAL_MODE).",
    )
    parser.add_argument(
        "--construction",
        choices=config.CONSTRUCTION_MODES,
        default=config.CONSTRUCTION_MODE,
        help="Who builds in LLM factions' cities: llm (default) or native (Attila's own AI; the LLM skips construction).",
    )
    parser.add_argument("--timeout", type=float, default=config.TIMEOUT_S, help="AI CLI timeout in seconds.")
    parser.add_argument("--poll-interval", type=float, default=0.5, help="Seconds between turn-trigger polls.")
    parser.add_argument("--post-execute-wait", type=float, default=2.0, help="Seconds to let async army/diplomacy orders settle before releasing.")
    parser.add_argument("--continue-on-error", action="store_true", help="Release turn cleanly and keep watching if an AI turn fails.")
    parser.add_argument("--native-ai-fallback", action="store_true", help="While an AI app is unavailable (e.g. usage limit), let Attila's own AI play its factions.")
    parser.add_argument("--allow-native-diplomacy", action="store_true", help="Do not lock native CAI diplomacy via force_diplomacy.")
    parser.add_argument(
        "--auto-diplomacy",
        nargs="?",
        const="accept",
        choices=("accept", "decline"),
        default=None,
        help="Automatically respond to diplomacy popups (diplomacy_dropdown / ally_attacked; defaults to 'accept' if value omitted).",
    )
    parser.add_argument(
        "--auto-battle",
        choices=("autoresolve", "retreat"),
        default=None,
        help="Automatically respond to human battle popups (popup_pre_battle / popup_battle_results) after AI assault orders.",
    )
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="Pause cleanly when battle/diplomacy popups appear so the human player can resolve them, then resume automatically.",
    )
    parser.add_argument("--no-process-check", action="store_true", help="Skip Attila.exe tasklist check.")
    args = parser.parse_args(argv)

    try:
        if args.memory_file is not None and args.memory_dir is not None:
            raise ValueError("Choose --memory-file or --memory-dir")
        if len(set(args.also_watch)) != len(args.also_watch):
            raise ValueError("Each additional faction can only be specified once")
        prompt_file = args.prompt_file or config.default_prompt_path(args.faction)
        additional = {
            key: (
                config.default_prompt_path(key),
                args.memory_dir / f"{key}.json" if args.memory_dir else default_memory_path(key),
            )
            for key in args.also_watch
        }
        out = watch_turns(
            **asdict(config.cli_ai_defaults(args.agent, args.model, args.thinking)),
            faction_key=args.faction,
            player_faction_key=args.player_faction,
            timeout=args.timeout,
            state_file=args.state_file,
            prompt_file=prompt_file,
            memory_file=(args.memory_dir / f"{args.faction}.json" if args.memory_dir else args.memory_file),
            additional_factions=additional,
            chat_dir=args.chat_dir,
            chat_console=args.chat_console,
            max_turns=args.max_turns,
            max_steps=args.max_steps,
            once=args.once,
            dry_run=args.dry_run,
            poll_interval_s=args.poll_interval,
            post_execute_wait_s=args.post_execute_wait,
            continue_on_error=args.continue_on_error,
            native_ai_fallback=args.native_ai_fallback,
            lock_native_diplomacy=not args.allow_native_diplomacy,
            auto_diplomacy=args.auto_diplomacy,
            auto_battle=args.auto_battle,
            interactive=args.interactive,
            debug_reasons=args.debug_reasons,
            imperial_mode=args.imperial_mode,
            native_construction=args.construction == "native",
            check_running=not args.no_process_check,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(out, indent=2, ensure_ascii=False))
    status = out.get("status")
    if status in ("completed", "dry_run", "interrupted_by_user", "game_exited", "stopped_on_popup"):
        return 0
    if status == "not_running":
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
