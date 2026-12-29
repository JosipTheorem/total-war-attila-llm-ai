"""Run a real, silent, resumable live test of LLM factions in Total War: ATTILA.

One Python process does everything (no .bat files, no screenshots, no mouse):
  1. backs up auto_save.save, Quick Save.save and used_mods.txt (SHA-256 checked),
  2. copies a base save to a disposable save and launches Attila.exe in the background,
  3. lets real AI models play the LLM factions through `watch_turns`,
  4. ends the observer's turns with `end_turn` (popups answered automatically),
  5. writes logs, campaign snapshots and checkpoints for analysis,
  6. closes Attila and restores the backed-up files, even after errors.

Follows docs/agents/HOW_TO_RUN_LIVE_TESTS.md. Based on the harness used for the 50-turn
evaluation runs in docs/agents/experiment-log.md (Dec 2026).

Examples:
  python campaign_data/live_test/run_live_test.py --world vanilla --fresh --turns 5 --dry-run
  python campaign_data/live_test/run_live_test.py --world vanilla --fresh --turns 5
  python campaign_data/live_test/run_live_test.py --world vanilla --restore-latest --turns 5
  python campaign_data/live_test/run_live_test.py --world mk1212 --fresh --turns 2 --agent ollama --model qwen3.5:9b --thinking none
  # Baseline: same procedure, Attila's own AI plays everything; --factions are only tracked in snapshots
  python campaign_data/live_test/run_live_test.py --world vanilla --native --label wre_native --factions att_fact_western_roman_empire --fresh --turns 5

Outputs (campaign_data/live_test/runs/<label>/):
  turn_logs.jsonl       one row per faction turn: plan summary, accepted/rejected orders, receipts, errors
  turn-timing.jsonl     per-phase timings and model calls (token usage when the app reports it)
  turn-audit.jsonl      exact prompts, model replies, validated orders and game receipts per step
  snapshots/turn_NNN.json  ground truth from state_reader: regions, armies, treasury, wars
  checkpoints/turn_NNN.save  resume points (--restore-latest)
  last_block_summary.json  totals for the block: turns, orders, errors, held time, End Turn timings
  watch.log             the full console log
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
for _sub in (
    REPO_ROOT / "game_controler" / "start_game_continue",
    REPO_ROOT / "game_controler" / "end_turn",
    REPO_ROOT / "state_writer",
):
    if str(_sub) not in sys.path:
        sys.path.insert(0, str(_sub))

import end_turn as et_mod  # noqa: E402
import launch_continue as lc_mod  # noqa: E402
import write as sw_write  # noqa: E402
from ai_agent.faction_ai import config  # noqa: E402
from ai_agent.faction_ai import watch_turns as wt  # noqa: E402

RUNS_ROOT = Path(__file__).resolve().parent / "runs"
PROMPT_DIR = REPO_ROOT / "ai_agent" / "faction_ai" / "prompts"
DEFAULT_PROMPT = "archetype_legend_of_total_war.txt"


@dataclass(frozen=True)
class WorldPreset:
    """A tested starting point. Base save names are the ones used in the project's own tests:
    copy any save of yours under that name, or pass --base-save / --player-faction / --factions."""

    base_save: str
    player_faction: str  # the observer: kept at peace, its turns are ended automatically
    factions: tuple[str, ...]  # played by the LLM
    used_mods: str  # "empty" (vanilla), or "keep" (your current mod list, e.g. MK 1212 / Dawnless Days)


WORLDS: dict[str, WorldPreset] = {
    "vanilla": WorldPreset(
        base_save="AI_VANILLA_AKSUM.save",
        player_faction="att_fact_axum",
        factions=("att_fact_western_roman_empire", "att_fact_eastern_roman_empire",
                  "att_fact_sassanid_empire", "att_fact_visigothi"),
        used_mods="empty",
    ),
    "mk1212": WorldPreset(
        base_save="AI_TEST.save",
        player_faction="mk_fact_england",
        factions=("mk_fact_france", "mk_fact_ayyubids", "mk_fact_nicaea", "mk_fact_denmark"),
        used_mods="keep",
    ),
    "lotr": WorldPreset(
        base_save="AI_LOTR_TEST.save",
        player_faction="rom_fact_rhurim",
        factions=("rom_fact_mordor", "rom_fact_gondor", "rom_fact_rohan", "rom_fact_erebor"),
        used_mods="keep",
    ),
}


@dataclass
class Plan:
    world: str
    label: str
    base_save: Path
    disposable_save: Path
    source_save: Path
    player_faction: str
    factions: tuple[str, ...]
    ai: config.AISettings
    prompt_file: Path
    used_mods: str
    game_root: Path
    run_dir: Path
    turns: int
    target_turn: int
    fresh: bool
    max_steps: int
    timeout: float
    end_turn_timeout: float
    native: bool = False
    imperial_mode: str | None = None
    directed_movement: bool = True
    construction: str = config.CONSTRUCTION_MODE
    export_final_save: str | None = None
    ai_by_faction: dict[str, config.AISettings] = field(default_factory=dict)
    prompt_by_faction: dict[str, Path] = field(default_factory=dict)
    plan_ahead: str = config.PLAN_AHEAD
    strategic_thinking: str | None = config.STRATEGIC_THINKING
    memory_from: Path | None = None
    player_seconds: float = 0.0
    problems: list[str] = field(default_factory=list)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _latest_checkpoint(checkpoints_dir: Path) -> Path | None:
    saves = sorted(checkpoints_dir.glob("turn_*.save")) if checkpoints_dir.is_dir() else []
    return saves[-1] if saves else None


def build_plan(args: argparse.Namespace, *, save_dir: Path | None = None, game_root: Path | None = None) -> Plan:
    """Resolve the preset plus overrides into a concrete plan and list every problem found (no side effects)."""
    preset = WORLDS[args.world]
    save_dir = lc_mod.default_save_dir() if save_dir is None else save_dir
    game_root = lc_mod.DEFAULT_GAME_ROOT if game_root is None else game_root
    label = args.label or args.world
    run_dir = RUNS_ROOT / label
    factions = tuple(f.strip() for f in args.factions.split(",") if f.strip()) if args.factions else preset.factions
    base_save = save_dir / (args.base_save or preset.base_save)
    prompt_file = PROMPT_DIR / (args.prompt or DEFAULT_PROMPT)
    ai = config.AISettings(args.agent or config.AGENT,
                           args.model if args.model is not None else (config.MODEL if not args.agent else None),
                           args.thinking if args.thinking is not None else (config.THINKING if not args.agent else None))
    source = base_save
    if args.restore_latest:
        source = _latest_checkpoint(run_dir / "checkpoints") or base_save
    plan = Plan(
        world=args.world, label=label, base_save=base_save,
        disposable_save=save_dir / f"AI_TEST_LIVE_{label.upper()}.save", source_save=source,
        player_faction=args.player_faction or preset.player_faction, factions=factions, ai=ai,
        prompt_file=prompt_file, used_mods=args.used_mods or preset.used_mods, game_root=game_root,
        run_dir=run_dir, turns=args.turns, target_turn=args.target_turn, fresh=args.fresh,
        max_steps=args.max_steps, timeout=args.timeout,
        end_turn_timeout=args.end_turn_timeout, native=args.native, imperial_mode=args.imperial_mode,
        directed_movement=not args.no_directed_movement, export_final_save=args.export_final_save,
        construction=args.construction, plan_ahead=args.plan_ahead,
        strategic_thinking=args.strategic_thinking,
        memory_from=Path(args.memory_from) if args.memory_from else None,
        player_seconds=args.player_seconds,
    )
    for item in args.ai or []:
        faction, sep_eq, spec = item.partition("=")
        agent, sep1, rest = spec.partition(":")
        model, sep2, thinking = rest.rpartition(":")
        if not sep_eq or faction not in factions or not sep1 or not sep2 or agent not in config.AGENTS:
            plan.problems.append(f"--ai needs FACTION=agent:model:thinking for an LLM faction, got {item!r}")
        else:
            plan.ai_by_faction[faction] = config.AISettings(agent, model or None, thinking or None)
    for item in args.prompt_for or []:
        faction, sep_eq, fname = item.partition("=")
        pfile = PROMPT_DIR / fname.strip()
        if not sep_eq or faction not in factions or not fname.strip():
            plan.problems.append(f"--prompt-for needs FACTION=FILENAME for an LLM faction, got {item!r}")
        elif not pfile.is_file():
            plan.problems.append(f"Personality prompt not found for {faction}: {pfile}")
        else:
            plan.prompt_by_faction[faction] = pfile
    if plan.memory_from and not plan.fresh:
        plan.problems.append("--memory-from requires --fresh")
    elif plan.memory_from and not plan.memory_from.is_dir():
        plan.problems.append(f"--memory-from folder not found: {plan.memory_from}")
    if not label or label in (".", "..") or Path(label).name != label or ":" in label:
        plan.problems.append("--label must be a plain folder name")
    if plan.disposable_save.exists():
        plan.problems.append(f"Disposable save already exists. Choose a different --label: {plan.disposable_save}")
    if not (game_root / "Attila.exe").is_file():
        plan.problems.append(f"Attila.exe not found in {game_root}")
    if not base_save.is_file():
        plan.problems.append(f"Base save not found: {base_save} (copy a save there or pass --base-save)")
    if not prompt_file.is_file():
        plan.problems.append(f"Personality prompt not found: {prompt_file}")
    if not plan.native and ai.agent not in config.AGENTS:
        plan.problems.append(f"Unknown --agent {ai.agent!r} (choose one of {', '.join(config.AGENTS)})")
    if not plan.native and ai.agent == "ollama" and not ai.model:
        plan.problems.append("--agent ollama needs --model (an installed Ollama model)")
    if plan.export_final_save and (not plan.export_final_save.lower().endswith(".save")
                                   or Path(plan.export_final_save).name != plan.export_final_save):
        plan.problems.append("--export-final-save must be a plain file name ending in .save")
    if plan.player_faction in factions:
        plan.problems.append(f"The observer {plan.player_faction} cannot also be an LLM faction")
    if not factions:
        plan.problems.append("No LLM factions given")
    if plan.used_mods not in ("keep", "empty") and not Path(plan.used_mods).is_file():
        plan.problems.append(f"--used-mods file not found: {plan.used_mods}")
    return plan


def _describe(plan: Plan) -> str:
    lines = [
        f"world={plan.world} label={plan.label} turns={plan.turns} target_turn={plan.target_turn} fresh={plan.fresh}",
        f"game_root={plan.game_root}",
        f"source save={plan.source_save.name} -> disposable {plan.disposable_save.name}",
        f"observer (kept at peace)={plan.player_faction}",
        (f"NATIVE BASELINE: Attila's own AI plays every faction; tracked factions={', '.join(plan.factions)}"
         if plan.native else f"LLM factions={', '.join(plan.factions)}"),
        ("AI=none (native baseline)" if plan.native else
         f"AI={plan.ai.agent} / {plan.ai.model or 'CLI default'} / {plan.ai.thinking or 'CLI default'} "
         f"| re-plans per turn={plan.max_steps} "
         f"| imperial mode={plan.imperial_mode or config.IMPERIAL_MODE} | movement goals={plan.directed_movement} "
         f"| construction={plan.construction}"),
        *(f"AI for {fk}={ai.agent} / {ai.model} / {ai.thinking}" for fk, ai in plan.ai_by_faction.items()),
        *(f"Prompt for {fk}={pf.name}" for fk, pf in plan.prompt_by_faction.items()),
        f"plan ahead={plan.plan_ahead} "
        f"| strategist thinking={plan.strategic_thinking} | memory from={plan.memory_from or 'this run'}"
        f" | player turn={plan.player_seconds:g}s",
        f"export final save={plan.export_final_save or 'no'}",
        f"personality={plan.prompt_file.name} | used_mods={plan.used_mods}",
        f"output={plan.run_dir}",
    ]
    return "\n".join(lines)


class _Tee:
    def __init__(self, primary: Any, mirror: Any) -> None:
        self._p, self._m = primary, mirror

    def write(self, data: str) -> int:
        res = self._p.write(data)
        self._p.flush()
        self._m.write(data)
        self._m.flush()
        return res

    def flush(self) -> None:
        self._p.flush()
        self._m.flush()

    def isatty(self) -> bool:
        return bool(getattr(self._p, "isatty", lambda: False)())


def _log(label: str, msg: str) -> None:
    print(f"[live_test:{label} {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _kill_attila() -> None:
    try:
        if lc_mod.is_attila_running():
            subprocess.run(["taskkill", "/IM", "Attila.exe", "/F"], capture_output=True, timeout=15)
            deadline = time.monotonic() + 15.0
            while lc_mod.is_attila_running() and time.monotonic() < deadline:
                time.sleep(0.3)
    except Exception:  # noqa: BLE001
        pass


def _backup_protected(save_dir: Path, game_root: Path, backup_dir: Path, label: str) -> dict[str, str]:
    backup_dir.mkdir(parents=True, exist_ok=True)
    hashes: dict[str, str] = {}
    for name in ("auto_save.save", "Quick Save.save"):
        src, bak = save_dir / name, backup_dir / name
        if src.is_file():
            shutil.copy2(src, bak)
            hashes[name] = _sha256(bak)
    um_path, um_bak = game_root / "used_mods.txt", backup_dir / "used_mods.orig.txt"
    if um_path.is_file():
        shutil.copy2(um_path, um_bak)
        hashes["used_mods.txt"] = _sha256(um_bak)
    _log(label, f"Protected backups ready: { {k: v[:10] for k, v in hashes.items()} }")
    return hashes


def _restore_protected(save_dir: Path, game_root: Path, backup_dir: Path, hashes: dict[str, str], label: str) -> None:
    targets = [(backup_dir / n, save_dir / n, n) for n in ("auto_save.save", "Quick Save.save")]
    targets.append((backup_dir / "used_mods.orig.txt", game_root / "used_mods.txt", "used_mods.txt"))
    failures = []
    for bak, dst, name in targets:
        try:
            if name not in hashes:
                dst.unlink(missing_ok=True)
                _log(label, f"Restored original absence of {name}")
                continue
            if _sha256(bak) != hashes[name]:
                raise RuntimeError("Backup checksum mismatch")
            shutil.copy2(bak, dst)
            ok = _sha256(dst) == hashes[name]
            _log(label, f"Restored {name} (sha256_ok={ok})")
            if not ok:
                raise RuntimeError("Restored file checksum mismatch")
        except (OSError, RuntimeError) as exc:
            failures.append(f"{name}: {exc}")
    if failures:
        raise RuntimeError(f"Recovery required from {backup_dir}: " + ", ".join(failures))


def _apply_used_mods(plan: Plan) -> None:
    um_path = plan.game_root / "used_mods.txt"
    if plan.used_mods == "empty":
        um_path.write_text("", encoding="utf-8")
        _log(plan.label, "Applied an empty used_mods.txt (vanilla ATTILA).")
    elif plan.used_mods == "keep":
        _log(plan.label, "Keeping your current used_mods.txt (it must match the save's mods).")
    else:
        shutil.copy2(plan.used_mods, um_path)
        _log(plan.label, f"Applied used_mods from {plan.used_mods}.")


def _enforce_observer_peace(player_faction: str, label: str, *, lock_war: bool = False,
                            state: dict[str, Any] | None = None) -> None:
    """Keep the observer out of wars so the test measures the LLM factions, not a human-less war."""
    if state is None:
        state = lc_mod.read_campaign_state(timeout_s=40.0)
    pf = next((f for f in (state.get("factions") or []) if f.get("key") == player_faction), None)
    wars = [str(w) for w in ((pf or {}).get("at_war_with") or []) if w]
    actions: list[dict[str, Any]] = [
        {"type": "force_make_peace", "faction_key": player_faction, "target_faction_key": enemy} for enemy in wars
    ]
    if lock_war:
        actions.append({
            "type": "force_diplomacy", "faction_key": player_faction, "target_faction_key": "all",
            "diplomacy": "war", "can_offer": False, "can_accept": False, "bidirectional": True,
            "reverse_can_offer": False, "reverse_can_accept": False,
        })
    if not actions:
        return
    cmd = sw_write.build_command(actions, turn_phase="immediate")
    sw_write.write_command(cmd)
    res = sw_write.wait_for_result(cmd["command_id"], timeout_s=25.0)
    ok_cnt = sum(1 for a in (res.get("actions") or []) if a.get("ok"))
    _log(label, f"Observer peace ({player_faction}): wars={wars}, ok={ok_cnt}/{len(actions)}, lock_war={lock_war}")


def _skip_movie_if_paused(label: str) -> None:
    """Dismiss a possible cutscene with a non-activating Escape (the window is never focused or clicked)."""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, "Total War: ATTILA")
        if hwnd:
            user32.PostMessageW(hwnd, 0x0100, 0x1B, 0)
            time.sleep(0.08)
            user32.PostMessageW(hwnd, 0x0101, 0x1B, 0)
            _log(label, "Sent non-activating Escape to dismiss a possible event_movie_panel.")
    except Exception as exc:  # noqa: BLE001
        _log(label, f"Movie-skip attempt failed: {exc}")


def _force_end_turn_and_wait(current_turn: int, timeout_s: float) -> dict[str, Any]:
    cmd_fix = sw_write.build_command(
        [{"type": "disable_end_turn", "disable": False}, {"type": "force_end_turn", "force": True}],
        turn_phase="immediate",
    )
    sw_write.write_command(cmd_fix)
    sw_write.wait_for_result(cmd_fix["command_id"], timeout_s=20.0)
    return et_mod.wait_for_next_turn(start_turn=current_turn, timeout_s=timeout_s, poll_interval_s=0.8,
                                     auto_diplomacy="decline", auto_battle="autoresolve")


def _save_snapshot(state: dict[str, Any], factions: tuple[str, ...], snapshots_dir: Path) -> Path:
    snapshots_dir.mkdir(parents=True, exist_ok=True)
    turn = int(state.get("turn") or 0)
    alive = [f for f in (state.get("factions") or []) if not f.get("is_dead") and not f.get("is_rebel")]
    watched: dict[str, Any] = {}
    for f in alive:
        k = str(f.get("key") or "")
        if k not in factions:
            continue
        regs = f.get("regions") or []
        armies = f.get("forces") or f.get("armies") or []
        watched[k] = {
            "regions_count": len(regs),
            "regions": [r.get("key") if isinstance(r, dict) else str(r) for r in regs],
            "armies_count": len(armies),
            "total_units": sum(int(a.get("unit_count") or len(a.get("units") or [])) for a in armies if isinstance(a, dict)),
            "treasury": f.get("treasury"),
            "at_war_with": f.get("at_war_with") or [],
            "allied_with": f.get("allied_with") or [],
            "trading_with": f.get("trading_with") or [],
        }
    for k in factions:
        watched.setdefault(k, {"is_dead": True, "regions_count": 0, "armies_count": 0, "total_units": 0})
    top = sorted(alive, key=lambda x: (-len(x.get("regions") or []), -len(x.get("forces") or x.get("armies") or [])))[:15]
    summary = {
        "turn": turn, "player_faction": state.get("player_faction"), "active_factions_count": len(alive),
        "watched": watched,
        "top_powers": [{"key": f.get("key"), "regions": len(f.get("regions") or []), "armies": len(f.get("forces") or f.get("armies") or []),
                        "treasury": f.get("treasury"), "wars": len(f.get("at_war_with") or [])} for f in top],
    }
    out = snapshots_dir / f"turn_{turn:03d}.json"
    out.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return out


def _export_final_save(plan: Plan, checkpoints_dir: Path, save_dir: Path) -> str | None:
    """Copy the latest checkpoint into Attila's save folder so it can be opened in the game.

    Never overwrites a save that already exists: a time suffix is added instead.
    """
    latest = _latest_checkpoint(checkpoints_dir)
    if latest is None or not plan.export_final_save:
        _log(plan.label, "No checkpoint to export yet.")
        return None
    target = save_dir / plan.export_final_save
    if target.exists():
        target = save_dir / f"{target.stem}_{time.strftime('%Y%m%d_%H%M%S')}.save"
    shutil.copy2(latest, target)
    _log(plan.label, f"Exported {latest.name} -> {target} (open it in Attila to compare by hand).")
    return str(target)


def _action_summary(receipts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One result per writer action. Queued batches have no execution result yet."""
    return [
        {"type": action.get("type"), "ok": action.get("ok"), "message": str(action.get("message") or "")[:120]}
        for batch in receipts if isinstance(batch, dict)
        for action in (batch.get("actions") or []) if isinstance(action, dict)
    ]


def run(plan: Plan, *, kill_running: bool) -> int:
    label = plan.label
    run_dir = plan.run_dir
    backup_dir, checkpoints_dir = run_dir / "backups", run_dir / "checkpoints"
    memory_dir, chat_dir, snapshots_dir = run_dir / "memory", run_dir / "chat", run_dir / "snapshots"
    turn_logs_path, timing_path = run_dir / "turn_logs.jsonl", run_dir / "turn-timing.jsonl"
    audit_path, watch_log_path = run_dir / "turn-audit.jsonl", run_dir / "watch.log"
    block_summary_path = run_dir / "last_block_summary.json"

    if not lc_mod.is_process_running("steam.exe"):
        print("Start Steam and sign in before launching ATTILA.", file=sys.stderr)
        return 2
    if lc_mod.is_attila_running():
        if not kill_running:
            print("Attila is already running. Close it first (your campaign may have unsaved progress),\n"
                  "or pass --kill-running to let this test close it.", file=sys.stderr)
            return 2
        _kill_attila()

    run_dir.mkdir(parents=True, exist_ok=True)
    if plan.fresh:
        for d in (checkpoints_dir, memory_dir, chat_dir, snapshots_dir):
            if d.exists():
                shutil.rmtree(d)
        for f in (turn_logs_path, timing_path, audit_path, watch_log_path, block_summary_path):
            f.unlink(missing_ok=True)
    for d in (checkpoints_dir, memory_dir, chat_dir, snapshots_dir):
        d.mkdir(parents=True, exist_ok=True)
    if plan.fresh and plan.memory_from:
        for fk in plan.factions:
            if (plan.memory_from / f"{fk}.json").is_file():
                shutil.copy2(plan.memory_from / f"{fk}.json", memory_dir / f"{fk}.json")
    orig_strategic_thinking = config.STRATEGIC_THINKING
    config.STRATEGIC_THINKING = plan.strategic_thinking

    save_dir = plan.disposable_save.parent
    log_fh = watch_log_path.open("a", encoding="utf-8")
    orig_stdout, orig_stderr = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = _Tee(orig_stdout, log_fh), _Tee(orig_stderr, log_fh)

    hashes: dict[str, str] | None = None
    io_lock = threading.Lock()
    watch_id = f"{label}-{int(time.time())}"
    turns_logged: list[dict[str, Any]] = []
    watcher_stop, first_armed = threading.Event(), threading.Event()
    w_thread: threading.Thread | None = None
    try:
        _log(label, "Plan:\n" + _describe(plan))
        hashes = _backup_protected(save_dir, plan.game_root, backup_dir, label)
        _apply_used_mods(plan)
        shutil.copy2(plan.source_save, plan.disposable_save)
        _log(label, f"Copied {plan.source_save.name} -> {plan.disposable_save.name}")

        sw_write.enable_serialized_writes(True, ack_timeout_s=15.0)
        for stale in ("command.json", "diplomacy_request.json", "diplomacy_response.json"):
            (sw_write.DEFAULT_COMMAND_PATH.parent / stale).unlink(missing_ok=True)

        cmd = lc_mod.build_launch_command(plan.game_root, plan.disposable_save)
        _log(label, f"Launching Attila.exe in the background: {' '.join(cmd)}")
        proc = subprocess.Popen(cmd, cwd=str(plan.game_root),
                                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
        ready = lc_mod.wait_for_campaign_ready(timeout_s=240.0, process=proc)
        sr = ready.get("state_reader") or {}
        start_turn = int(sr.get("turn") or 1)
        player = str(sr.get("player_faction") or "")
        _log(label, f"Campaign ready: turn={start_turn}, player={player}")
        if player != plan.player_faction:
            raise RuntimeError(f"The save's player faction is {player!r}, expected {plan.player_faction!r} "
                               "(wrong save, or pass --player-faction)")

        _enforce_observer_peace(player, label, lock_war=True)
        init_state = lc_mod.read_campaign_state(timeout_s=45.0)
        alive = {f.get("key") for f in (init_state.get("factions") or [])}
        missing = [f for f in plan.factions if f not in alive]
        if missing:
            raise RuntimeError(f"LLM factions not alive in this save: {missing}")
        _save_snapshot(init_state, plan.factions, snapshots_dir)

        primary, *others = plan.factions
        primary_prompt = plan.prompt_by_faction.get(primary, plan.prompt_file)
        additional = {fk: (plan.prompt_by_faction.get(fk, plan.prompt_file), memory_dir / f"{fk}.json") for fk in others}
        ai_map = {fk: plan.ai_by_faction.get(fk, plan.ai) for fk in plan.factions}
        armed: set[str] = set()

        def on_event(ev: dict[str, Any]) -> None:
            if ev.get("event") == "hold_armed":
                fk = str(ev.get("faction") or ev.get("faction_key") or "")
                if fk:
                    armed.add(fk)
                if len(armed) >= len(plan.factions):
                    first_armed.set()

        def on_audit(record: dict[str, Any]) -> None:
            row = {"recorded_at_unix": time.time(), "watch_id": watch_id, **record}
            with io_lock, audit_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")

        def on_turn(report: dict[str, Any]) -> None:
            now = time.time()
            fk = report.get("faction_key") or report.get("faction")
            acks = _action_summary(report.get("state_writer_acks") or [])
            row = {
                "ts": now, "watch_id": watch_id, "turn": report.get("turn"), "faction_key": fk,
                "agent": report.get("agent"), "model": report.get("model"), "thinking": report.get("thinking"),
                "imperial_mode": report.get("imperial_mode"), "construction": report.get("construction"),
                "held_seconds": report.get("held_seconds"),
                "steps_executed": report.get("steps_executed"), "thought_summary": report.get("thought_summary"),
                "valid_orders": report.get("valid_orders"), "rejected_orders": report.get("rejected_orders"),
                "state_writer_acks_summary": acks, "followup_triggers": report.get("followup_triggers"),
                "error": report.get("error"), "release_status": report.get("release_status"),
            }
            timing = {k: report[k] for k in ("turn", "agent", "model", "thinking", "held_seconds", "steps_executed",
                                             "release_status", "timing", "error") if k in report}
            timing.update({"faction_key": fk, "recorded_at_unix": now, "watch_id": watch_id})
            if report.get("draft_status"):
                timing["draft"] = report["draft_status"]
            if report.get("planning"):
                timing["model_calls"] = [{k: item[k] for k in ("role", "step", "seconds", "usage", "prompt_bytes", "drafted", "kept",
                                                             "changed", "draft_seconds") if k in item}
                                         for item in report["planning"] if isinstance(item, dict)]
            with io_lock:
                turns_logged.append(row)
                with turn_logs_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
                with timing_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(timing, ensure_ascii=False, default=str) + "\n")

        def watcher() -> None:
            try:
                wt.watch_turns(
                    agent=plan.ai.agent, model=plan.ai.model, thinking=plan.ai.thinking,
                    faction_key=primary, player_faction_key=player, prompt_file=primary_prompt,
                    memory_file=memory_dir / f"{primary}.json", additional_factions=additional,
                    ai_settings_by_faction=ai_map, chat_dir=chat_dir, max_steps=plan.max_steps,
                    auto_diplomacy="decline", auto_battle="autoresolve", continue_on_error=True,
                    timeout=plan.timeout,
                    plan_ahead=plan.plan_ahead,
                    imperial_mode=plan.imperial_mode, directed_movement=plan.directed_movement,
                    native_construction=plan.construction == "native",
                    include_faction_lore=config.INCLUDE_FACTION_LORE,
                    on_turn_fn=on_turn, on_event_fn=on_event, on_audit_fn=on_audit, stop_event=watcher_stop,
                )
            except Exception as exc:  # noqa: BLE001
                import traceback
                _log(label, f"WATCHER EXCEPTION: {exc!r}\n{traceback.format_exc()}")
                first_armed.set()

        if plan.native:
            _log(label, "Native baseline: no watcher, Attila's own AI plays every faction.")
        else:
            w_thread = threading.Thread(target=watcher, daemon=True)
            w_thread.start()
            if not first_armed.wait(timeout=120.0):
                raise RuntimeError("Timed out waiting for the watcher to arm its turn holds")
            _log(label, f"Watcher armed for {list(plan.factions)}.")

        current_turn = start_turn
        end_turn_timings: list[dict[str, Any]] = []
        block_t0 = time.monotonic()
        last_state: dict[str, Any] | None = init_state
        for step in range(plan.turns):
            if current_turn >= plan.target_turn:
                _log(label, f"Reached target turn {plan.target_turn}; stopping.")
                break
            if w_thread is not None and not w_thread.is_alive():
                _log(label, "The watcher stopped unexpectedly; stopping so no turns run without the LLM.")
                break
            if step > 0:
                _enforce_observer_peace(player, label, state=last_state)
                time.sleep(max(0.0, plan.player_seconds))  # a person needs time for their own turn
            t0 = time.monotonic()
            _log(label, f"--- End Turn {step + 1}/{plan.turns} (from turn {current_turn}) ---")
            try:
                res = et_mod.run_end_turn(confirm_warning=True, auto_diplomacy="decline", auto_dilemma="last",
                                          auto_battle="autoresolve", timeout_s=plan.end_turn_timeout,
                                          poll_interval_s=0.8)
            except TimeoutError as exc:
                _log(label, f"End Turn timed out ({exc}); checking for a cutscene...")
                _skip_movie_if_paused(label)
                time.sleep(3.0)
                try:
                    post = lc_mod.read_campaign_state(timeout_s=45.0)
                    if int(post.get("turn") or 0) > current_turn:
                        res = {"status": "completed", "state_reader": post}
                    else:
                        res = _force_end_turn_and_wait(current_turn, plan.end_turn_timeout)
                except Exception as exc2:  # noqa: BLE001
                    res = {"status": "timeout", "error": f"{exc} | after_escape: {exc2}"}
            status = str(res.get("status") or "")
            if status == "blocked" and res.get("reason") == "button_end_turn_state_inactive":
                # Attila / MK 1212 can still be in FactionTurnStart animations or spawning a start-of-turn popup.
                _log(label, "End Turn button inactive (possible FactionTurnStart transition); waiting 6s and retrying...")
                _skip_movie_if_paused(label)
                time.sleep(6.0)
                res = et_mod.run_end_turn(confirm_warning=True, auto_diplomacy="decline", auto_dilemma="last",
                                          auto_battle="autoresolve", timeout_s=plan.end_turn_timeout,
                                          poll_interval_s=0.8)
                status = str(res.get("status") or "")
            if status in ("blocked", "blocked_after_click", "turn_did_not_advance_button_state_inactive"):
                # Known ATTILA edge case: inactive End Turn button with no visible popup.
                _log(label, f"End Turn returned {status}; recovering with force_end_turn...")
                _skip_movie_if_paused(label)
                res = _force_end_turn_and_wait(current_turn, plan.end_turn_timeout)
                status = str(res.get("status") or "")
            elif status == "timeout":
                _skip_movie_if_paused(label)
                time.sleep(2.0)

            elapsed = round(time.monotonic() - t0, 2)
            end_turn_timings.append({"step": step + 1, "from_turn": current_turn, "status": status,
                                     "elapsed_s": elapsed, "new_turn": (res.get("state_reader") or {}).get("turn")})
            _log(label, f"End Turn {step + 1} finished: status={status}, elapsed={elapsed}s")
            if status != "completed":
                _log(label, f"Stopping on a non-completed End Turn: {res}")
                break

            state = res.get("state_reader")
            if not isinstance(state, dict) or not state.get("factions"):
                try:
                    state = lc_mod.read_campaign_state(timeout_s=45.0)
                except TimeoutError:
                    _skip_movie_if_paused(label)
                    time.sleep(2.5)
                    state = lc_mod.read_campaign_state(timeout_s=45.0)
            last_state = state
            observed_turn = state.get("turn")
            if not isinstance(observed_turn, int) or observed_turn != current_turn + 1:
                raise RuntimeError(f"Unexpected turn readback after turn {current_turn}: {observed_turn!r}")
            if state.get("player_faction") != player:
                raise RuntimeError("The campaign observer changed during the test.")
            current_turn = observed_turn
            end_turn_timings[-1]["new_turn"] = observed_turn
            _save_snapshot(state, plan.factions, snapshots_dir)
            auto_save = save_dir / "auto_save.save"
            if auto_save.is_file():
                ckpt = checkpoints_dir / f"turn_{current_turn - 1:03d}.save"
                shutil.copy2(auto_save, ckpt)
                _log(label, f"Saved checkpoint {ckpt.name}.")

        exported = _export_final_save(plan, checkpoints_dir, save_dir) if plan.export_final_save else None
        held = [float(r["held_seconds"]) for r in turns_logged if r.get("held_seconds") is not None]
        summary = {
            "label": label, "world": plan.world, "watch_id": watch_id, "native": plan.native,
            "imperial_mode": plan.imperial_mode, "directed_movement": plan.directed_movement,
            "construction": plan.construction, "exported_save": exported,
            "plan_ahead": plan.plan_ahead,
            "ai": {"agent": plan.ai.agent, "model": plan.ai.model, "thinking": plan.ai.thinking},
            "factions": list(plan.factions), "start_turn": start_turn, "end_turn": current_turn,
            "end_turns_completed": sum(1 for e in end_turn_timings if e["status"] == "completed"),
            "end_turns_requested": plan.turns, "total_wall_s": round(time.monotonic() - block_t0, 2),
            "ai_turns_logged": len(turns_logged),
            "total_valid_orders": sum(len(r.get("valid_orders") or []) for r in turns_logged),
            "total_rejected_orders": sum(len(r.get("rejected_orders") or []) for r in turns_logged),
            "total_errors": sum(1 for r in turns_logged if r.get("error")),
            "avg_held_s": round(sum(held) / len(held), 2) if held else 0.0,
            "end_turn_timings": end_turn_timings,
        }
        block_summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
        _log(label, f"BLOCK SUMMARY: {json.dumps(summary)}")
        expected = min(plan.turns, max(0, plan.target_turn - start_turn))
        completed = summary["end_turns_completed"]
        return 0 if completed == expected and completed > 0 and not summary["total_errors"] else 1
    finally:
        watcher_stop.set()
        if w_thread is not None:
            w_thread.join(timeout=45.0)
        _kill_attila()  # only the test's own Attila: an already-running one was refused or closed above
        if hashes is not None:
            _restore_protected(save_dir, plan.game_root, backup_dir, hashes, label)
        plan.disposable_save.unlink(missing_ok=True)
        _log(label, f"Cleaned up {plan.disposable_save.name}.")
        config.STRATEGIC_THINKING = orig_strategic_thinking
        sys.stdout, sys.stderr = orig_stdout, orig_stderr
        log_fh.close()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Silent, resumable live test of LLM factions in Total War: ATTILA.")
    p.add_argument("--world", required=True, choices=sorted(WORLDS), help="Preset: base save, observer, LLM factions.")
    p.add_argument("--turns", type=int, default=5, help="End Turns in this block (default 5).")
    p.add_argument("--target-turn", type=int, default=51, help="Never go past this campaign turn (default 51).")
    start = p.add_mutually_exclusive_group()
    start.add_argument("--fresh", action="store_true", help="Start from the base save and clear this run's memory and logs.")
    start.add_argument("--restore-latest", action="store_true", help="Continue from this run's latest checkpoint.")
    p.add_argument("--label", help="Run name / output folder (default: the world name).")
    p.add_argument("--base-save", help="Save file name in your Attila save folder (overrides the preset).")
    p.add_argument("--player-faction", help="Observer faction key of that save (overrides the preset).")
    p.add_argument("--factions", help="Comma-separated LLM faction keys (overrides the preset).")
    p.add_argument("--agent", choices=config.AGENTS, help=f"AI app for all LLM factions (default {config.AGENT}).")
    p.add_argument("--model", help="Model name (default: config default for the default app, else the app's default).")
    p.add_argument("--thinking", help="Thinking level, e.g. none/low/medium/high.")
    p.add_argument("--prompt", help=f"Personality prompt file in ai_agent/faction_ai/prompts (default {DEFAULT_PROMPT}).")
    p.add_argument("--prompt-for", action="append", metavar="FACTION=FILE",
                   help="Personality prompt file for one faction (repeatable); others use --prompt.")
    p.add_argument("--used-mods", help="'keep' (current mod list), 'empty' (vanilla) or a used_mods.txt file to apply.")
    p.add_argument("--max-steps", type=int, default=config.MAX_TURN_STEPS, help="Re-plans per turn, 1-3 (default 3).")
    p.add_argument("--ai", action="append", metavar="FACTION=agent:model:thinking",
                   help="AI for one faction (repeatable); the others use --agent/--model/--thinking.")
    p.add_argument("--plan-ahead", choices=config.PLAN_AHEAD_MODES, default=config.PLAN_AHEAD,
                   help="Draft turns early and correct army orders at the faction's own turn, or plan at that turn (off).")
    p.add_argument("--strategic-thinking", default=config.STRATEGIC_THINKING, help="Thinking level of the strategist.")
    p.add_argument("--memory-from", metavar="DIR",
                   help="With --fresh: start from a copy of the faction memory files in this folder.")
    p.add_argument("--player-seconds", type=float, default=0.0,
                   help="Stay this long in the observer's turn before each later End Turn (for --plan-ahead early).")
    p.add_argument("--timeout", type=float, default=config.TIMEOUT_S,
                   help=f"Per model call timeout in seconds (default {config.TIMEOUT_S:g}).")
    p.add_argument("--end-turn-timeout", type=float, default=900.0, help="Per End Turn timeout in seconds.")
    p.add_argument("--native", action="store_true",
                   help="Baseline: Attila's own AI plays everything (no LLM); --factions are only tracked in snapshots.")
    p.add_argument("--imperial-mode", choices=("auto", "full", "hybrid", "council"),
                   help=f"Large-empire mode for LLM factions (default: config, {config.IMPERIAL_MODE}).")
    p.add_argument("--construction", choices=config.CONSTRUCTION_MODES, default=config.CONSTRUCTION_MODE,
                   help="Who builds in LLM factions' cities: llm (default) or native (Attila's own AI).")
    p.add_argument("--no-directed-movement", action="store_true",
                   help="Turn off multi-turn army movement goals (on by default, like the app).")
    p.add_argument("--export-final-save", metavar="NAME.save",
                   help="After the block, copy the latest checkpoint into Attila's save folder under this name.")
    p.add_argument("--kill-running", action="store_true", help="Close an already running Attila instead of refusing.")
    p.add_argument("--dry-run", action="store_true", help="Only show the plan and problems; launch nothing.")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    plan = build_plan(args)
    print(_describe(plan))
    if plan.problems:
        print("\nProblems:\n  - " + "\n  - ".join(plan.problems), file=sys.stderr)
        return 2
    if args.dry_run:
        if not lc_mod.is_process_running("steam.exe"):
            print("Start Steam and sign in before launching ATTILA.", file=sys.stderr)
            return 2
        print("\nDry run: everything looks ready. Nothing was launched or changed.")
        return 0
    return run(plan, kill_running=args.kill_running)


if __name__ == "__main__":
    raise SystemExit(main())
