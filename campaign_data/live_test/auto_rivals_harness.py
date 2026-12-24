"""Live check of automatic rivals: the real launcher controller and worker on a disposable save.

`--list A.save B.save` loads each save and prints its AI factions (to find ones that get destroyed).
`--save A.save --turns N` plays N turns the way the app does and records every roster change.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import threading
import time

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
import app_paths

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--label", required=True, help="Output folder below campaign_data/live_test/runs/.")
parser.add_argument("--list", nargs="+", type=Path)
parser.add_argument("--save", type=Path)
parser.add_argument("--mods", default="empty", help="'empty' (vanilla) or a used_mods.txt that fits the saves.")
parser.add_argument("--turns", type=int, default=3)
parser.add_argument("--mode", choices=("simple", "advanced"), default="simple")
parser.add_argument("--count", type=int, default=3)
parser.add_argument("--first-rivals", default="", help="Comma-separated factions this campaign 'already had'.")
parser.add_argument("--model", default="haiku")
parser.add_argument("--thinking", default="low")
parser.add_argument("--pause-resume", action="store_true", help="Pause and resume the AI before the last turn.")
parser.add_argument("--reattach", action="store_true", help="Stop the AI at the end, start it again and expect the same rivals.")
args = parser.parse_args()

RUN = REPO / "campaign_data/live_test/runs" / args.label
RUN.mkdir(parents=True, exist_ok=True)
app_paths.launcher_data_dir = lambda: RUN / "launcher"  # keep the player's own profiles and memory out of the test
(RUN / "launcher").mkdir(exist_ok=True)
shutil.copy2(REPO / "campaign_data/launcher/model_cache.json", RUN / "launcher/model_cache.json")

from campaign_data.live_test import run_live_test as live  # noqa: E402
from campaign_data.launcher import campaign_slots, profiles, simple_mode, web_app, worker  # noqa: E402

launch, writer = live.lc_mod, live.sw_write
LOG = (RUN / "events.jsonl").open("a", encoding="utf-8")
QUIET = {"factions", "preflight", "hold_armed", "chat_history", "turn_timing", "background_strategy_timing"}
lock = threading.Lock()


def log(event: str, **fields) -> None:
    with lock:
        LOG.write(json.dumps({"event": event, "time": time.time(), **fields}, default=str) + "\n")
        LOG.flush()
        if event not in QUIET:
            print(time.strftime("%H:%M:%S"), event, json.dumps(fields, default=str)[:420], flush=True)


real_preflight = worker.preflight


def preflight(profile, *, starting):
    """The test runs on whatever bridge is installed (it may be a newer local build), so its version is not checked."""
    env, checks = real_preflight(profile, starting=starting)
    for check in checks:
        if check["label"] in ("Writer DLL", "Reader and writer campaign scripts") and not check["ok"]:
            log("bridge_check_skipped", **check)
            check["ok"] = True
    return env, checks


worker.preflight = preflight


class InProcessClient:
    """The launcher's worker, on a thread of this process so the test can read the bridge too."""

    process = None

    def __init__(self) -> None:
        self.events: queue.Queue = queue.Queue()
        self.worker = worker.SessionWorker(self._emit, data_dir=profiles.DATA_DIR)
        self.thread = threading.Thread(target=self.worker.run, daemon=True)
        self.thread.start()

    def _emit(self, event: str, **fields) -> None:
        log(event, **fields)
        self.events.put({"event": event, **fields})

    def send(self, command: dict) -> None:
        self.worker.accept(json.loads(json.dumps(command)))


def load_game(source: Path, game_root: Path, save_dir: Path) -> tuple[subprocess.Popen, dict]:
    disposable = save_dir / "AI_TEST_AUTO_RIVALS.save"
    shutil.copy2(source, disposable)
    writer.enable_serialized_writes(True, ack_timeout_s=12.0)
    for stale in ("command.json", "diplomacy_request.json", "diplomacy_response.json"):
        (writer.DEFAULT_COMMAND_PATH.parent / stale).unlink(missing_ok=True)
    proc = subprocess.Popen(launch.build_launch_command(game_root, disposable), cwd=game_root,
                            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    try:
        launch.wait_for_campaign_ready(timeout_s=240, process=proc, read_state_fn=lambda: launch.read_campaign_state(timeout_s=60))
    except BaseException:
        close_game(proc)
        raise
    state = launch.read_campaign_state(timeout_s=45)
    log("loaded", save=source.name, turn=state["turn"], player=state["player_faction"],
        living=len(profiles.faction_choices(state)))
    return proc, state


def close_game(proc: subprocess.Popen | None) -> None:
    if proc is not None and proc.poll() is None:
        proc.kill()
        proc.wait(timeout=30)


def roster(state: dict) -> dict[str, tuple[int, int]]:
    living = {c["key"] for c in profiles.faction_choices(state) if not c["is_human"]}
    return {f["key"]: (len(f.get("regions") or []), profiles._faction_size(f)) for f in state["factions"] if f["key"] in living}


def wait_for(what: str, test, timeout: float = 120.0) -> None:
    deadline = time.monotonic() + timeout
    while not test():
        if time.monotonic() > deadline:
            raise TimeoutError(f"Timed out waiting for {what}")
        time.sleep(0.25)


def play(proc: subprocess.Popen, state: dict, game_root: Path, save_dir: Path) -> None:
    web_app.overlay_mod.apply_borderless_attila = lambda: (True, "skipped in the test")
    ai = {"agent": "claude", "model": args.model, "thinking": args.thinking}
    simple_mode.SimpleModeMixin._simple_ai_unlocked = lambda self: dict(ai)
    first = [key for key in args.first_rivals.split(",") if key]
    load_rivals = campaign_slots.load_rivals
    if first:  # only the first read, as if the campaign had stored them; every later one is real
        campaign_slots.load_rivals = lambda folder: [first.pop(0) for _ in range(len(first))] or load_rivals(folder)
    client = InProcessClient()
    ctrl = web_app.WebLauncherController(auto_poll=False, client=client, ui_mode=args.mode)
    with ctrl._lock:
        ctrl._cancel_check_unlocked()
    ctrl.update_settings({"game_root": str(game_root), "save_dir": str(save_dir), "interactive": False,
                          "auto_battle": "autoresolve", "auto_diplomacy": "decline"})
    if args.mode == "simple":
        ctrl.set_simple_options({"count": args.count})
    else:
        ctrl.update_settings(ai)
        ctrl.set_auto_rivals(args.count)
    stop = threading.Event()

    def pump() -> None:
        while not stop.wait(0.1):
            ctrl.drain_events_once()

    threading.Thread(target=pump, daemon=True).start()
    player = state["player_faction"]
    live._enforce_observer_peace(player, args.label, lock_war=True)
    with ctrl._lock:
        ctrl._cancel_check_unlocked()
        ctrl.phase = "idle"
    wait_for("an idle worker", lambda: client.worker.phase == "idle")

    def start() -> None:
        result = ctrl.simple_start() if args.mode == "simple" else ctrl.setup_action("attach")
        log("started", result={k: v for k, v in result.items() if k != "state"})

    start()
    try:
        wait_for("the watcher", lambda: ctrl.phase == "watching" and ctrl.active_courts)
        for step in range(args.turns):
            if args.pause_resume and step == args.turns - 1:
                ctrl.control_action("pause")
                wait_for("the pause", lambda: ctrl.phase == "paused")
                ctrl.control_action("pause")
                wait_for("the resume", lambda: ctrl.phase == "watching")
            time.sleep(12)  # a person also needs a moment before ending the turn; rivals are checked now
            before = launch.read_campaign_state(timeout_s=45)
            alive = roster(before)
            now = list(ctrl.active_courts)
            log("player_turn", turn=before["turn"], playing={k: alive.get(k, "DEAD") for k in now},
                biggest_nearby=[(k, alive[k]) for k in profiles.select_ai_factions(before, 6, "biggest_nearby")],
                saved=campaign_slots.load_rivals(client.worker.profile.folder(profiles.DATA_DIR)), status=ctrl.status)
            assert all(k in alive for k in now), f"A destroyed faction is still on the AI's list: {now}"
            assert len(now) == args.count, now
            live._enforce_observer_peace(player, args.label, state=before)
            result = live.et_mod.run_end_turn(confirm_warning=True, auto_diplomacy="decline", auto_dilemma="last",
                                              auto_battle="autoresolve", timeout_s=900.0, poll_interval_s=0.8)
            log("end_turn", status=result.get("status"), reason=result.get("reason"))
            if result.get("status") != "completed":
                live._force_end_turn_and_wait(before["turn"], 600.0)
        time.sleep(12)
        after = roster(launch.read_campaign_state(timeout_s=45))
        log("finished", playing={k: after.get(k, "DEAD") for k in ctrl.active_courts}, status=ctrl.status,
            shown=(ctrl.get_state()["simple"] or {}).get("rivals"),
            feed=[(e["title"], e["body"]) for e in ctrl.feed_events if "rival" in e["title"].lower() or "Destroyed" in e["body"]])
        if args.reattach:
            before = list(ctrl.active_courts)
            ctrl.control_action("stop")
            wait_for("the stop", lambda: ctrl.phase == "idle" and client.worker.phase == "idle")
            with ctrl._lock:
                ctrl._cancel_check_unlocked()
            start()
            wait_for("the watcher", lambda: ctrl.phase == "watching" and ctrl.active_courts)
            log("reattached", before=before, now=list(ctrl.active_courts))
            assert ctrl.active_courts == before
    finally:
        ctrl.control_action("stop")
        try:
            wait_for("a clean stop", lambda: client.worker.phase == "idle", 90)
        finally:
            log("stopped_cleanly", phase=client.worker.phase, recovery=client.worker.recovery)
            stop.set()


def main() -> None:
    if launch.is_attila_running():
        raise SystemExit("Close Attila first.")
    game_root, save_dir = launch.detect_game_root(), launch.default_save_dir()
    hashes = live._backup_protected(save_dir, game_root, RUN / "backups", args.label)
    proc = None
    try:
        text = "" if args.mods == "empty" else Path(args.mods).read_text(encoding="utf-8")
        (game_root / "used_mods.txt").write_text(text, encoding="utf-8")
        if args.list:
            previous = None
            for source in args.list:
                proc, state = load_game(source, game_root, save_dir)
                now = roster(state)
                (RUN / f"{source.stem}.state.json").write_text(json.dumps(state), encoding="utf-8")
                if previous is not None:
                    log("destroyed", factions={k: v for k, v in previous.items() if k not in now})
                previous = now
                close_game(proc)
        else:
            proc, state = load_game(args.save, game_root, save_dir)
            play(proc, state, game_root, save_dir)
    finally:
        close_game(proc)
        (save_dir / "AI_TEST_AUTO_RIVALS.save").unlink(missing_ok=True)
        live._restore_protected(save_dir, game_root, RUN / "backups", hashes, args.label)


if __name__ == "__main__":
    main()
