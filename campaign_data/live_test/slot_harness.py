"""Live saved-value and launcher slot checks against disposable MK 1212 saves."""
from __future__ import annotations

import argparse
import contextlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import threading
from uuid import uuid4

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from campaign_data.live_test import run_live_test as live
from campaign_data.launcher import campaign_slots, profiles, worker


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--watcher-model", help="Run the five-turn watcher and rollback scenarios using this Codex model.")
    parser.add_argument("--thinking", default="low")
    parser.add_argument("--peace-probe", action="store_true", help="Exercise a real human-to-AI peace offer and reload.")
    parser.add_argument("--peace-resume", type=Path, help="Reuse a prior scratch peace-probe checkpoint and AI memory.")
    parser.add_argument("--peace-gold", type=int, default=0,
                        help="Positive values pass offer_gold to the native writer; negatives pass demand_gold.")
    args = parser.parse_args()
    if args.peace_probe and not args.watcher_model:
        parser.error("--peace-probe requires --watcher-model")
    if (args.peace_resume or args.peace_gold) and not args.peace_probe:
        parser.error("--peace-resume and --peace-gold require --peace-probe")
    launch, writer = live.lc_mod, live.sw_write
    if launch.is_attila_running():
        raise RuntimeError("Close the existing Attila session before running this harness.")
    game_root = launch.detect_game_root()
    save_dir = launch.default_save_dir()
    mods = launch.parse_used_mods(game_root / "used_mods.txt", game_root)
    if not mods["valid"] or (mods.get("mods") or [None])[0] != "1-1212scripts.pack":
        raise RuntimeError("The live slot harness requires the MK 1212 mod list.")
    french = save_dir / "Kingdom of France 1212 AD .save"
    english = save_dir / "AI_TEST.save"
    for base in (french, english):
        if not base.is_file():
            raise FileNotFoundError(base)

    label = "campaign_slots_" + uuid4().hex[:8]
    run_dir = REPO / "campaign_data/live_test/runs" / label
    run_dir.mkdir(parents=True)
    evidence = run_dir / "slots.jsonl"
    log_lock = threading.Lock()

    def log(event, **fields):
        row = {"event": event, **fields}
        with log_lock:
            print(json.dumps(row, default=str), flush=True)
            append(evidence, row)

    backups = run_dir / "backups"
    hashes = live._backup_protected(save_dir, game_root, backups, label)
    protected = {name: save_dir / name for name in ("auto_save.save", "Quick Save.save")}
    protected["used_mods.txt"] = game_root / "used_mods.txt"
    disposable = save_dir / f"AI_TEST_{label}.save"
    proc = None
    raw = profiles.builtin_profile("mk1212")
    raw.update(name="slot-probe", game_root=str(game_root), save_dir=str(save_dir), watched=["mk_fact_scotland"])
    if args.peace_probe:
        raw["watched"] = ["mk_fact_toulouse"]
    if args.watcher_model:
        raw.update(ai={"agent": "codex", "model": args.watcher_model, "thinking": args.thinking},
                   factions={}, interactive=False, auto_diplomacy="decline", auto_battle="autoresolve")
    profile = profiles.resolve_profile(raw)
    folder = profile.folder(run_dir)
    source_hashes = {base: live._sha256(base) for base in (french, english)}

    def close_game() -> None:
        nonlocal proc
        if proc is not None:
            if proc.poll() is None:
                proc.kill()
            code = proc.wait(timeout=20)
            log("game_closed", pid=proc.pid, exit_code=code)
            proc = None

    def load(source: Path, expected_player: str, expected_turn: int | None = None):
        nonlocal proc
        close_game()
        if launch.is_attila_running():
            raise RuntimeError("Another Attila process started.")
        shutil.copy2(source, disposable)
        writer.enable_serialized_writes(True, ack_timeout_s=12.0)
        for stale in ("command.json", "diplomacy_request.json", "diplomacy_response.json"):
            (writer.DEFAULT_COMMAND_PATH.parent / stale).unlink(missing_ok=True)
        cmd = launch.build_launch_command(game_root, disposable)
        proc = subprocess.Popen(cmd, cwd=game_root,
                                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
        state = {}

        def read():
            state.update(launch.read_campaign_state(timeout_s=45))
            return state

        launch.wait_for_campaign_ready(timeout_s=180, process=proc, read_state_fn=read)
        log("campaign_ready", source=source.name, pid=proc.pid, campaign=state.get("campaign_name"),
            player=state.get("player_faction"), turn=state.get("turn"),
            fingerprint_regions=len(campaign_slots.region_fingerprint(state)))
        assert state["campaign_name"] == "main_attila"
        assert state["player_faction"] == expected_player
        assert expected_turn is None or state["turn"] == expected_turn
        profiles.validate_roster(profile, state)
        return state

    def bind(state, *, unavailable=False):
        events = []
        def emit(event, **fields):
            log(event, **fields)
            if event == "campaign_slot":
                events.append(fields)

        session = worker.SessionWorker(emit, data_dir=run_dir)
        with worker.bridge_lock(run_dir):
            with contextlib.closing(worker.GameProcess(game_root, proc.pid)) as process:
                session.process = process
                before = session._saved_value_command({"type": "get_saved_value", "key": campaign_slots.CAMPAIGN_ID_KEY})
                log("get_before", receipt=before)
                if unavailable:
                    # Inject a read timeout in the launcher only. The real writer stays active for readback.
                    real_read, real_write = session._read_campaign_id, session._write_campaign_id
                    def timeout():
                        raise TimeoutError("simulated bridge read timeout")
                    session._read_campaign_id, session._write_campaign_id = timeout, lambda _cid: False
                session._bind_campaign_memory(profile, state)
                if unavailable:
                    session._read_campaign_id, session._write_campaign_id = real_read, real_write
                after = session._read_campaign_id()
                log("get_after", value=after)
        slot = events[-1]
        if not unavailable:
            assert after == slot["campaign_id"], (before, after, slot)
        return slot

    def advance(state, name, *, watcher=False, protect_observer=True):
        autosave = save_dir / "auto_save.save"
        before_time = autosave.stat().st_mtime_ns if autosave.exists() else 0
        if protect_observer:
            live._enforce_observer_peace(state["player_faction"], label, lock_war=True)
        result = live.et_mod.run_end_turn(confirm_warning=True, auto_diplomacy="decline",
                                          auto_dilemma="last", auto_battle="autoresolve",
                                          timeout_s=600.0 if watcher else 150.0, poll_interval_s=0.8)
        log("end_turn", status=result.get("status"), turn=live.lc_mod.read_campaign_state(timeout_s=25)["turn"])
        assert result.get("status") == "completed", result
        assert autosave.stat().st_mtime_ns > before_time, "The game did not write a new autosave."
        checkpoint = run_dir / name
        shutil.copy2(autosave, checkpoint)
        log("checkpoint", file=name, sha256=live._sha256(checkpoint))
        return checkpoint

    def mark(name: str):
        for item in ("memory", "chat"):
            (folder / item).mkdir(exist_ok=True)
            (folder / item / "slot-marker").write_text(name, encoding="utf-8")
        for item in ("turn-audit.jsonl", "turn-timing.jsonl"):
            (folder / item).write_text(json.dumps({"slot": name}) + "\n", encoding="utf-8")

    def contents(root, name: str):
        assert all((root / item / "slot-marker").read_text(encoding="utf-8") == name for item in ("memory", "chat"))
        assert all(json.loads((root / item).read_text(encoding="utf-8"))["slot"] == name
                   for item in ("turn-audit.jsonl", "turn-timing.jsonl"))
        assert (root / "fingerprints.json").is_file()
        log("slot_contents", slot=name, relative_path=root.relative_to(run_dir).as_posix(), verified=True)

    @contextlib.contextmanager
    def watching():
        armed = threading.Event()
        wake = threading.Event()
        reports = []
        errors = []

        def emit(event, **fields):
            if event in {"hold_armed", "campaign_slot", "turn_report", "diplomacy_decision", "session", "error"}:
                log(event, **fields)
            if event == "hold_armed":
                armed.set()
                wake.set()
            elif event == "turn_report":
                reports.append(fields)

        session = worker.SessionWorker(emit, data_dir=run_dir)

        def attach():
            try:
                session._start("attach", profile)
            except Exception as exc:
                errors.append(exc)
            finally:
                wake.set()

        thread = threading.Thread(target=attach, daemon=True)
        thread.start()
        try:
            if not wake.wait(120) or not armed.is_set():
                raise RuntimeError(f"Launcher watcher did not arm: {errors}")
            yield reports
        finally:
            session.stop.set()
            thread.join(75)
            if thread.is_alive():
                raise RuntimeError("Watcher did not stop.")
            if session.recovery:
                session._recover()
            session._cleanup_session()
            log("watcher_joined", errors=[str(error) for error in errors])
        if errors:
            raise RuntimeError(f"Launcher watcher failed: {errors}")

    def run_watcher_scenarios():
        faction = profile.factions[0].key
        memory_file = folder / "memory" / f"{faction}.json"
        state = load(french, "mk_fact_france", 1)
        with watching() as reports:
            for turn in range(1, 6):
                advance(state, f"turn_{turn:03}.save", watcher=True)
                latest = reports[-1]
                assert len(reports) == turn and latest["turn"] == turn, reports
                assert not latest["error"] and latest["planning"], latest
                state = launch.read_campaign_state(timeout_s=45)
        before = json.loads(memory_file.read_text(encoding="utf-8"))
        assert before["last_turn"] == 5 and "1" in before["_turn_checkpoints"], before["last_turn"]
        cid = campaign_slots.load_index(folder)["active"]
        assert {str(turn) for turn in range(1, 6)} <= set(
            json.loads((folder / "fingerprints.json").read_text(encoding="utf-8"))
        )
        log("scenario", name="five real Codex turns and fingerprints", passed=True,
            campaign_id=cid, reports=len(reports))

        state = load(run_dir / "turn_002.save", "mk_fact_france", 2)
        fallback = bind(state, unavailable=True)
        assert (fallback["how"], fallback["campaign_id"], fallback["id_in_save"]) == ("fingerprint", cid, False), fallback
        log("scenario", name="fingerprint fallback against a real save with injected bridge failure", passed=True)
        with watching() as replay:
            advance(state, "replayed_turn_002.save", watcher=True)
            assert len(replay) == 1 and replay[0]["turn"] == 2 and not replay[0]["error"], replay
        after = json.loads(memory_file.read_text(encoding="utf-8"))
        assert campaign_slots.load_index(folder)["active"] == cid
        assert after["last_turn"] == 2 and set(after["_turn_checkpoints"]) == {"1", "2"}
        assert after["_turn_checkpoints"]["1"] == before["_turn_checkpoints"]["1"]
        log("scenario", name="same-slot rollback three turns", passed=True,
            before_turn=before["last_turn"], after_turn=after["last_turn"], checkpoint_1_preserved=True)

    def run_peace_probe():
        human, faction = "mk_fact_france", profile.factions[0].key
        memory_file = folder / "memory" / f"{faction}.json"

        def at_war(state) -> bool:
            observer = next(record for record in state["factions"] if record["key"] == human)
            return faction in observer.get("at_war_with", [])

        if args.peace_resume:
            prior = args.peace_resume.resolve(strict=True)
            test_runs = (REPO / "campaign_data/live_test/runs").resolve()
            if prior.parent != test_runs or not prior.name.startswith("campaign_slots_"):
                raise ValueError("--peace-resume requires a scratch campaign slot run.")
            checkpoint = run_dir / "before_peace.save"
            shutil.copy2(prior / checkpoint.name, checkpoint)
            state = load(checkpoint, human, 1)
            assert bind(state)["how"] == "saved_id_new"
            memory_file.parent.mkdir(exist_ok=True)
            shutil.copy2(prior / memory_file.relative_to(run_dir), memory_file)
            log("resumed_peace_probe", source=prior.name, checkpoint_sha256=live._sha256(checkpoint))
        else:
            state = load(french, human, 1)
            assert at_war(state), "The source save must start at war with the watched faction."
            with watching() as reports:
                checkpoint = advance(state, "before_peace.save", watcher=True, protect_observer=False)
                assert len(reports) == 1 and not reports[0]["error"] and reports[0]["planning"], reports
            state = load(checkpoint, human, 1)
        assert at_war(state), "The reload checkpoint must still be at war."
        before = json.loads(memory_file.read_text(encoding="utf-8"))
        assert before["last_turn"] == 1 and "1" in before["_turn_checkpoints"]
        with watching():
            cmd = writer.build_command([{
                "type": "propose_deal", "faction_key": human, "target_faction_key": faction,
                "actions": ["peace"], "offer_gold": max(0, args.peace_gold),
                "demand_gold": max(0, -args.peace_gold),
            }], turn_phase="immediate", lite_snap=True)
            writer.write_command(cmd)
            result = writer.wait_for_result(cmd["command_id"], timeout_s=90)
            log("peace_offer", receipt=result.get("actions"))
            assert result["actions"][0]["ok"], "The game or model declined the peace offer."
            peaceful = launch.read_campaign_state(timeout_s=45)
            assert peaceful["turn"] == 1 and not at_war(peaceful), "The game did not apply the peace on T1."
            accepted = json.loads(memory_file.read_text(encoding="utf-8"))
            pending = accepted.pop("accepted_offers_unconfirmed")
            before.pop("accepted_offers_unconfirmed", None)
            assert accepted == before, "The between-turn offer changed the faction's completed-turn memory."
            assert any(deal["proposer"] == human and "peace" in deal["actions"] for deal in pending)
            def treasuries(snapshot):
                return {item["key"]: item["treasury"] for item in snapshot["factions"] if item["key"] in (human, faction)}

            before_gold, after_gold = treasuries(state), treasuries(peaceful)
            log("peace_applied", turn=peaceful["turn"], faction_memory_unchanged=True, pending=pending,
                treasury_before=before_gold, treasury_after=after_gold)
            assert after_gold[human] == before_gold[human] - args.peace_gold, "Wrong French payment direction."
            assert after_gold[faction] == before_gold[faction] + args.peace_gold, "Wrong Toulouse payment direction."

        reloaded = load(checkpoint, human, 1)
        assert at_war(reloaded), "Reloading the same turn did not restore the war."
        log("peace_reloaded", turn=reloaded["turn"], war_restored=True)
        with watching() as replay:
            advance(reloaded, "after_peace_reload.save", watcher=True, protect_observer=False)
            assert len(replay) == 1 and not replay[0]["error"], replay
        after = json.loads(memory_file.read_text(encoding="utf-8"))
        history = [line for line in after["recent_history"] if "NOT in effect" in line and human in line]
        assert history and not after["accepted_offers_unconfirmed"], after["recent_history"]
        log("scenario", name="same-turn accepted peace undone by reload", passed=True, history=history)

    try:
        if args.peace_probe:
            run_peace_probe()
            return
        if args.watcher_model:
            run_watcher_scenarios()
            return
        state = load(french, "mk_fact_france", 1)
        a = bind(state)
        assert a["how"] == "new", a
        mark("A")
        state = load(a_save := advance(state, "campaign_a.save"), "mk_fact_france")
        resumed = bind(state)
        assert (resumed["campaign_id"], resumed["how"], resumed["swapped"]) == (a["campaign_id"], "saved_id", False)
        contents(folder, "A")
        log("scenario", name="saved-value round trip and reattach", passed=True)

        state = load(french, "mk_fact_france", 1)
        b = bind(state)
        assert b["how"] == "new" and b["campaign_id"] != a["campaign_id"] and b["swapped"]
        assert not (folder / "memory").exists()
        contents(folder / "campaigns" / a["campaign_id"], "A")
        mark("B")
        b_save = advance(state, "campaign_b.save")
        state = load(a_save, "mk_fact_france")
        assert bind(state)["campaign_id"] == a["campaign_id"]
        contents(folder, "A")
        contents(folder / "campaigns" / b["campaign_id"], "B")
        state = load(b_save, "mk_fact_france")
        assert bind(state)["campaign_id"] == b["campaign_id"]
        contents(folder, "B")
        contents(folder / "campaigns" / a["campaign_id"], "A")
        log("scenario", name="restart the same faction and switch A to B and back", passed=True)

        state = load(english, "mk_fact_england", 1)
        c = bind(state)
        assert c["how"] == "new" and c["campaign_id"] not in (a["campaign_id"], b["campaign_id"])
        assert not (folder / "memory").exists()
        state = load(a_save, "mk_fact_france")
        assert bind(state)["campaign_id"] == a["campaign_id"]
        contents(folder, "A")
        log("scenario", name="different player faction and return", passed=True)

        degraded = bind(state, unavailable=True)
        assert not degraded["id_in_save"]
        log("scenario", name="bridge failure still attaches", passed=True, selection=degraded["how"])
    finally:
        try:
            close_game()
            assert not launch.is_attila_running(), "Attila is still running after the test."
            live._restore_protected(save_dir, game_root, backups, hashes, label)
            for name in protected.keys() - hashes.keys():
                protected[name].unlink(missing_ok=True)
            restored = {name: live._sha256(protected[name]) == digest for name, digest in hashes.items()}
            originals_ok = all(live._sha256(path) == digest for path, digest in source_hashes.items())
            log("teardown", protected=restored, sha256_ok=all(restored.values()), source_saves_ok=originals_ok)
            assert all(restored.values()) and originals_ok
        finally:
            disposable.unlink(missing_ok=True)
            writer.enable_serialized_writes(False)
            log("disposable_removed", path=disposable.name, removed=not disposable.exists())


def append(path: Path, row: dict) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, default=str) + "\n")


if __name__ == "__main__":
    main()
