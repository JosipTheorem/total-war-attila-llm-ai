"""Run a 1-2 turn live universality smoke test across Vanilla ATTILA, LotR (Dawnless Days), and MK 1212 Iberia."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
START_DIR = REPO_ROOT / "game_controler" / "start_game_continue"
END_DIR = REPO_ROOT / "game_controler" / "end_turn"
STATE_WRITER_DIR = REPO_ROOT / "state_writer"
for p in (START_DIR, END_DIR, STATE_WRITER_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import end_turn as et_mod  # noqa: E402
import launch_continue as lc_mod  # noqa: E402
import write as sw_write  # noqa: E402
from ai_agent.faction_ai import config  # noqa: E402
from ai_agent.faction_ai import watch_turns as wt  # noqa: E402


@dataclass(frozen=True)
class WorldSpec:
    name: str
    base_save: str
    player_faction: str
    factions: tuple[str, ...]
    used_mods_file: Path | None  # None => empty used_mods.txt (Vanilla)
    data_dir: Path


WORLDS: dict[str, WorldSpec] = {
    "vanilla": WorldSpec(
        name="vanilla",
        base_save="AI_VANILLA_AKSUM.save",
        player_faction="att_fact_axum",
        factions=(
            "att_fact_western_roman_empire",
            "att_fact_eastern_roman_empire",
            "att_fact_visigothi",
        ),
        used_mods_file=None,
        data_dir=REPO_ROOT / "campaign_data" / "vanilla_smoke",
    ),
    "vanilla4": WorldSpec(
        name="vanilla4",
        base_save="AI_VANILLA_AKSUM.save",
        player_faction="att_fact_axum",
        factions=(
            "att_fact_western_roman_empire",
            "att_fact_eastern_roman_empire",
            "att_fact_sassanid_empire",
            "att_fact_visigothi",
        ),
        used_mods_file=None,
        data_dir=REPO_ROOT / "campaign_data" / "vanilla4_smoke",
    ),
    "lotr": WorldSpec(
        name="lotr",
        base_save="AI_LOTR_TEST.save",
        player_faction="rom_fact_rhurim",
        factions=(
            "rom_fact_woodland_realm",
            "rom_fact_erebor",
            "rom_fact_lothlorien",
        ),
        used_mods_file=REPO_ROOT / "campaign_data" / "lotr_smoke" / "used_mods.lotr.txt",
        data_dir=REPO_ROOT / "campaign_data" / "lotr_smoke",
    ),
    "iberia": WorldSpec(
        name="iberia",
        base_save="AI_TEST.save",
        player_faction="mk_fact_england",
        factions=(
            "mk_fact_castile",
            "mk_fact_aragon",
            "mk_fact_almohads",
        ),
        used_mods_file=REPO_ROOT / "campaign_data" / "iberia_smoke" / "used_mods.mk1212.txt",
        data_dir=REPO_ROOT / "campaign_data" / "iberia_smoke",
    ),
}


def _log(world: str, msg: str) -> None:
    print(f"[smoke:{world}] {msg}", flush=True)


def _backup_user_saves(save_dir: Path, backup_dir: Path, world: str) -> None:
    backup_dir.mkdir(parents=True, exist_ok=True)
    for name in ("auto_save.save", "Quick Save.save"):
        src = save_dir / name
        bak = backup_dir / name
        if src.is_file() and not bak.is_file():
            shutil.copy2(src, bak)
            _log(world, f"Backed up {name}")


def _restore_user_saves(save_dir: Path, backup_dir: Path, world: str) -> None:
    for name in ("auto_save.save", "Quick Save.save"):
        bak = backup_dir / name
        dst = save_dir / name
        if bak.is_file():
            shutil.copy2(bak, dst)
            _log(world, f"Restored {name}")


def _enforce_observer_peace(player_faction: str, world: str, *, lock_war: bool = False) -> None:
    state = lc_mod.read_campaign_state(timeout_s=30.0)
    pf = next((f for f in (state.get("factions") or []) if f.get("key") == player_faction), None)
    wars = [str(w) for w in ((pf or {}).get("at_war_with") or []) if w]
    actions: list[dict[str, Any]] = [
        {"type": "force_make_peace", "faction_key": player_faction, "target_faction_key": enemy}
        for enemy in wars
    ]
    if lock_war:
        actions.append({
            "type": "force_diplomacy",
            "faction_key": player_faction,
            "target_faction_key": "all",
            "diplomacy": "war",
            "can_offer": False,
            "can_accept": False,
            "bidirectional": True,
            "reverse_can_offer": False,
            "reverse_can_accept": False,
        })
    if not actions:
        return
    cmd = sw_write.build_command(actions, turn_phase="immediate")
    sw_write.write_command(cmd)
    res = sw_write.wait_for_result(cmd["command_id"], timeout_s=20.0)
    ok_cnt = sum(1 for a in (res.get("actions") or []) if a.get("ok"))
    _log(world, f"Observer peace ({player_faction}): wars={wars}, ok={ok_cnt}/{len(actions)}, lock_war={lock_war}")


def _kill_attila() -> None:
    if lc_mod.is_attila_running():
        subprocess.run(["taskkill", "/IM", "Attila.exe", "/F"], capture_output=True, timeout=10)
        deadline = time.monotonic() + 10.0
        while lc_mod.is_attila_running() and time.monotonic() < deadline:
            time.sleep(0.3)


def _apply_used_mods(spec: WorldSpec) -> bytes | None:
    um_path = lc_mod.DEFAULT_GAME_ROOT / "used_mods.txt"
    orig = um_path.read_bytes() if um_path.is_file() else None
    if spec.used_mods_file is None:
        um_path.write_text("", encoding="utf-8")
    else:
        shutil.copy2(spec.used_mods_file, um_path)
    return orig


def _restore_used_mods(orig: bytes | None) -> None:
    um_path = lc_mod.DEFAULT_GAME_ROOT / "used_mods.txt"
    if orig is None:
        if um_path.is_file():
            um_path.unlink()
    else:
        um_path.write_bytes(orig)


def _assign_three_models(spec: WorldSpec) -> dict[str, config.AISettings]:
    factions = spec.factions
    config.IMPERIAL_SCALING_ENABLED = True
    config.IMPERIAL_MODE = "auto"
    config.IMPERIAL_MODE_BY_FACTION.clear()
    config.IMPERIAL_COUNCIL_EMPEROR_AI.clear()
    if spec.name == "vanilla4":
        assignments = {
            "att_fact_western_roman_empire": config.AISettings("agy", "gemini-3.8-flash-low", "low"),
            "att_fact_eastern_roman_empire": config.AISettings("agy", "gemini-3.8-flash-low", "low"),
            "att_fact_sassanid_empire": config.AISettings("codex", "gpt-6-luna", "medium"),
            "att_fact_visigothi": config.AISettings("agy", "gemini-4-hydrogen-low", "low"),
        }
        config.IMPERIAL_COUNCIL_EMPEROR_AI["*"] = config.AISettings(
            "codex", "gpt-6-luna", "medium"
        )
    else:
        assignments = {
            factions[0]: config.AISettings("agy", "gemini-3.8-flash-low", "low"),
            factions[1]: config.AISettings("agy", "gemini-3.8-flash-low", "low"),
            factions[2]: config.AISettings("agy", "gemini-4-hydrogen-low", "low"),
        }
    config.FACTION_AI.clear()
    config.FACTION_AI.update(assignments)
    return assignments


def _send_attila_keys(seq_keys: list[tuple[int, int, bool]], *, scancode_only: bool = True) -> bool:
    hwnd = et_mod._find_attila_hwnd()
    if not hwnd:
        return False
    user32 = ctypes.windll.user32
    user32.ShowWindow(hwnd, 9)
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.4)
    KEYEVENTF_SCANCODE = 0x0008
    KEYEVENTF_KEYUP = 0x0002

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", ctypes.c_ushort),
            ("wScan", ctypes.c_ushort),
            ("dwFlags", ctypes.c_ulong),
            ("time", ctypes.c_ulong),
            ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
        ]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", ctypes.c_ulong), ("ki", KEYBDINPUT)]

    arr = (INPUT * 1)()
    for vk, scan, up in seq_keys:
        base_flag = KEYEVENTF_SCANCODE if scancode_only else 0
        flags = base_flag | (KEYEVENTF_KEYUP if up else 0)
        arr[0] = INPUT(type=1, ki=KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=None))
        user32.SendInput(1, arr, ctypes.sizeof(INPUT))
        time.sleep(0.08)
    return True


def _send_escape_key() -> None:
    _send_attila_keys([(0x1B, 0x01, False), (0x1B, 0x01, True)])
    time.sleep(2.0)


def _trigger_quicksave(save_dir: Path, timeout_s: float = 18.0) -> bool:
    """Send Ctrl+S via SendInput to Attila.exe to update Quick Save.save."""
    qs_path = save_dir / "Quick Save.save"
    before_mtime = qs_path.stat().st_mtime if qs_path.is_file() else 0.0
    if not _send_attila_keys(
        [
            (0x11, 0x1D, False),
            (0x53, 0x1F, False),
            (0x53, 0x1F, True),
            (0x11, 0x1D, True),
        ],
        scancode_only=False,
    ):
        return False
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if qs_path.is_file() and qs_path.stat().st_mtime > before_mtime:
            time.sleep(1.0)
            return True
        time.sleep(0.25)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--world", choices=sorted(WORLDS), required=True)
    parser.add_argument("--turns", type=int, default=5)
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--fresh", action="store_true", help="Reset checkpoint save, memory, chat, and logs from base_save.")
    parser.add_argument("--cleanup-save", action="store_true", help="Remove disposable checkpoint save from save_games on exit.")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    spec = WORLDS[args.world]
    save_dir = lc_mod.default_save_dir()
    base_save_path = save_dir / spec.base_save
    if not base_save_path.is_file():
        raise FileNotFoundError(f"Save missing: {base_save_path}")
    disposable_name = f"AI_{spec.name.upper()}_20T.save"
    save_path = save_dir / disposable_name

    assignments = _assign_three_models(spec)
    mem_dir = spec.data_dir / "memory"
    chat_dir = spec.data_dir / "chat"
    backup_dir = spec.data_dir / "backups"
    log_path = spec.data_dir / "turn_logs.jsonl"
    summary_path = spec.data_dir / "last_smoke_summary.json"

    if args.dry_run:
        info = {
            "world": spec.name,
            "base_save": spec.base_save,
            "checkpoint_save": disposable_name,
            "checkpoint_exists": save_path.is_file(),
            "player_faction": spec.player_faction,
            "models": {k: {"agent": v.agent, "model": v.model, "thinking": v.thinking} for k, v in assignments.items()},
            "prompts": {k: str(config.default_prompt_path(k)) for k in spec.factions},
        }
        print(json.dumps(info, indent=2))
        return 0

    if args.fresh or not save_path.is_file():
        shutil.copy2(base_save_path, save_path)
        _log(spec.name, f"Prepared {disposable_name} from {spec.base_save} (fresh={args.fresh})")
    else:
        _log(spec.name, f"Resuming from existing checkpoint {disposable_name}")

    if args.fresh:
        for d in (mem_dir, chat_dir):
            if d.exists():
                shutil.rmtree(d)
        if log_path.exists():
            log_path.unlink()
    mem_dir.mkdir(parents=True, exist_ok=True)
    chat_dir.mkdir(parents=True, exist_ok=True)

    _backup_user_saves(save_dir, backup_dir, spec.name)
    orig_used_mods = _apply_used_mods(spec)

    primary = spec.factions[0]
    additional = {
        key: (config.default_prompt_path(key), mem_dir / f"{key}.json")
        for key in spec.factions[1:]
    }
    watcher_out: dict[str, Any] = {}
    watcher_exc: list[BaseException] = []

    try:
        sw_write.enable_serialized_writes(True, ack_timeout_s=12.0)
        _kill_attila()
        for stale_name in ("command.json", "diplomacy_request.json", "diplomacy_response.json"):
            stale_path = STATE_WRITER_DIR / stale_name
            if stale_path.is_file():
                stale_path.unlink()

        parsed = lc_mod.parse_used_mods(
            lc_mod.DEFAULT_GAME_ROOT / "used_mods.txt",
            lc_mod.DEFAULT_GAME_ROOT,
            allow_empty=(spec.used_mods_file is None),
        )
        if not parsed["valid"]:
            raise RuntimeError(f"Invalid used_mods.txt for {spec.name}: {parsed}")

        cmd = lc_mod.build_launch_command(lc_mod.DEFAULT_GAME_ROOT, save_path)
        _log(spec.name, f"Launching Attila on {spec.base_save}...")
        proc = subprocess.Popen(
            cmd,
            cwd=str(lc_mod.DEFAULT_GAME_ROOT),
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        ready = lc_mod.wait_for_campaign_ready(timeout_s=180.0, process=proc)
        _log(spec.name, f"Attila ready: {ready.get('state_reader')}")
        start_turn = int((ready.get("state_reader") or {}).get("turn") or 1)
        _enforce_observer_peace(spec.player_faction, spec.name, lock_war=True)

        expected_ai_turns = args.turns * len(spec.factions)
        first_armed_event = threading.Event()
        armed_factions: set[str] = set()

        def tracking_arm(fkey: str, **kw: Any) -> tuple[dict[str, Any], dict[str, Any]]:
            res = wt.arm_faction_hold(fkey, **kw)
            armed_factions.add(fkey)
            if len(armed_factions) >= len(spec.factions):
                first_armed_event.set()
            return res

        prompt_dump_dir = REPO_ROOT / "campaign_data" / "prompt_dumps" / spec.name
        if args.fresh and prompt_dump_dir.exists():
            shutil.rmtree(prompt_dump_dir)
        prompt_dump_dir.mkdir(parents=True, exist_ok=True)
        os.environ["ATTILA_PROMPT_DUMP_DIR"] = str(prompt_dump_dir)

        def on_turn(report: dict[str, Any]) -> None:
            plan_steps = report.get("planning") or []
            pbytes = plan_steps[0].get("prompt_bytes") if plan_steps and isinstance(plan_steps[0], dict) else None
            compact = {
                "turn": report.get("turn"),
                "faction_key": report.get("faction_key"),
                "model": report.get("model"),
                "imperial_mode": report.get("imperial_mode"),
                "status": report.get("status", "ok"),
                "error": report.get("error"),
                "prompt_bytes": pbytes,
                "thought_summary": report.get("thought_summary"),
                "valid_orders": report.get("valid_orders"),
                "rejected_orders": report.get("rejected_orders"),
                "diplomatic_messages": report.get("diplomatic_messages"),
                "native_cai_treasury": report.get("native_cai_treasury"),
                "steps_executed": report.get("steps_executed"),
                "step_limit_reached": report.get("step_limit_reached"),
                "followup_triggers": report.get("followup_triggers"),
                "combat_updates": report.get("combat_updates"),
                "held_seconds": round(float(report.get("held_seconds") or 0.0), 2),
                "planning": plan_steps,
                "state_writer_acks_summary": [
                    {
                        "status": a.get("status"),
                        "actions": [{"type": x.get("type"), "ok": x.get("ok"), "msg": x.get("message")} for x in (a.get("actions") or [])],
                    }
                    for a in (report.get("state_writer_acks") or [])
                ],
            }
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(compact, ensure_ascii=False) + "\n")
            _log(
                spec.name,
                f"T{compact['turn']} {compact['faction_key']} ({compact['model']}/{compact.get('imperial_mode')}) status={compact['status']} "
                f"valid={len(compact['valid_orders'] or [])} rej={len(compact['rejected_orders'] or [])} "
                f"held={compact['held_seconds']}s prompt={compact['prompt_bytes']}",
            )

        def run_watcher() -> None:
            try:
                res = wt.watch_turns(
                    agent="agy",
                    model="gemini-3.8-flash-low",
                    thinking="low",
                    faction_key=primary,
                    player_faction_key=spec.player_faction,
                    prompt_file=config.default_prompt_path(primary),
                    memory_file=mem_dir / f"{primary}.json",
                    additional_factions=additional,
                    chat_dir=chat_dir,
                    max_turns=expected_ai_turns,
                    max_steps=3,
                    interactive=True,
                    continue_on_error=True,
                    timeout=args.timeout,
                    arm_fn=tracking_arm,
                    on_turn_fn=on_turn,
                )
                watcher_out.update(res)
            except BaseException as exc:  # noqa: BLE001
                watcher_exc.append(exc)
            finally:
                first_armed_event.set()

        w_thread = threading.Thread(target=run_watcher, daemon=True)
        w_thread.start()
        if not first_armed_event.wait(timeout=60.0):
            raise TimeoutError("Timed out waiting for initial faction holds to arm")
        time.sleep(0.5)

        end_turn_results: list[dict[str, Any]] = []
        cur_player_turn = start_turn
        for idx in range(args.turns):
            if not w_thread.is_alive():
                _log(spec.name, "Watcher stopped early; halting End Turn loop.")
                break
            _enforce_observer_peace(spec.player_faction, spec.name, lock_war=False)
            _log(spec.name, f"Triggering End Turn {idx + 1}/{args.turns} (from Turn {cur_player_turn})...")
            try:
                et_res = et_mod.run_end_turn(
                    confirm_warning=True,
                    auto_diplomacy="decline",
                    auto_dilemma="last",
                    auto_battle="autoresolve",
                    timeout_s=600.0,
                    poll_interval_s=1.0,
                )
            except TimeoutError:
                et_res = {"status": "timeout", "start_turn": cur_player_turn, "reason": "TimeoutError"}
            if et_res.get("status") == "timeout":
                _send_escape_key()
                try:
                    snap_rec, _ = et_mod.probe_live_snapshot(timeout_s=20.0)
                except TimeoutError:
                    snap_rec = {}
                rec_turn = snap_rec.get("turn_number")
                if snap_rec.get("is_player_turn") is True and isinstance(rec_turn, int) and rec_turn > cur_player_turn:
                    et_res = {
                        "status": "completed",
                        "start_turn": cur_player_turn,
                        "end_turn": rec_turn,
                        "elapsed_s": None,
                        "reason": "recovered_after_movie_escape",
                    }
                elif snap_rec:
                    et_res = et_mod.run_end_turn(
                        confirm_warning=True,
                        auto_diplomacy="decline",
                        auto_dilemma="last",
                        auto_battle="autoresolve",
                        timeout_s=600.0,
                        poll_interval_s=1.0,
                    )
            if isinstance(et_res.get("end_turn"), int):
                cur_player_turn = int(et_res["end_turn"])
            end_turn_results.append({
                "step": idx + 1,
                "status": et_res.get("status"),
                "start_turn": et_res.get("start_turn"),
                "end_turn": et_res.get("end_turn"),
                "elapsed_s": et_res.get("elapsed_s"),
                "reason": et_res.get("reason"),
            })
            _log(spec.name, f"End Turn {idx + 1}: {end_turn_results[-1]}")
            if et_res.get("status") != "completed":
                break
            time.sleep(1.0)

        w_thread.join(timeout=60.0)
        if watcher_exc:
            raise watcher_exc[0]

        all_completed = len(end_turn_results) == args.turns and all(r.get("status") == "completed" for r in end_turn_results)
        qs_ok = _trigger_quicksave(save_dir) if all_completed else False
        if qs_ok and (save_dir / "Quick Save.save").is_file():
            shutil.copy2(save_dir / "Quick Save.save", save_path)
            _log(spec.name, f"Saved checkpoint via Quick Save at Turn {cur_player_turn} -> {disposable_name}")
        elif all_completed and (save_dir / "auto_save.save").is_file():
            shutil.copy2(save_dir / "auto_save.save", save_path)
            _log(spec.name, f"WARNING: Quick Save did not update; saved auto_save.save -> {disposable_name}")

        final_factions: dict[str, Any] = {}
        try:
            final_st = lc_mod.read_campaign_state(timeout_s=30.0)
            (spec.data_dir / "final_state.json").write_text(json.dumps(final_st, ensure_ascii=False), encoding="utf-8")
            (spec.data_dir / f"state_T{cur_player_turn}.json").write_text(json.dumps(final_st, ensure_ascii=False), encoding="utf-8")
            for fk in (*spec.factions, spec.player_faction):
                fac = next((f for f in (final_st.get("factions") or []) if f.get("key") == fk), None)
                if fac:
                    final_factions[fk] = {
                        "regions": len(fac.get("regions") or []),
                        "forces": len(fac.get("forces") or []),
                        "treasury": fac.get("treasury"),
                        "wars": fac.get("at_war_with") or [],
                        "allies": fac.get("allied_with") or [],
                        "trade": fac.get("trading_with") or [],
                        "naps": fac.get("non_aggression_pacts_with") or [],
                    }
        except Exception as exc:  # noqa: BLE001
            _log(spec.name, f"Warning: could not capture final_state.json: {exc}")

        summary = {
            "world": spec.name,
            "start_turn": start_turn,
            "end_turn": cur_player_turn,
            "quicksave_ok": qs_ok,
            "checkpoint_save": disposable_name,
            "end_turn_results": end_turn_results,
            "watcher_status": watcher_out.get("status"),
            "watcher_reason": watcher_out.get("reason"),
            "turns_handled": watcher_out.get("turns_handled"),
            "models": {k: {"agent": v.agent, "model": v.model, "thinking": v.thinking} for k, v in assignments.items()},
            "final_factions": final_factions,
        }
        summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0
    finally:
        os.environ.pop("ATTILA_PROMPT_DUMP_DIR", None)
        _kill_attila()
        _restore_user_saves(save_dir, backup_dir, spec.name)
        _restore_used_mods(orig_used_mods)
        if args.cleanup_save and save_path.is_file():
            save_path.unlink()
            _log(spec.name, f"Removed disposable checkpoint {disposable_name}")


if __name__ == "__main__":
    raise SystemExit(main())
