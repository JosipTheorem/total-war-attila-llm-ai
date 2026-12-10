"""Safely trigger End Turn and verify transition to the next player turn."""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable

_HERE_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_HERE_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_HERE_REPO_ROOT))
import app_paths  # noqa: E402

app_paths.ensure_runtime_sys_paths()

REPO_ROOT = app_paths.bundle_root()
STATE_READER_DIR = app_paths.state_reader_dir()
STATE_WRITER_DIR = app_paths.state_writer_dir()
START_GAME_DIR = REPO_ROOT / "game_controler" / "start_game_continue"

import write as sw_write  # noqa: E402
from launch_continue import (  # noqa: E402
    is_attila_running,
    read_campaign_state,
    summarize_campaign_state,
)


DIPLOMACY_POPUP_IDS = frozenset({"diplomacy_dropdown", "ally_attacked"})


def _is_only_end_turn_warning(blocking: list[dict[str, Any]]) -> bool:
    return len(blocking) == 1 and blocking[0].get("id") == "end_turn_warning"


def _is_only_diplomacy_popup(snap: dict[str, Any]) -> bool:
    pb = snap.get("pending_battle") or {}
    if isinstance(pb, dict) and pb.get("is_active") is True:
        return False
    blocking = snap.get("blocking_ui") or []
    ids = {b.get("id") for b in blocking if b.get("id")}
    return bool(ids) and ids <= DIPLOMACY_POPUP_IDS


def _is_transient_diplomacy_dropdown(snap: dict[str, Any]) -> bool:
    """True when diplomacy_dropdown is visible only as a closing animation or probe flash."""
    blocking = snap.get("blocking_ui") or []
    if len(blocking) != 1 or blocking[0].get("id") != "diplomacy_dropdown":
        return False
    children = blocking[0].get("children") or []
    if not children:
        return False
    by_id = {c.get("id"): c for c in children if isinstance(c, dict)}
    panel_ids = ("offers_panel", "faction_panel", "subpanel_group")
    if not any(pid in by_id for pid in panel_ids):
        return False
    return all(not bool((by_id.get(pid) or {}).get("visible")) for pid in panel_ids if pid in by_id)


def _hwnd_is_attila_exe(hwnd: int) -> bool:
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value or int(pid.value) == os.getpid():
            return False
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid.value))
        if not handle:
            return False
        try:
            buf = ctypes.create_unicode_buffer(512)
            size = wt.DWORD(512)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return Path(buf.value).name.lower() == "attila.exe"
        finally:
            kernel32.CloseHandle(handle)
    except Exception:  # noqa: BLE001
        return False
    return False


def _find_attila_hwnd() -> int | None:
    if sys.platform != "win32":
        return None
    user32 = ctypes.windll.user32
    exact: list[int] = []
    fallback: list[int] = []
    enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)

    def _cb(hwnd: int, _lparam: int) -> bool:
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value.strip().lower()
                if title.startswith(("attila llm ai", "attila smart ai")):
                    return True
                if title == "total war: attila" and _hwnd_is_attila_exe(hwnd):
                    exact.append(hwnd)
                    return False
                if _hwnd_is_attila_exe(hwnd):
                    cr = wt.RECT()
                    if user32.GetClientRect(hwnd, ctypes.byref(cr)) and cr.right >= 640 and cr.bottom >= 480:
                        fallback.append(hwnd)
        return True

    user32.EnumWindows(enum_proc(_cb), 0)
    if exact:
        return exact[0]
    return fallback[0] if fallback else None


def _post_win32_client_click(x: int, y: int) -> dict[str, Any] | None:
    hwnd = _find_attila_hwnd()
    if not hwnd:
        return None
    user32 = ctypes.windll.user32
    lparam = (int(y) << 16) | (int(x) & 0xFFFF)
    user32.PostMessageW(hwnd, 0x0200, 0, lparam)  # WM_MOUSEMOVE
    time.sleep(0.08)
    user32.PostMessageW(hwnd, 0x0201, 0x0001, lparam)  # WM_LBUTTONDOWN
    time.sleep(0.08)
    user32.PostMessageW(hwnd, 0x0202, 0, lparam)  # WM_LBUTTONUP
    return {"hwnd": int(hwnd), "x": int(x), "y": int(y)}


def _execute_ui_action_with_fallback(
    action: dict[str, Any],
    *,
    still_open_fn: Callable[[dict[str, Any], dict[str, Any]], bool] | None = None,
    execute_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    post_click_fn: Callable[[int, int], dict[str, Any] | None] | None = None,
    command_path: Path = sw_write.DEFAULT_COMMAND_PATH,
    result_path: Path = sw_write.DEFAULT_RESULT_PATH,
    timeout_s: float = 15.0,
) -> dict[str, Any]:
    cmd = sw_write.build_command([action], turn_phase="immediate")
    if execute_fn is not None:
        return execute_fn(cmd)
    sw_write.write_command(cmd, command_path)
    res = sw_write.wait_for_result(cmd["command_id"], result_path, timeout_s=timeout_s)
    act0 = (res.get("actions") or [{}])[0]
    rv = act0.get("return_value")
    if (
        still_open_fn is not None
        and res.get("status") == "executed"
        and act0.get("ok")
        and isinstance(rv, dict)
        and isinstance(rv.get("pos"), dict)
    ):
        cx, cy = rv["pos"].get("cx"), rv["pos"].get("cy")
        root_w, root_h = rv["pos"].get("root_w"), rv["pos"].get("root_h")
        if isinstance(cx, int) and isinstance(cy, int):
            if (
                post_click_fn is None
                and isinstance(root_w, (int, float))
                and isinstance(root_h, (int, float))
                and root_w > 0
                and root_h > 0
            ):
                hwnd_cl = _find_attila_hwnd()
                if hwnd_cl:
                    cr = wt.RECT()
                    if ctypes.windll.user32.GetClientRect(hwnd_cl, ctypes.byref(cr)) and cr.right > 0 and cr.bottom > 0:
                        cx = int(round(cx * cr.right / float(root_w)))
                        cy = int(round(cy * cr.bottom / float(root_h)))
            time.sleep(1.1)
            try:
                snap, _ = probe_live_snapshot(
                    command_path=command_path,
                    result_path=result_path,
                    timeout_s=min(5.0, max(2.0, timeout_s)),
                )
                still_open = bool(still_open_fn(snap, rv))
            except Exception:
                still_open = True
            if still_open:
                clicker = post_click_fn or _post_win32_client_click
                clicked = clicker(cx, cy)
                if clicked:
                    rv["win32_fallback_click"] = clicked
    return res


def respond_diplomacy_popup(
    choice: str = "decline",
    *,
    execute_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    post_click_fn: Callable[[int, int], dict[str, Any] | None] | None = None,
    command_path: Path = sw_write.DEFAULT_COMMAND_PATH,
    result_path: Path = sw_write.DEFAULT_RESULT_PATH,
    timeout_s: float = 15.0,
) -> dict[str, Any]:
    """Respond to an active `diplomacy_dropdown` or `ally_attacked` popup."""
    normalized = str(choice or "").strip().lower()
    if normalized == "refuse":
        normalized = "decline"
    if normalized not in ("accept", "decline"):
        raise ValueError(f"Unsupported diplomacy choice {choice!r}; expected 'accept' or 'decline'")
    return _execute_ui_action_with_fallback(
        {"type": "respond_diplomacy", "choice": normalized},
        still_open_fn=lambda snap, rv: (
            rv.get("panel") == "diplomacy_dropdown"
            and any(b.get("id") == "diplomacy_dropdown" for b in (snap.get("blocking_ui") or []))
        ),
        execute_fn=execute_fn,
        post_click_fn=post_click_fn,
        command_path=command_path,
        result_path=result_path,
        timeout_s=timeout_s,
    )


def _dilemma_panel_open(snap: dict[str, Any]) -> bool:
    for b in snap.get("blocking_ui") or []:
        if b.get("id") in ("events", "dilemma", "dilemma_popup"):
            return True
    return False


def respond_dilemma_popup(
    choice: str | int = "last",
    *,
    execute_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    post_click_fn: Callable[[int, int], dict[str, Any] | None] | None = None,
    command_path: Path = sw_write.DEFAULT_COMMAND_PATH,
    result_path: Path = sw_write.DEFAULT_RESULT_PATH,
    timeout_s: float = 15.0,
) -> dict[str, Any]:
    """Open a pending `requires_response` event if needed, then pick a dilemma option."""
    res1 = _execute_ui_action_with_fallback(
        {"type": "respond_dilemma", "choice": choice},
        still_open_fn=lambda snap, rv: (
            (bool(rv.get("opened_required_event")) and not _dilemma_panel_open(snap))
            or (
                not bool(rv.get("opened_required_event"))
                and (snap.get("button_end_turn") or {}).get("current_state") == "inactive"
            )
        ),
        execute_fn=execute_fn,
        post_click_fn=post_click_fn,
        command_path=command_path,
        result_path=result_path,
        timeout_s=timeout_s,
    )
    act0 = (res1.get("actions") or [{}])[0]
    rv = act0.get("return_value")
    if res1.get("status") == "executed" and act0.get("ok") and isinstance(rv, dict) and rv.get("opened_required_event"):
        time.sleep(0.8)
        return _execute_ui_action_with_fallback(
            {"type": "respond_dilemma", "choice": choice},
            still_open_fn=lambda snap, _rv: (snap.get("button_end_turn") or {}).get("current_state") == "inactive",
            execute_fn=execute_fn,
            post_click_fn=post_click_fn,
            command_path=command_path,
            result_path=result_path,
            timeout_s=timeout_s,
        )
    return res1


def respond_battle_popup(
    choice: str = "autoresolve",
    *,
    attempt: int = 1,
    execute_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    post_click_fn: Callable[[int, int], dict[str, Any] | None] | None = None,
    command_path: Path = sw_write.DEFAULT_COMMAND_PATH,
    result_path: Path = sw_write.DEFAULT_RESULT_PATH,
    timeout_s: float = 15.0,
) -> dict[str, Any]:
    """Respond to an active `popup_pre_battle` (`autoresolve`, `retreat`, `continue_siege`, or `maintain_siege`) or `popup_battle_results`."""
    normalized = str(choice or "").strip().lower()
    if normalized not in ("autoresolve", "retreat", "continue_siege", "maintain_siege"):
        raise ValueError(
            f"Unsupported battle choice {choice!r}; expected 'autoresolve', 'retreat', 'continue_siege', or 'maintain_siege'"
        )
    action_payload: dict[str, Any] = {"type": "respond_battle", "choice": normalized}
    if attempt > 1:
        action_payload["attempt"] = int(attempt)
    return _execute_ui_action_with_fallback(
        action_payload,
        still_open_fn=lambda snap, rv: (
            (rv.get("button") or {}).get("id") != "button_autoresolve"
            and any(b.get("id") == rv.get("panel") for b in (snap.get("blocking_ui") or []))
        ),
        execute_fn=execute_fn,
        post_click_fn=post_click_fn,
        command_path=command_path,
        result_path=result_path,
        timeout_s=timeout_s,
    )


def evaluate_end_turn_readiness(
    snap: dict[str, Any],
    *,
    confirm_warning: bool = False,
) -> tuple[bool, str, dict[str, Any]]:
    """Determine whether End Turn may be clicked safely from a global state_writer snapshot."""
    btn = snap.get("button_end_turn") or {}
    blocking = snap.get("blocking_ui") or []
    pending_battle = snap.get("pending_battle") or {}
    visible_panels = snap.get("visible_root_panels") or []

    details: dict[str, Any] = {
        "turn_number": snap.get("turn_number"),
        "is_player_turn": snap.get("is_player_turn"),
        "active_phase": snap.get("active_phase"),
        "active_faction": snap.get("active_faction"),
        "button_end_turn": btn,
        "blocking_ui": blocking,
        "visible_root_panels": visible_panels,
        "pending_battle": pending_battle,
    }

    if snap.get("is_player_turn") is not True:
        return False, "not_player_turn", details
    if isinstance(pending_battle, dict) and pending_battle.get("is_active") is True:
        return False, "pending_battle_active", details
    if blocking:
        if confirm_warning and _is_only_end_turn_warning(blocking):
            return True, "ready_confirm_end_turn_warning", details
        return False, "blocking_popup_visible", details
    if not btn.get("found"):
        return False, "button_end_turn_not_found", details
    if btn.get("visible") is not True:
        return False, "button_end_turn_not_visible", details
    if btn.get("interactive") is not True:
        return False, "button_end_turn_not_interactive", details
    if btn.get("current_state") not in ("active", "hover"):
        return False, f"button_end_turn_state_{btn.get('current_state')}", details

    return True, "ready", details


def probe_live_snapshot(
    *,
    command_path: Path = sw_write.DEFAULT_COMMAND_PATH,
    result_path: Path = sw_write.DEFAULT_RESULT_PATH,
    timeout_s: float = 15.0,
    skip_before: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Query live turn/UI state via state_writer immediate version command."""
    cmd = sw_write.build_command(
        [{"type": "version"}],
        turn_phase="immediate",
        skip_before=skip_before,
    )
    sw_write.write_command(cmd, command_path)
    res = sw_write.wait_for_result(cmd["command_id"], result_path, timeout_s=timeout_s)
    sw_write.require_version_result(res, "state_writer version probe")
    snap = res.get("after") or {}
    return snap, res


def _detect_blocker(snap: dict[str, Any]) -> str | None:
    pb = snap.get("pending_battle") or {}
    if isinstance(pb, dict) and pb.get("is_active") is True:
        return "pending_battle_active"
    blocking = snap.get("blocking_ui") or []
    if blocking:
        ids = ",".join(str(b.get("id", "unknown")) for b in blocking)
        return f"blocking_popup_visible:{ids}"
    return None


def wait_for_next_turn(
    start_turn: int,
    *,
    timeout_s: float = 120.0,
    poll_interval_s: float = 0.3,
    post_click_grace_s: float = 3.0,
    inactive_grace_s: float = 20.0,
    check_running: bool = True,
    verify_state_reader: bool = True,
    auto_diplomacy: str | None = None,
    auto_battle: str | None = None,
    probe_fn: Callable[[float], tuple[dict[str, Any], dict[str, Any]]] | None = None,
    execute_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    is_running_fn: Callable[[], bool] = is_attila_running,
    read_state_fn: Callable[[], dict[str, Any]] | None = None,
    command_path: Path = sw_write.DEFAULT_COMMAND_PATH,
    result_path: Path = sw_write.DEFAULT_RESULT_PATH,
    state_reader_dir: Path = STATE_READER_DIR,
) -> dict[str, Any]:
    """Poll until turn_number increases and is_player_turn is True, or stop safely on popups."""
    start_ts = time.monotonic()
    wait_start_wall = time.time()
    deadline = start_ts + timeout_s
    last_snap: dict[str, Any] | None = None
    ai_blocker_streak = 0
    same_popup_key: tuple[Any, str] | None = None
    same_popup_clicks = 0
    diplomacy_responses: list[dict[str, Any]] = []

    def _do_probe(rem: float) -> tuple[dict[str, Any], dict[str, Any]]:
        if probe_fn is not None:
            return probe_fn(rem)
        return probe_live_snapshot(
            command_path=command_path,
            result_path=result_path,
            timeout_s=min(10.0, max(2.0, rem)),
            skip_before=True,
        )

    def _can_passive_yield() -> dict[str, Any] | None:
        if probe_fn is not None:
            return None
        pending_cid = sw_write.is_command_pending_on_disk(command_path, max_age_s=10.0)
        try:
            st_res = result_path.stat()
        except OSError:
            st_res = None
        if st_res is not None and st_res.st_mtime >= (wait_start_wall - 0.1):
            age = time.time() - st_res.st_mtime
            try:
                disk_res = json.loads(result_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                disk_res = None
            if isinstance(disk_res, dict) and disk_res.get("status") == "executed":
                p_snap = disk_res.get("after")
                has_force_end = any(
                    isinstance(a, dict) and a.get("type") == "force_end_turn"
                    for sr in (disk_res.get("results") or [disk_res])
                    if isinstance(sr, dict)
                    for a in (sr.get("actions") or [])
                )
                in_held_phase = (p_snap.get("active_phase") == "FactionAboutToEndTurn" and not has_force_end) if isinstance(p_snap, dict) else False
                if (
                    isinstance(p_snap, dict)
                    and p_snap.get("is_player_turn") is False
                    and not (p_snap.get("pending_battle") or {}).get("is_active")
                    and not (p_snap.get("blocking_ui") or [])
                    and (pending_cid or (in_held_phase and age < 25.0) or age < 3.0)
                ):
                    return p_snap
        if pending_cid:
            return last_snap
        return None

    while time.monotonic() <= deadline:
        if check_running and not is_running_fn():
            return {
                "status": "game_exited",
                "reason": "Attila.exe is no longer running",
                "start_turn": start_turn,
                "last_snapshot": last_snap,
                "diplomacy_responses": diplomacy_responses,
            }

        passive_snap = _can_passive_yield()
        if passive_snap is not None or (probe_fn is None and sw_write.is_command_pending_on_disk(command_path, max_age_s=10.0)):
            if isinstance(passive_snap, dict):
                last_snap = passive_snap
            time.sleep(min(poll_interval_s, max(0.05, deadline - time.monotonic())))
            continue

        remaining = max(1.0, deadline - time.monotonic())
        try:
            snap, _ = _do_probe(remaining)
        except TimeoutError:
            # AI turn processing may pause TimeTrigger briefly; retry until overall deadline.
            time.sleep(min(poll_interval_s, max(0.1, deadline - time.monotonic())))
            continue

        last_snap = snap
        cur_turn = snap.get("turn_number")
        is_player = snap.get("is_player_turn")

        if isinstance(cur_turn, int) and cur_turn > start_turn and is_player is True:
            state_summary: dict[str, Any] | None = None
            if verify_state_reader:
                if read_state_fn is not None:
                    full_state = read_state_fn()
                else:
                    full_state = read_campaign_state(
                        state_reader_dir,
                        timeout_s=min(60.0, max(5.0, deadline - time.monotonic())),
                    )
                state_summary = summarize_campaign_state(full_state)
            out: dict[str, Any] = {
                "status": "completed",
                "start_turn": start_turn,
                "end_turn": cur_turn,
                "is_player_turn": True,
                "elapsed_s": round(time.monotonic() - start_ts, 2),
                "snapshot": snap,
                "state_summary": state_summary,
            }
            if diplomacy_responses:
                out["diplomacy_responses"] = diplomacy_responses
            return out

        blocker = _detect_blocker(snap)
        if is_player is False:
            if blocker:
                if auto_battle and (
                    blocker == "pending_battle_active"
                    or "popup_battle_results" in blocker
                    or "popup_pre_battle" in blocker
                ):
                    cur_key = (snap.get("active_faction"), blocker)
                    if cur_key == same_popup_key:
                        same_popup_clicks += 1
                    else:
                        same_popup_key = cur_key
                        same_popup_clicks = 1
                    if same_popup_clicks <= 40:
                        resp = respond_battle_popup(
                            choice=auto_battle,
                            attempt=same_popup_clicks,
                            execute_fn=execute_fn,
                            command_path=command_path,
                            result_path=result_path,
                            timeout_s=min(15.0, max(2.0, deadline - time.monotonic())),
                        )
                        act0 = (resp.get("actions") or [{}])[0]
                        if resp.get("status") == "executed" and act0.get("ok"):
                            diplomacy_responses.append(
                                {
                                    "choice": auto_battle,
                                    "active_faction": snap.get("active_faction"),
                                    "message": act0.get("message"),
                                    "return_value": act0.get("return_value"),
                                }
                            )
                            ai_blocker_streak = 0
                            time.sleep(min(poll_interval_s, max(0.1, deadline - time.monotonic())))
                            continue
                        if ai_blocker_streak < 50:
                            ai_blocker_streak += 1
                            time.sleep(min(poll_interval_s, max(0.1, deadline - time.monotonic())))
                            continue
                if auto_diplomacy and _is_only_diplomacy_popup(snap):
                    cur_key = (snap.get("active_faction"), blocker)
                    if cur_key == same_popup_key:
                        same_popup_clicks += 1
                    else:
                        same_popup_key = cur_key
                        same_popup_clicks = 1
                    if same_popup_clicks <= 12:
                        resp = respond_diplomacy_popup(
                            choice=auto_diplomacy,
                            execute_fn=execute_fn,
                            command_path=command_path,
                            result_path=result_path,
                            timeout_s=min(15.0, max(2.0, deadline - time.monotonic())),
                        )
                        act0 = (resp.get("actions") or [{}])[0]
                        if resp.get("status") == "executed" and act0.get("ok"):
                            diplomacy_responses.append(
                                {
                                    "choice": auto_diplomacy,
                                    "active_faction": snap.get("active_faction"),
                                    "message": act0.get("message"),
                                    "return_value": act0.get("return_value"),
                                }
                            )
                            ai_blocker_streak = 0
                            time.sleep(min(poll_interval_s, max(0.1, deadline - time.monotonic())))
                            continue
                    if _is_transient_diplomacy_dropdown(snap) and ai_blocker_streak < 40:
                        ai_blocker_streak += 1
                        time.sleep(min(poll_interval_s, max(0.1, deadline - time.monotonic())))
                        continue
                if blocker == "pending_battle_active" and auto_battle and not (snap.get("blocking_ui") or []):
                    # AI-versus-AI battle with no panel (the click attempts above found nothing to answer):
                    # Attila resolves it itself, sometimes after 1-2 minutes. Keep waiting under the overall timeout.
                    time.sleep(min(poll_interval_s, max(0.1, deadline - time.monotonic())))
                    continue
                ai_blocker_streak += 1
                if ai_blocker_streak >= 2:
                    out = {
                        "status": "interrupted_during_ai_turn",
                        "reason": blocker,
                        "start_turn": start_turn,
                        "snapshot": snap,
                    }
                    if diplomacy_responses:
                        out["diplomacy_responses"] = diplomacy_responses
                    return out
            else:
                ai_blocker_streak = 0
        elif cur_turn == start_turn and is_player is True:
            ai_blocker_streak = 0
            elapsed = time.monotonic() - start_ts
            if elapsed >= post_click_grace_s:
                if blocker:
                    return {
                        "status": "blocked_after_click",
                        "reason": blocker,
                        "start_turn": start_turn,
                        "snapshot": snap,
                    }
                btn_state = (snap.get("button_end_turn") or {}).get("current_state")
                if btn_state not in ("active", "hover") and elapsed >= max(post_click_grace_s, inactive_grace_s):
                    return {
                        "status": "blocked_after_click",
                        "reason": f"turn_did_not_advance_button_state_{btn_state}",
                        "start_turn": start_turn,
                        "snapshot": snap,
                    }

        time.sleep(min(poll_interval_s, max(0.1, deadline - time.monotonic())))

    out = {
        "status": "timeout",
        "reason": f"Timed out after {timeout_s:.1f}s waiting for turn > {start_turn}",
        "start_turn": start_turn,
        "last_snapshot": last_snap,
    }
    if diplomacy_responses:
        out["diplomacy_responses"] = diplomacy_responses
    return out


def run_end_turn(
    *,
    dry_run: bool = False,
    wait: bool = True,
    confirm_warning: bool = False,
    auto_diplomacy: str | None = None,
    auto_dilemma: str | int | None = None,
    auto_battle: str | None = None,
    timeout_s: float = 120.0,
    poll_interval_s: float = 0.3,
    check_running: bool = True,
    verify_state_reader: bool = True,
    command_path: Path = sw_write.DEFAULT_COMMAND_PATH,
    result_path: Path = sw_write.DEFAULT_RESULT_PATH,
    state_reader_dir: Path = STATE_READER_DIR,
    probe_fn: Callable[[float], tuple[dict[str, Any], dict[str, Any]]] | None = None,
    execute_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    is_running_fn: Callable[[], bool] = is_attila_running,
    read_state_fn: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Verify player turn + active End Turn button, click it safely, and wait for next turn."""
    if check_running and not is_running_fn():
        return {
            "status": "not_running",
            "reason": "Attila.exe is not running",
        }

    if probe_fn is not None:
        snap_before, _ = probe_fn(15.0)
    else:
        snap_before, _ = probe_live_snapshot(
            command_path=command_path,
            result_path=result_path,
            timeout_s=15.0,
        )

    ready, reason, details = evaluate_end_turn_readiness(snap_before, confirm_warning=confirm_warning)
    if (
        not dry_run
        and not ready
        and auto_dilemma is not None
        and reason in ("button_end_turn_state_inactive", "blocking_popup_visible")
    ):
        for _ in range(3):
            dil_res = respond_dilemma_popup(
                choice=auto_dilemma,
                execute_fn=execute_fn,
                command_path=command_path,
                result_path=result_path,
                timeout_s=min(15.0, max(2.0, timeout_s)),
            )
            act0 = (dil_res.get("actions") or [{}])[0]
            if not (dil_res.get("status") == "executed" and act0.get("ok")):
                break
            time.sleep(0.8)
            snap_before, _ = probe_fn(15.0) if probe_fn is not None else probe_live_snapshot(
                command_path=command_path,
                result_path=result_path,
                timeout_s=15.0,
            )
            ready, reason, details = evaluate_end_turn_readiness(snap_before, confirm_warning=confirm_warning)
            if ready:
                break

    action_payload: dict[str, Any] = {"type": "end_turn"}
    if confirm_warning:
        action_payload["confirm_warning"] = True
    end_turn_cmd = sw_write.build_command([action_payload], turn_phase="immediate")

    if dry_run:
        return {
            "mode": "dry_run",
            "ready": ready,
            "reason": reason,
            "confirm_warning": confirm_warning,
            "details": details,
            "snapshot": snap_before,
            "planned_command": end_turn_cmd,
        }

    if not ready:
        return {
            "status": "blocked",
            "reason": reason,
            "details": details,
            "snapshot": snap_before,
        }

    def _exec(cmd: dict[str, Any]) -> dict[str, Any]:
        if execute_fn is not None:
            return execute_fn(cmd)
        if probe_fn is None:
            sw_write.wait_for_command_slot(
                command_path,
                timeout_s=8.0,
                next_command_id=str(cmd.get("command_id") or ""),
            )
        sw_write.write_command(cmd, command_path)
        return sw_write.wait_for_result(cmd["command_id"], result_path, timeout_s=15.0)

    exec_res = _exec(end_turn_cmd)
    if exec_res.get("status") != "executed":
        return {
            "status": "blocked",
            "reason": "end_turn_rejected_by_game",
            "exec_result": exec_res,
            "snapshot": exec_res.get("after"),
        }

    start_turn = snap_before.get("turn_number")
    if not wait or not isinstance(start_turn, int):
        return {
            "status": "triggered",
            "start_turn": start_turn,
            "exec_result": exec_res,
        }

    wait_res = wait_for_next_turn(
        start_turn,
        timeout_s=timeout_s,
        poll_interval_s=poll_interval_s,
        check_running=check_running,
        verify_state_reader=verify_state_reader,
        auto_diplomacy=auto_diplomacy,
        auto_battle=auto_battle,
        probe_fn=probe_fn,
        execute_fn=execute_fn,
        is_running_fn=is_running_fn,
        read_state_fn=read_state_fn,
        command_path=command_path,
        result_path=result_path,
        state_reader_dir=state_reader_dir,
    )

    if (
        confirm_warning
        and wait_res.get("status") == "blocked_after_click"
        and wait_res.get("reason") == "blocking_popup_visible:end_turn_warning"
    ):
        confirm_cmd = sw_write.build_command(
            [{"type": "end_turn", "confirm_warning": True}],
            turn_phase="immediate",
        )
        confirm_res = _exec(confirm_cmd)
        if confirm_res.get("status") != "executed":
            return {
                "status": "blocked",
                "reason": "end_turn_warning_confirm_rejected",
                "exec_result": confirm_res,
                "snapshot": confirm_res.get("after"),
            }
        wait_res = wait_for_next_turn(
            start_turn,
            timeout_s=timeout_s,
            poll_interval_s=poll_interval_s,
            check_running=check_running,
            verify_state_reader=verify_state_reader,
            auto_diplomacy=auto_diplomacy,
            auto_battle=auto_battle,
            probe_fn=probe_fn,
            execute_fn=execute_fn,
            is_running_fn=is_running_fn,
            read_state_fn=read_state_fn,
            command_path=command_path,
            result_path=result_path,
            state_reader_dir=state_reader_dir,
        )
        wait_res["confirmed_end_turn_warning"] = True
        wait_res["confirm_command_id"] = confirm_cmd["command_id"]

    wait_res["trigger_command_id"] = end_turn_cmd["command_id"]
    return wait_res


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Inspect readiness and print planned end_turn command without clicking")
    parser.add_argument("--no-wait", action="store_true", help="Return after SimulateLClick without waiting for next turn")
    parser.add_argument(
        "--confirm-end-turn-warning",
        action="store_true",
        help="Explicitly allow clicking end_turn_warning -> button_tick (still stops on dilemmas/battles/other popups)",
    )
    parser.add_argument(
        "--auto-diplomacy",
        nargs="?",
        const="accept",
        choices=("accept", "decline"),
        default=None,
        help="Automatically answer AI-turn diplomacy popups (defaults to 'accept' if value omitted).",
    )
    parser.add_argument("--timeout", type=float, default=120.0, help="Seconds to wait for next player turn")
    parser.add_argument("--poll-interval", type=float, default=0.3, help="Seconds between live state polls while waiting")
    parser.add_argument("--skip-state-reader", action="store_true", help="Skip state_reader/read.py confirmation on the new turn")
    parser.add_argument("--no-process-check", action="store_true", help="Skip Attila.exe tasklist check")
    args = parser.parse_args()

    out = run_end_turn(
        dry_run=args.dry_run,
        wait=not args.no_wait,
        confirm_warning=args.confirm_end_turn_warning,
        auto_diplomacy=args.auto_diplomacy,
        timeout_s=args.timeout,
        poll_interval_s=args.poll_interval,
        check_running=not args.no_process_check,
        verify_state_reader=not args.skip_state_reader,
    )
    print(json.dumps(out, indent=2))
    if args.dry_run:
        return 0
    return 0 if out.get("status") in ("completed", "triggered") else 2


if __name__ == "__main__":
    raise SystemExit(main())
