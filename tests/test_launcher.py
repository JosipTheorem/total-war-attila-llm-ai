"""Offline launcher, worker, and stop/release regressions."""

from __future__ import annotations

import dataclasses
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

from ai_agent.faction_ai import config, diplomatic_chat, planner
from ai_agent.faction_ai import watch_turns as watcher
from campaign_data.launcher import app, overlay, profiles, worker


def candidate_state(player: str, *factions: str) -> dict:
    return {
        "campaign_name": "main_attila",
        "player_faction": player,
        "turn": 3,
        "factions": [{"key": player, "is_human": True}, *(
            {"key": faction, "is_human": False} for faction in factions
        )],
    }


class ProfileTests(unittest.TestCase):
    def test_preset_and_per_faction_inheritance_do_not_mutate_legacy_defaults(self) -> None:
        original = dict(config.FACTION_AI)
        raw = profiles.builtin_profile()
        raw["ai"] = {"agent": "agy", "model": "global-model", "thinking": "low"}
        raw["factions"]["mk_fact_venice"] = {"model": None}
        raw["factions"]["mk_fact_milan"] = {"inherit_global": True, "thinking": "high"}
        resolved = profiles.resolve_profile(raw)
        venice, milan, *_ = resolved.factions
        self.assertEqual(tuple(faction.key for faction in resolved.factions), profiles.OPTION1_FACTIONS)
        self.assertEqual(venice.ai, config.AISettings("codex", None, "medium"))
        self.assertEqual(milan.ai, config.AISettings("agy", "global-model", "high"))
        self.assertEqual(venice.prompt, config.default_prompt_path(venice.key))
        self.assertEqual(config.FACTION_AI, original)
        self.assertEqual(resolved.emperor_ai, config.AISettings("codex", "gpt-6-luna", "medium"))

    def test_round_trip_saves_backup_and_fresh_roster_validation(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            first, second = folder / "First.save", folder / "Second.save"
            first.write_bytes(b"first")
            second.write_bytes(b"second")
            first.touch()
            raw = {
                **profiles.builtin_profile("custom"),
                "name": "my-campaign",
                "player": config.PLAYER_FACTION_KEY,
                "save_name": first.name,
            }
            raw["save_dir"] = temp
            path = profiles.save_profile(raw, folder)
            self.assertEqual(profiles.load_profile("my-campaign", folder), raw)
            self.assertEqual(path.parent, folder / "profiles")
            self.assertEqual(set(profiles.discover_saves(folder)), {first.name, second.name})
            copy = profiles.backup_selected_save(first, folder / "backups")
            self.assertEqual(copy.read_bytes(), first.read_bytes())
            self.assertTrue(first.exists())
            profile = profiles.resolve_profile(raw)
            state = candidate_state(raw["player"], *raw["watched"])
            self.assertEqual(profiles.validate_roster(profile, state), raw["player"])
            state["factions"][1]["is_human"] = True
            with self.assertRaisesRegex(ValueError, "Watched factions"):
                profiles.validate_roster(profile, state)

    def test_backup_selected_save_rotates_to_latest_n(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            save = root / "Campaign.save"
            backups_dir = root / "backups"
            save.write_bytes(b"save-data")
            created: list[Path] = []
            for idx in range(5):
                with mock.patch("campaign_data.launcher.profiles.time.time_ns", return_value=1000 + idx):
                    created.append(profiles.backup_selected_save(save, backups_dir, keep=3))
            remaining = sorted(p.name for p in backups_dir.glob("*.save"))
            self.assertEqual(remaining, [p.name for p in created[-3:]])

    def test_custom_profile_autodetects_player_and_allows_watching_england(self) -> None:
        raw = profiles.builtin_profile("custom")
        self.assertIsNone(raw["player"])
        resolved = profiles.resolve_profile({**raw, "watched": ["mk_fact_england"]})
        self.assertIsNone(resolved.player)
        self.assertTrue(resolved.include_faction_lore)
        self.assertFalse(profiles.resolve_profile({**raw, "watched": ["mk_fact_england"], "include_faction_lore": False}).include_faction_lore)
        self.assertEqual([f.key for f in resolved.factions], ["mk_fact_england"])
        with self.assertRaisesRegex(ValueError, "already in the watched list"):
            profiles.resolve_profile({**raw, "watched": ["mk_fact_england", "mk_fact_england"]})
        with self.assertRaisesRegex(ValueError, "pins it as the human player"):
            profiles.resolve_profile({**raw, "auto_rivals": 0, "player": "mk_fact_england", "watched": ["mk_fact_england"]})

    def test_invalid_inputs_are_rejected(self) -> None:
        for overrides in (
            {"version": True},
            {"name": "../escape"},
            {"save_name": "../lost.save"},
            {"watched": ["ai", "ai"]},
            {"watched": ["human"], "player": "human", "auto_rivals": 0},
            {"prompt": "../config.py"},
            {"ai": {"agent": "unknown"}},
            {"lock_native_diplomacy": "false"},
            {"strategic_plan_interval": -1},
            {"max_steps": 0},
        ):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                profiles.resolve_profile({**profiles.builtin_profile("custom"), **overrides})

    def test_switchable_feature_toggles_and_defaults(self) -> None:
        self.assertFalse(config.IMPERIAL_COUNCIL_ENABLED)
        self.assertFalse(config.DEBUG_KEEP_BRIDGE_RESULTS)
        self.assertFalse(config.SPECULATIVE_PREPLAN_ENABLED)
        self.assertTrue(config.FAST_POLICY_DIPLOMACY_ENABLED)
        self.assertTrue(config.AGY_GAME_AGENT)
        raw = profiles.builtin_profile("custom")
        resolved = profiles.resolve_profile(raw)
        self.assertFalse(resolved.parallel_fanout)
        self.assertTrue(resolved.borderless_attila)
        self.assertEqual(resolved.memory_limits, profiles.default_memory_limits())
        self.assertTrue(resolved.fast_policy_diplomacy)
        self.assertEqual(resolved.strategic_plan_interval, config.STRATEGIC_PLAN_INTERVAL)
        self.assertEqual(resolved.strategic_thinking, config.STRATEGIC_THINKING)
        self.assertTrue(resolved.strategic_plan_async)
        self.assertEqual(resolved.max_steps, config.MAX_TURN_STEPS)
        self.assertFalse(resolved.debug_order_reasons)
        self.assertFalse(resolved.debug_keep_bridge_results)
        custom = profiles.resolve_profile({
            **raw,
            "imperial_mode": "hybrid",
            "parallel_fanout": True,
            "fast_policy_diplomacy": False,
            "strategic_plan_interval": 7,
            "strategic_thinking": "low",
            "strategic_plan_async": False,
            "max_steps": 2,
            "agy_game_agent": False,  # legacy key from older profiles is ignored
            "debug_order_reasons": True,
            "debug_keep_bridge_results": True,
            "memory_limits": {"max_history": 20, "chat_history_turns": 4},
        })
        self.assertEqual(custom.imperial_mode, "hybrid")
        self.assertTrue(custom.parallel_fanout)
        self.assertEqual(custom.memory_limits["max_history"], 20)
        self.assertEqual(custom.memory_limits["chat_history_turns"], 4)
        self.assertEqual(custom.memory_limits["max_lessons"], config.MAX_LESSONS)
        for bad in ({"max_history": 0}, {"max_lessons": 0}, {"max_history": "10"}, {"unknown": 3}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                profiles.resolve_profile({**raw, "memory_limits": bad})
        self.assertFalse(custom.fast_policy_diplomacy)
        self.assertEqual(custom.strategic_plan_interval, 7)
        self.assertEqual(custom.strategic_thinking, "low")
        self.assertFalse(custom.strategic_plan_async)
        self.assertEqual(custom.max_steps, 2)
        self.assertTrue(custom.debug_order_reasons)
        self.assertTrue(custom.debug_keep_bridge_results)


class WorkerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.output = io.StringIO()
        self.worker = worker.SessionWorker(worker.JsonEvents(self.output), data_dir=self.folder)
        self.worker.profile = profiles.resolve_profile(profiles.builtin_profile("custom"))
        self.worker.player = config.PLAYER_FACTION_KEY
        self.worker.process = mock.Mock()
        self.worker.process.running.return_value = True
        self.worker.phase = "watching"
        self.worker.state_file = self.folder / "state.json"
        self.faction = self.worker.profile.factions[0].key

    def read_line(self, **command) -> None:
        self.worker.accept(json.loads(app.command_line(command)))

    def test_fresh_campaign_archives_all_factions_and_chat_only_once(self) -> None:
        folder = self.worker.profile.folder(self.folder)
        memory = folder / "memory"
        chat = folder / "chat"
        memory.mkdir(parents=True)
        chat.mkdir()
        old_court = memory / "joined_late.json"
        old_court.write_text('{"last_turn": 29}', encoding="utf-8")
        (chat / "previous.json").write_text("{}", encoding="utf-8")
        for log in ("turn-audit.jsonl", "turn-timing.jsonl"):
            (folder / log).write_text('{"turn": 29}\n', encoding="utf-8")
        state = {"campaign_name": "main_attila", "player_faction": self.worker.player, "turn": 1}

        archived = worker.bind_campaign_memory(folder, state, "game1")
        self.assertEqual((archived / "memory" / old_court.name).read_text(encoding="utf-8"), '{"last_turn": 29}')
        self.assertTrue((archived / "chat" / "previous.json").is_file())
        for log in ("turn-audit.jsonl", "turn-timing.jsonl"):
            self.assertEqual((archived / log).read_text(encoding="utf-8"), '{"turn": 29}\n')
            self.assertFalse((folder / log).exists())
        self.assertFalse(memory.exists())
        self.assertFalse(chat.exists())

        memory.mkdir()
        old_court.write_text('{"last_turn": 1}', encoding="utf-8")
        self.assertIsNone(worker.bind_campaign_memory(folder, state, "game1"))
        self.assertIsNone(worker.bind_campaign_memory(folder, {**state, "turn": 6}, "game2"))
        self.assertTrue(old_court.is_file())

        old_court.write_text('{"last_turn": 6}', encoding="utf-8")
        self.assertIsNotNone(worker.bind_campaign_memory(folder, state, "game2"))
        self.assertFalse(old_court.is_file())

    def test_bind_campaign_memory_rotates_old_campaign_archives(self) -> None:
        folder = self.worker.profile.folder(self.folder)
        archive_root = folder / "campaign_archive"
        archive_root.mkdir(parents=True)
        stale = []
        for idx in range(3):
            old_dir = archive_root / f"2026110{idx}-000000-old"
            old_dir.mkdir()
            (old_dir / "turn-audit.jsonl").write_text("{}\n", encoding="utf-8")
            ts = 1_700_000_000 + idx * 10
            os.utime(old_dir, (ts, ts))
            stale.append(old_dir)

        memory = folder / "memory"
        memory.mkdir(parents=True)
        (memory / "mk_fact_england.json").write_text('{"last_turn": 5}', encoding="utf-8")
        state = {"campaign_name": "main_attila", "player_faction": self.worker.player, "turn": 1}

        newest = worker.bind_campaign_memory(folder, state, "fresh-proc", keep_archives=2)
        self.assertIsNotNone(newest)
        kept = {p.name for p in archive_root.iterdir() if p.is_dir()}
        self.assertEqual(kept, {stale[-1].name, newest.name})

    def test_worker_persists_completed_and_interrupted_timings(self) -> None:
        self.worker.process.identity = "test-process"
        folder = self.worker.profile.folder(self.folder)
        folder.mkdir(parents=True)
        span = {"phase": "writer_ack_wait", "start_ms": 10, "duration_ms": 250, "step": 2}
        report = {"turn": 3, "faction_key": self.faction, "timing": [span], "held_seconds": 1.2,
                  "hold_command_id": "hold-3", "prompt": "private prompt fixture"}

        def finish_turn(**kwargs):
            write_audit = kwargs["on_audit_fn"]
            write_audit({"event": "model_request", "faction_key": self.faction, "turn": 3,
                         "hold_command_id": "hold-3", "prompt": report["prompt"]})
            battle = {"event": "CharacterCompletedBattle", "audit_sequence": 2}
            for turn, forces, events in ((3, [{"force_cqi": 22}], [battle]), (4, [], [battle])):
                write_audit({"event": "turn_state", "turn": turn, "faction_key": self.faction,
                             "snapshot": {"faction_found": True, "turn": turn, "forces": forces,
                                          "event_window": {"stream": "game", "dropped": 1, "events": events}}})
            kwargs["on_turn_fn"](report)
            kwargs["on_event_fn"]({"event": "turn_timing", "status": "stopped", "turn": 4,
                                   "faction_key": self.faction, "timing": [span]})
            return {"status": "completed", "release_status": "released"}

        self.worker.profile = dataclasses.replace(self.worker.profile, construction="native")
        with mock.patch.object(watcher, "watch_turns", side_effect=finish_turn) as watch:
            self.worker._watch()
        self.assertIs(watch.call_args.kwargs["native_construction"], True)
        rows = [json.loads(line) for line in (folder / "turn-timing.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([row["turn"] for row in rows], [3, 4])
        self.assertTrue(all(row["timing"] == [span] for row in rows))
        self.assertEqual(rows[1]["status"], "stopped")
        self.assertEqual(rows[0]["game_process"], "test-process")
        self.assertNotIn("prompt", rows[0])
        audit = [json.loads(line) for line in (folder / "turn-audit.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(audit[0]["factions"][0]["key"], self.faction)
        self.assertEqual(audit[1]["hold_command_id"], rows[0]["hold_command_id"])
        self.assertEqual(audit[1]["watch_id"], rows[0]["watch_id"])
        self.assertEqual(audit[1]["prompt"], report["prompt"])
        self.assertEqual(audit[2]["snapshot"]["event_window"]["unseen_events_dropped"], 1)
        self.assertEqual(audit[3]["snapshot"]["event_window"]["events"], [])
        self.assertEqual(audit[3]["forces_missing_since_last_snapshot"], [22])
        self.assertNotIn(report["prompt"], self.output.getvalue())

    def test_pause_stop_and_resume_signals(self) -> None:
        self.read_line(cmd="pause")
        self.assertTrue(self.worker.pause.is_set())
        self.assertEqual(self.worker.phase, "pausing")
        self.worker.phase = "paused"
        self.read_line(cmd="resume")
        self.assertFalse(self.worker.pause.is_set())
        self.assertEqual(self.worker.actions.get_nowait(), {"cmd": "resume"})
        self.read_line(cmd="stop")
        self.assertTrue(self.worker.stop.is_set())
        self.assertEqual(self.worker.phase, "stopping")

    def test_recover_targets_only_the_tracked_session(self) -> None:
        self.worker.recovery = {"hold_commands": {"h-1": self.faction}, "pending_commands": ["p-1"]}
        self.read_line(cmd="recover")
        self.assertTrue(self.worker.pause.is_set())
        self.assertEqual(self.worker.phase, "pausing")
        self.worker.phase = "recovery"
        with mock.patch.object(watcher, "recover_faction_turns", return_value={"status": "executed"}) as recover:
            self.worker._perform(self.worker.actions.get_nowait())
        self.assertEqual(recover.call_args.kwargs["hold_commands"], {"h-1": self.faction})
        self.assertEqual(self.worker.phase, "paused")
        self.assertFalse(self.worker.recovery)
        self.worker.process.close.assert_not_called()

    def test_send_chat_over_jsonl_and_reject_unknown_court(self) -> None:
        commands = io.StringIO(
            app.command_line({"cmd": "send_chat", "faction_key": "unknown", "text": "Wrong court"})
            + app.command_line({"cmd": "send_chat", "faction_key": self.faction, "text": "We seek peace."})
        )
        self.worker.read_commands(commands)
        messages = diplomatic_chat.messages(self.worker.profile.folder(self.folder) / "chat", self.faction)
        self.assertEqual([entry["text"] for _, entry in messages], ["We seek peace."])
        events = [json.loads(line) for line in self.output.getvalue().splitlines()]
        self.assertEqual([event["event"] for event in events], ["error", "chat_sent", "chat_history"])
        self.assertTrue(self.worker.stop.is_set())  # EOF requests cleanup.

    def test_send_chat_rejected_for_faction_eliminated_mid_session(self) -> None:
        raw = profiles.builtin_profile("custom")
        self.worker.profile = profiles.resolve_profile({**raw, "watched": [self.faction, "mk_fact_wales"]})
        others = [{"key": "mk_fact_wales", "is_human": False}]
        self.worker.state_file.write_text(
            json.dumps({"factions": [{"key": config.PLAYER_FACTION_KEY, "is_human": True}, *others]}),
            encoding="utf-8",
        )
        self.read_line(cmd="chat_history", faction_key=self.faction)
        with self.assertRaisesRegex(ValueError, "eliminated"):
            self.read_line(cmd="send_chat", faction_key=self.faction, text="Are you there?")
        events = [json.loads(line) for line in self.output.getvalue().splitlines()]
        dead_events = [e for e in events if e["event"] == "courts_eliminated"]
        self.assertEqual(len(dead_events), 1)  # reported once, not on every poll
        self.assertEqual(dead_events[0]["factions"], [self.faction])
        chat = self.worker.profile.folder(self.folder) / "chat"
        self.assertEqual(diplomatic_chat.messages(chat, self.faction), [])
        self.assertFalse(self.worker.stop.is_set())  # other LLM factions are still alive

    def test_session_stops_when_all_llm_factions_are_eliminated(self) -> None:
        self.worker.state_file.write_text(
            json.dumps({"factions": [{"key": config.PLAYER_FACTION_KEY, "is_human": True}]}), encoding="utf-8",
        )
        self.read_line(cmd="chat_history", faction_key=self.faction)
        events = [json.loads(line) for line in self.output.getvalue().splitlines()]
        dead = next(e for e in events if e["event"] == "courts_eliminated")
        self.assertTrue(dead["all_eliminated"])
        self.assertTrue(self.worker.stop.is_set())
        self.assertEqual(self.worker.phase, "stopping")

    def test_real_worker_pipes_parse_errors_and_shutdown_without_game(self) -> None:
        result = subprocess.run(
            [sys.executable, "-u", "-m", "campaign_data.launcher.worker"],
            cwd=app.REPO_ROOT, input='{"cmd":"unknown"}\n{"cmd":"shutdown"}\n',
            text=True, encoding="utf-8", capture_output=True, timeout=10, check=True,
        )
        events = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual([event["event"] for event in events], ["error"])
        self.assertIn("Unknown worker command", events[0]["error"])

    def test_bridge_lock_refuses_second_owner(self) -> None:
        with worker.bridge_lock(self.folder):
            with self.assertRaisesRegex(RuntimeError, "Another launcher"):
                with worker.bridge_lock(self.folder):
                    self.fail("Both workers acquired the bridge.")
        with worker.bridge_lock(self.folder):
            pass

    def test_fresh_scan_does_not_require_a_watched_roster(self) -> None:
        self.worker.phase = "idle"
        self.read_line(cmd="scan", game_root=str(self.folder))
        with mock.patch.object(self.worker, "_scan_factions") as scan:
            self.worker._perform(self.worker.actions.get_nowait())
        scan.assert_called_once_with(str(self.folder))
        self.assertEqual(self.worker.phase, "idle")


class WatcherControlTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.events = []
        self.stop = threading.Event()
        self.pause = threading.Event()
        self.runner = mock.Mock()
        self.kwargs = {
            "command_path": self.path / "command.json",
            "result_path": self.path / "result.json",
            "check_running": False,
            "lock_native_diplomacy": False,
            "probe_fn": lambda _: ({"turn_number": 3, "is_player_turn": False}, {}),
            "arm_fn": lambda key, **_: (watcher.build_hold_command(key, command_id="hold-3"), {"status": "queued"}),
            "wait_hold_fn": lambda *_a, **_kw: {"status": "held", "hold_result": {"after": {"turn_number": 3}}},
            "wait_phase_fn": lambda *_a, **_kw: {"status": "ready", "snapshot": {"turn_number": 3}},
            "run_turn_fn": self.runner,
            "stop_event": self.stop,
            "pause_event": self.pause,
            "on_event_fn": self.events.append,
        }

    def test_stop_before_planning_dispatch_releases_tracked_turn(self) -> None:
        def on_event(event):
            self.events.append(event)
            if event["event"] == "planning_started":
                self.stop.set()

        self.kwargs["on_event_fn"] = on_event
        with mock.patch.object(watcher, "recover_faction_turns", return_value={"status": "executed"}) as release:
            result = watcher.watch_turns(**self.kwargs)
        self.runner.assert_not_called()
        self.assertEqual(release.call_args.kwargs["held_faction"], config.FACTION_KEY)
        self.assertEqual(release.call_args.kwargs["held_turn"], 3)
        self.assertEqual(release.call_args.kwargs["hold_commands"], {"hold-3": config.FACTION_KEY})
        self.assertEqual(result["release_status"], "released")
        self.assertEqual(result["status"], "stopped")
        self.assertEqual([event["event"] for event in self.events],
                         ["ready", "hold_armed", "turn_held", "planning_started", "turn_timing",
                          "turn_released", "stopped"])
        self.assertEqual(self.events[4]["timing"][0]["phase"], "native_turn_and_preparation_wait")

    def test_stop_during_wait_clears_armed_turn_without_claiming_active_hold(self) -> None:
        def on_event(event):
            if event["event"] == "hold_armed":
                self.stop.set()

        self.kwargs.update(on_event_fn=on_event, wait_hold_fn=watcher.wait_for_hold_trigger)
        with mock.patch.object(watcher, "recover_faction_turns", return_value={"status": "executed"}) as release:
            result = watcher.watch_turns(**self.kwargs)
        self.assertEqual(result["status"], "stopped")
        self.assertIsNone(release.call_args.kwargs["held_faction"])
        self.assertEqual(release.call_args.kwargs["hold_commands"], {"hold-3": config.FACTION_KEY})

    def test_native_failure_after_save_reload_stops_polling_and_does_not_advance(self) -> None:
        probe = mock.Mock(side_effect=[
            ({"turn_number": 4, "is_player_turn": True}, {}),
            watcher.sw_write.NativeBridgeError("native check failed after reload"),
        ])
        self.kwargs.update(
            probe_fn=probe, wait_hold_fn=watcher.wait_for_hold_trigger, interactive=True,
            continue_on_error=True,
        )
        with mock.patch.object(watcher, "recover_faction_turns", return_value={"status": "executed"}) as release:
            result = watcher.watch_turns(**self.kwargs)
        self.assertEqual(probe.call_count, 2)
        self.runner.assert_not_called()
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["release_status"], "released")
        self.assertFalse(release.call_args.kwargs["advance_held_turn"])
        self.assertEqual([event["error"] for event in self.events if event["event"] == "error"],
                         ["native check failed after reload"])

    def test_version_probe_reports_native_cause_without_dumping_the_snapshot(self) -> None:
        ack = {
            "command_id": "failed-version",
            "status": "error",
            "after": {"visible_root_panels": [{"id": "campaign"}], "is_player_turn": True},
            "actions": [{"type": "version", "ok": False, "message":
                         "native check failed (state_writer.dll): prologue mismatch at CAI_RespondToNeg"}],
        }
        command_path = self.path / "command.json"
        result_path = self.path / "result.json"
        result_path.write_text(json.dumps(ack), encoding="utf-8")
        with (
            mock.patch.object(watcher.sw_write, "write_command"),
            mock.patch.object(watcher.sw_write, "build_command", return_value={"command_id": ack["command_id"]}),
            mock.patch.object(watcher.sw_write, "wait_for_result", return_value=ack),
        ):
            for probe in (watcher.et_mod.probe_live_snapshot, watcher.lc_mod.wait_for_campaign_ready):
                with self.subTest(probe=probe.__name__):
                    with self.assertRaisesRegex(watcher.sw_write.NativeBridgeError, "Exit Attila to desktop") as err:
                        probe(command_path=command_path, result_path=result_path)
                    self.assertIn("CAI_RespondToNeg", str(err.exception))
                    self.assertNotIn("visible_root_panels", str(err.exception))

    def test_pause_interrupts_popup_wait(self) -> None:
        snap = {"turn_number": 3, "is_player_turn": False, "blocking_ui": [{"id": "popup_pre_battle"}]}

        def on_event(event):
            self.events.append(event)
            if event["event"] == "popup_wait":
                self.pause.set()

        self.kwargs.update(
            on_event_fn=on_event, wait_phase_fn=watcher.wait_for_faction_about_to_end_turn,
            interactive=True, probe_fn=lambda _: (snap, {}),
        )
        with mock.patch.object(watcher, "recover_faction_turns", return_value={"status": "executed"}):
            result = watcher.watch_turns(**self.kwargs)
        self.assertEqual(result["status"], "paused")
        self.assertIn("popup_wait", [event["event"] for event in self.events])
        self.runner.assert_not_called()

    def test_recovery_only_advances_a_verified_held_turn(self) -> None:
        active = {"turn_number": 3, "active_faction": config.FACTION_KEY, "is_player_turn": False}
        with (
            mock.patch.object(watcher.sw_write, "write_command") as written,
            mock.patch.object(watcher.sw_write, "wait_for_result", return_value={"status": "executed", "after": active}),
        ):
            watcher.recover_faction_turns(
                {"hold-3": config.FACTION_KEY}, ["prep-3"], held_faction=config.FACTION_KEY, held_turn=2,
                is_running_fn=lambda: True, command_path=self.path / "command.json", result_path=self.path / "result.json",
            )
            watcher.recover_faction_turns(
                {"hold-3": config.FACTION_KEY}, ["prep-3"], held_faction=config.FACTION_KEY, held_turn=3,
                is_running_fn=lambda: True, command_path=self.path / "command.json", result_path=self.path / "result.json",
            )
        commands = [[action["type"] for action in call.args[0]["actions"]] for call in written.call_args_list]
        self.assertEqual(commands, [
            ["clear_pending", "clear_pending"], ["enable_movement_for_faction", "disable_end_turn"],
            ["clear_pending", "clear_pending"], ["enable_movement_for_faction", "disable_end_turn", "force_end_turn"],
        ])

    def test_partial_startup_still_stops_pipe_and_restores_diplomacy(self) -> None:
        pipe = mock.Mock()
        pipe.start.side_effect = OSError("pipe failed")
        self.kwargs["lock_native_diplomacy"] = True
        with (
            mock.patch.object(watcher, "_DipRpcPipeServer", return_value=pipe),
            mock.patch.object(watcher.sw_write, "write_command"),
            mock.patch.object(watcher.sw_write, "wait_for_result", return_value={"status": "executed"}),
            mock.patch.object(watcher, "restore_native_diplomacy", return_value={"status": "executed"}) as restore,
        ):
            result = watcher.watch_turns(**self.kwargs)
        pipe.stop.assert_called_once()
        self.assertEqual(restore.call_args.args, ([config.FACTION_KEY],))
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["release_status"], "released")
        self.assertEqual(self.events[-1]["event"], "stopped")

    def test_chat_stays_unread_until_reply_or_clean_failure(self) -> None:
        chat = self.path / "chat"
        human, faction = config.PLAYER_FACTION_KEY, config.FACTION_KEY
        diplomatic_chat.send(chat, human, faction, "A message")

        def fail_reply(**_kwargs):
            self.assertEqual(len(diplomatic_chat.messages(chat, faction)), 1)
            raise RuntimeError("provider offline")

        result = watcher.handle_pending_player_chat(
            agent="agy", faction_key=faction, player_faction_key=human, chat_dir=chat,
            prompt_file=config.default_prompt_path(), memory_file=self.path / "memory.json",
            state_file=self.path / "state.json", refresh_state_fn=lambda: None, reply_fn=fail_reply,
        )
        self.assertIn("provider offline", result[0]["text"])
        self.assertEqual(diplomatic_chat.messages(chat, faction), [])
        self.assertEqual(len(diplomatic_chat.messages(chat, faction, include_read=True)), 1)

    def test_unverified_player_payment_is_not_treated_as_zero_gold(self) -> None:
        human, faction = "mk_fact_sicily", "mk_fact_austria"
        offer = {
            "request_id": "payment-test", "proposer": human, "recipient": faction,
            "actions": "payments,defensive_alliance", "offer_gold": 0, "demand_gold": 0,
        }
        memory_path = self.path / "memory.json"
        with mock.patch.object(planner, "_invoke_agent_text") as ask:
            result = watcher.handle_pending_diplomacy_request(
                agent="agy", faction_key=faction, player_faction_key=human,
                prompt_file=config.default_prompt_path(faction), memory_file=memory_path,
                state_file=self.path / "state.json", rpc_dir=self.path, offer=offer, write_response_file=False,
            )
        ask.assert_not_called()
        self.assertFalse(result["accept"])
        self.assertIn("could not verify the payment amount or who pays", result["reason"])
        self.assertFalse(memory_path.exists())

    def test_same_turn_offer_keeps_that_turns_memory(self) -> None:
        # Reproduces a real campaign: England played turn 2, then answered the player's peace offer on
        # turn 2. The equal turn number was treated as a reloaded save and erased England's turn-2 memory.
        from ai_agent.faction_ai import memory as mem

        human, faction = "mk_fact_france", "mk_fact_england"
        memory_path = self.path / "memory.json"
        m = mem.default_memory(faction)
        m = mem.apply_memory_update(m, {"turn_note": "turn one"}, turn=1)
        m = mem.apply_memory_update(m, {"turn_note": "turn two orders"}, turn=2)
        mem.save_memory(memory_path, m)
        (self.path / "state.json").write_text(json.dumps({"turn": 2, "factions": []}), encoding="utf-8")
        offer = {"request_id": "same-turn", "proposer": human, "recipient": faction,
                 "actions": "peace", "offer_gold": 0, "demand_gold": 0}
        with mock.patch.object(planner, "_invoke_agent_text", return_value='{"accept":true,"reason":"Peace."}'):
            watcher.handle_pending_diplomacy_request(
                agent="agy", faction_key=faction, player_faction_key=human,
                prompt_file=config.default_prompt_path(faction), memory_file=memory_path,
                state_file=self.path / "state.json", rpc_dir=self.path, offer=offer, write_response_file=False,
            )
        saved = mem.load_memory(memory_path, faction)
        self.assertEqual(saved["last_turn"], 2)
        self.assertIn("Turn 2: turn two orders", saved["recent_history"])
        self.assertEqual(sorted(saved["_turn_checkpoints"]), ["1", "2"])
        self.assertEqual(saved["accepted_offers_unconfirmed"][0]["actions"], ["peace"])

        # A truly earlier save (turn 1) still rolls the memory back.
        (self.path / "state.json").write_text(json.dumps({"turn": 1, "factions": []}), encoding="utf-8")
        offer2 = {**offer, "request_id": "earlier-save"}
        with mock.patch.object(planner, "_invoke_agent_text", return_value='{"accept":false,"reason":"No."}'):
            watcher.handle_pending_diplomacy_request(
                agent="agy", faction_key=faction, player_faction_key=human,
                prompt_file=config.default_prompt_path(faction), memory_file=memory_path,
                state_file=self.path / "state.json", rpc_dir=self.path, offer=offer2, write_response_file=False,
            )
        rolled = mem.load_memory(memory_path, faction)
        self.assertFalse(any("turn two orders" in h for h in rolled["recent_history"]))

    def test_deferred_acceptance_preserves_memory_written_after_the_response(self) -> None:
        from ai_agent.faction_ai import memory as mem

        human, faction = "mk_fact_france", "mk_fact_england"
        memory_file = self.path / "memory.json"
        initial = mem.apply_memory_update(mem.default_memory(faction), {"turn_note": "first turn"}, turn=1)
        mem.save_memory(memory_file, initial)
        result = watcher.handle_pending_diplomacy_request(
            agent="agy", faction_key=faction, player_faction_key=human,
            prompt_file=config.default_prompt_path(faction), memory_file=memory_file,
            state_file=self.path / "state.json", rpc_dir=self.path,
            offer={"request_id": "deferred", "proposer": human, "recipient": faction, "actions": "peace"},
            cached_state={"turn": 2, "factions": []}, write_response_file=False, defer_memory_write=True,
            respond_fn=lambda **_: {"accept": True, "reason": ""},
        )
        later = mem.apply_memory_update(initial, {"turn_note": "completed second turn"}, turn=2)
        mem.save_memory(memory_file, later)
        result["_commit_memory"]()
        saved = mem.load_memory(memory_file, faction)
        self.assertIn("Turn 2: completed second turn", saved["recent_history"])
        self.assertEqual(saved["_turn_checkpoints"], later["_turn_checkpoints"])
        self.assertEqual(saved["accepted_offers_unconfirmed"][0]["turn"], 2)

    def test_verified_player_payment_reaches_model_with_recent_talks(self) -> None:
        human, faction = "mk_fact_sicily", "mk_fact_austria"
        chat = self.path / "chat"
        diplomatic_chat.send(chat, faction, human, "We asked for 2,000 gold and a defensive pact.", turn=4)
        offer = {
            "request_id": "verified-payment-test", "proposer": human, "recipient": faction,
            "actions": "payments,defensive_alliance", "offer_gold": 4000, "demand_gold": 0,
        }
        with mock.patch.object(planner, "_invoke_agent_text", return_value='{"accept":true,"reason":"Pact agreed."}') as ask:
            result = watcher.handle_pending_diplomacy_request(
                agent="agy", faction_key=faction, player_faction_key=human,
                prompt_file=config.default_prompt_path(faction), memory_file=self.path / "memory.json",
                state_file=self.path / "state.json", rpc_dir=self.path, chat_dir=chat,
                offer=offer, write_response_file=False,
            )
        prompt = ask.call_args.kwargs["prompt"]
        self.assertTrue(result["accept"])
        self.assertIn('"offer_gold":4000', prompt)
        self.assertIn("We asked for 2,000 gold and a defensive pact.", prompt)
        self.assertIn("A defensive alliance covers defense", prompt)

    def test_player_chat_does_not_hold_diplomacy_rpc_lock(self) -> None:
        chat = self.path / "chat"
        faction, human = config.FACTION_KEY, config.PLAYER_FACTION_KEY
        diplomatic_chat.send(chat, human, faction, "Player chat")
        rpc = {}
        heard = threading.Event()

        def pipe_factory(handler, **_kwargs):
            rpc["handler"] = handler
            return mock.Mock()

        def decide(**_kwargs):
            heard.set()
            return {"accept": False, "reason": ""}

        def reply(**_kwargs):
            responder = threading.Thread(target=rpc["handler"], args=({
                "request_id": "rpc-during-chat", "proposer": "ai-neighbor", "recipient": faction,
            },), daemon=True)
            responder.start()
            self.assertTrue(heard.wait(1.5), "AI offer was blocked by player chat.")
            responder.join(1.5)
            return {"reply": "Court reply"}

        def wait_for_hold(_id, **kwargs):
            kwargs["tick_fn"]()
            self.stop.set()
            kwargs["tick_fn"]()
            self.fail("Expected the stop signal to interrupt the waiter.")

        self.kwargs.update(
            chat_dir=chat, memory_file=self.path / "memory.json", state_file=self.path / "state.json",
            lock_native_diplomacy=True, reply_chat_fn=reply, respond_offer_fn=decide,
            refresh_state_fn=lambda: None, wait_hold_fn=wait_for_hold,
        )
        with (
            mock.patch.object(watcher, "_DipRpcPipeServer", side_effect=pipe_factory),
            mock.patch.object(watcher.sw_write, "write_command"),
            mock.patch.object(watcher.sw_write, "wait_for_result", return_value={"status": "executed"}),
            mock.patch.object(watcher, "recover_faction_turns", return_value={"status": "executed"}),
        ):
            result = watcher.watch_turns(**self.kwargs)
        self.assertEqual(result["status"], "stopped")
        self.assertTrue(heard.is_set())
        self.assertEqual([message["text"] for _, message in diplomatic_chat.messages(chat, human)], ["Court reply"])

    def test_writer_cancellation_after_wait_preserves_committed_slot(self) -> None:
        path = self.path / "command.json"
        path.write_text('{"command_id":"previous"}', encoding="utf-8")
        (self.path / "result.json").write_text('{"command_id":"previous","status":"executed"}', encoding="utf-8")
        with self.assertRaises(InterruptedError):
            watcher.sw_write.write_command(
                {"command_id": "cancelled"}, path, before_publish=mock.Mock(side_effect=InterruptedError),
            )
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["command_id"], "previous")
        self.assertEqual(list(self.path.glob("*.tmp")), [])


class LauncherPresentationTests(unittest.TestCase):
    def test_treaty_verdict_shows_verified_amount_and_direction(self) -> None:
        for expected, offered, demanded in (
            ("Proposer pays 4,000 gold", 4000, 0), ("Recipient pays 2,000 gold", 0, 2000),
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, app.describe_event({
                    "event": "diplomacy_decision", "accepted": False, "reason": "Test offer",
                    "offer_gold": offered, "demand_gold": demanded,
                }))

    def test_button_states_and_json_encoding_without_display(self) -> None:
        self.assertTrue(app.action_states("idle")["start"])
        self.assertFalse(app.action_states("watching")["start"])
        self.assertTrue(app.action_states("recovery")["recover"])
        self.assertFalse(app.action_states("paused")["send"])
        command = {"cmd": "send_chat", "text": "Peace?\nDa. — odgovor"}
        wire = app.command_line(command)
        self.assertEqual(len(wire.splitlines()), 1)
        self.assertEqual(json.loads(wire), command)
        with self.assertRaises(ValueError):
            app.command_line({"text": "é" * worker.MAX_LINE})

    def test_turn_display_uses_reported_metadata(self) -> None:
        text = app.describe_event({
            "event": "turn_report", "turn": 3, "faction_key": "test_faction",
            "valid_count": 2, "rejected_count": 1, "held_seconds": 7.25, "speculative_hit": True,
            "planning": [{"seconds": 2.5}, {"speculative_hit": True, "seconds": 9}],
            "timing": [{"phase": "trade_eligibility_probe", "duration_ms": 3123}],
        })
        for part in ("Turn 3", "test_faction", "2 valid", "1 rejected", "7.2s held", "2.5s",
                     "speculative hit", "3.1s trade eligibility probe"):
            with self.subTest(part=part):
                self.assertIn(part, text)

    def test_prompt_library_crud_and_containment(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            pdir = Path(temp)
            # Save, list, read, and delete a custom prompt
            saved = profiles.save_prompt("england_custom", "Hold Normandy and press France.", prompt_dir=pdir)
            self.assertEqual(saved.name, "england_custom.txt")
            self.assertEqual(profiles.read_prompt("england_custom.txt", prompt_dir=pdir).strip(), "Hold Normandy and press France.")
            items = profiles.list_prompts(prompt_dir=pdir)
            self.assertEqual([i["filename"] for i in items], ["england_custom.txt"])
            self.assertTrue(profiles.delete_prompt("england_custom.txt", prompt_dir=pdir))
            self.assertFalse(saved.exists())

            # Core & built-in faction prompts cannot be deleted, uppercase .TXT normalizes, and traversal/empty text are rejected
            self.assertEqual(profiles.sanitize_prompt_filename("MyPrompt.TXT"), "MyPrompt.txt")
            for protected_fn in (config.UNIVERSAL_PROMPT_NAME, config.PROMPT_NAME):
                profiles.save_prompt(protected_fn, "Protected prompt", prompt_dir=pdir)
                with self.assertRaisesRegex(ValueError, "cannot be deleted"):
                    profiles.delete_prompt(protected_fn, prompt_dir=pdir)
            for bad in ("../escape.txt", "sub/dir.txt", "", "   "):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    profiles.save_prompt(bad, "Some text", prompt_dir=pdir)
            with self.assertRaises(ValueError):
                profiles.save_prompt("empty_test.txt", "   \n  ", prompt_dir=pdir)

    def test_active_mods_mismatch_warnings_and_memory_reset(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            # Vanilla (no used_mods.txt)
            v_info = profiles.describe_active_mods(root)
            self.assertTrue(v_info["is_vanilla"])
            self.assertEqual(v_info["mod_family"], "vanilla")

            # MK 1212 AD used_mods.txt
            (root / "used_mods.txt").write_text('mod "1-1212scripts.pack";\nmod "1212models1.pack";\n', encoding="utf-8")
            mk_info = profiles.describe_active_mods(root)
            self.assertFalse(mk_info["is_vanilla"])
            self.assertEqual(mk_info["mod_family"], "mk1212")
            self.assertIn("MK 1212 AD", mk_info["summary"])

            # Cross-mod save warning fires for LOTR / true ERE saves, NOT for MK 1212 or substring 'ere' (Hereford/Nuremberg)
            warn = profiles.save_mod_mismatch_warning("Gondor.save", "mk1212", "mk1212")
            self.assertIsNotNone(warn)
            self.assertIn("LOTR", warn or "")
            self.assertIsNotNone(profiles.save_mod_mismatch_warning("ERE_Turn5.save", "mk1212", "mk1212"))
            self.assertIsNone(profiles.save_mod_mismatch_warning("Hereford.save", "mk1212", "mk1212"))
            self.assertIsNone(profiles.save_mod_mismatch_warning("Nuremberg.save", "mk1212", "mk1212"))
            self.assertIsNone(profiles.save_mod_mismatch_warning("Kingdom of England 1212 AD .save", "mk1212", "mk1212"))

            # Memory read & reset
            mem_dir = profiles.memory_dir("custom", base=root)
            mem_dir.mkdir(parents=True, exist_ok=True)
            (mem_dir / "mk_fact_milan.json").write_text(json.dumps({"last_turn": 9, "current_goal": "Take Genoa"}), encoding="utf-8")
            (mem_dir / "mk_fact_venice.json").write_text(json.dumps({"last_turn": 9, "current_goal": "Trade"}), encoding="utf-8")
            self.assertEqual(profiles.read_faction_memory("custom", "mk_fact_milan", base=root)["current_goal"], "Take Genoa")
            self.assertEqual(profiles.reset_faction_memory("custom", "mk_fact_milan", base=root), 1)
            self.assertIsNone(profiles.read_faction_memory("custom", "mk_fact_milan", base=root))
            self.assertEqual(profiles.reset_faction_memory("custom", None, base=root), 1)

            # Custom profile delete & built-in protection
            raw = {**profiles.builtin_profile("custom"), "name": "temp-profile"}
            profiles.save_profile(raw, base=root)
            self.assertTrue(profiles.delete_profile("temp-profile", base=root))
            self.assertFalse(profiles.profile_path("temp-profile", base=root).exists())
            with self.assertRaises(ValueError):
                profiles.delete_profile("mk1212", base=root)

    def test_emperor_ai_override_and_model_label_formatting(self) -> None:
        raw_off = {**profiles.builtin_profile("mk1212"), "emperor_ai": None}
        self.assertIsNone(profiles.resolve_profile(raw_off).emperor_ai)
        raw_fast = {
            **profiles.builtin_profile("custom"),
            "emperor_ai": {"agent": "agy", "model": "gemini-3.8-flash-low", "thinking": "low"},
        }
        self.assertEqual(
            profiles.resolve_profile(raw_fast).emperor_ai,
            config.AISettings("agy", "gemini-3.8-flash-low", "low"),
        )
        self.assertEqual(
            app.format_ai_assignment(config.AISettings("agy", "gemini-3.8-flash-low", "low")),
            "gemini-3.8-flash-low (agy · low)",
        )
        self.assertEqual(
            app.format_ai_assignment(config.AISettings("codex", "gpt-5.4", "medium")),
            "gpt-5.4 (codex · medium)",
        )

    def test_select_ai_factions_and_random_prompts(self) -> None:
        import random

        state = {
            "player_faction": "mk_fact_france",
            "regions": [
                {"key": "r_paris", "x": 100, "y": 100},
                {"key": "r_london", "x": 110, "y": 115},
                {"key": "r_flanders", "x": 108, "y": 108},
                {"key": "r_castile", "x": 80, "y": 70},
                {"key": "r_milan", "x": 150, "y": 90},
                {"key": "r_byz", "x": 350, "y": 60},
            ],
            "factions": [
                {"key": "mk_fact_france", "is_human": True, "regions": ["r_paris"]},
                {"key": "mk_fact_flanders", "is_human": False, "regions": ["r_flanders"]},
                {"key": "mk_fact_england", "is_human": False, "regions": ["r_london"]},
                {"key": "mk_fact_castile", "is_human": False, "regions": ["r_castile"]},
                {"key": "mk_fact_milan", "is_human": False, "regions": ["r_milan"]},
                {"key": "mk_fact_nicaea", "is_human": False, "regions": ["r_byz"]},
                {"key": "mk_fact_rebels", "is_human": False, "regions": []},
            ],
        }
        nearest = profiles.select_ai_factions(state, 2, "nearest", rng=random.Random(1))
        self.assertEqual(nearest, ["mk_fact_flanders", "mk_fact_england"])
        nearby = profiles.select_ai_factions(state, 3, "random_nearby", rng=random.Random(2))
        self.assertEqual(len(nearby), 3)
        self.assertNotIn("mk_fact_france", nearby)
        self.assertNotIn("mk_fact_rebels", nearby)
        world = profiles.select_ai_factions(state, 4, "random_world", rng=random.Random(3))
        self.assertEqual(len(world), 4)
        self.assertEqual(len(set(world)), 4)
        # Factions with no regions and no armies are eliminated and must never be picked.
        dead_state = {**state, "factions": [
            *state["factions"],
            {"key": "mk_fact_dead", "is_human": False, "regions": [], "forces": []},
        ]}
        everyone = profiles.select_ai_factions(dead_state, 50, "random_world", rng=random.Random(4))
        self.assertNotIn("mk_fact_dead", everyone)

        prompts = profiles.pick_random_prompts(world, rng=random.Random(4))
        self.assertEqual(set(prompts.keys()), set(world))
        self.assertTrue(all(fn in profiles.RANDOM_PROMPT_POOL for fn in prompts.values()))
        # Deck-shuffling ensures distinct universal prompts are used before repeating
        self.assertEqual(len(set(prompts.values())), min(len(world), len(profiles.RANDOM_PROMPT_POOL)))
        five_factions = profiles.select_ai_factions(state, 5, "random_world", rng=random.Random(5))
        prompts5 = profiles.pick_random_prompts(five_factions, rng=random.Random(6))
        self.assertEqual(len(set(prompts5.values())), len(profiles.RANDOM_PROMPT_POOL))
        self.assertIn("archetype_legend_of_total_war.txt", set(prompts5.values()))
        self.assertEqual(app.Launcher._prompt_options().get("★ Legend of Total War"), "archetype_legend_of_total_war.txt")

    def test_launcher_gui_smoke_prompt_editor_scan_and_memory_dialog(self) -> None:
        import tkinter as tk

        try:
            root = tk.Tk()
            root.withdraw()
        except tk.TclError:
            self.skipTest("Tk display unavailable")
        try:
            with mock.patch.object(app, "is_attila_running", return_value=False):
                ui = app.Launcher(root, auto_poll=False)
                root.update_idletasks()
                # 4 tabs present: Play, Prompts, Campaign Feed, Diplomacy Chat
                tab_texts = [ui.tabs.tab(t, "text") for t in ui.tabs.tabs()]
                self.assertEqual(tab_texts, ["Play", "Prompts", "Campaign Feed", "Diplomacy Chat"])
                # Prompt editor loaded a real prompt; filtering sidebar MUST NOT clobber unsaved edits
                self.assertIsNotNone(ui.prompt_selected_file)
                orig_fn = ui.prompt_selected_file
                self.assertTrue(len(ui.prompt_editor.get("1.0", "end-1c").strip()) > 20)
                self.assertFalse(ui._prompt_is_dirty())
                ui.prompt_editor.insert("end", "\nUNSAVED_SENTINEL_LINE")
                ui._update_prompt_dirty_state()
                self.assertTrue(ui._prompt_is_dirty())
                ui.prompt_filter_var.set("zzzz_nonexistent_filter")
                self.assertEqual(ui.prompt_selected_file, orig_fn)
                self.assertIn("UNSAVED_SENTINEL_LINE", ui.prompt_editor.get("1.0", "end-1c"))
                ui.prompt_filter_var.set("")
                ui._revert_current_prompt()
                self.assertFalse(ui._prompt_is_dirty())

                # Custom emperor_ai dict not in AI_LEVELS is preserved across load -> _profile()
                custom_emp = {"agent": "codex", "model": "gpt-5.4-custom", "thinking": "high"}
                ui._fill_profile({**profiles.builtin_profile("custom"), "emperor_ai": custom_emp})
                self.assertEqual(ui._profile().get("emperor_ai"), custom_emp)

                # Allow Vanilla quick button shows on custom preset, NOT on mk1212 preset
                ui.active_mod_info = {"is_vanilla": True, "mod_family": "vanilla", "packs": [], "summary": "Vanilla"}
                ui.vars["allow_vanilla"].set(False)
                ui.checked_profile = ui._check_signature()
                ui.checks = [{"label": "Active mod list", "ok": False, "detail": "empty"}]
                ui._render_checks()
                self.assertTrue(bool(ui.enable_vanilla_btn.winfo_manager()))
                ui._load("mk1212")
                ui.active_mod_info = {"is_vanilla": True, "mod_family": "vanilla", "packs": [], "summary": "Vanilla"}
                ui.checked_profile = ui._check_signature()
                ui.checks = [{"label": "Active mod list", "ok": False, "detail": "empty"}]
                ui._render_checks()
                self.assertFalse(bool(ui.enable_vanilla_btn.winfo_manager()))

                # Simulating live scan while Attila running flags mismatched factions; closing Attila clears stale scan
                ui._apply_env_indicators(True)
                self.assertEqual(str(ui.buttons["attach"].cget("style")), "Launch.TButton")
                ui._handle({
                    "event": "factions",
                    "campaign": "main_attila",
                    "player": "lotr_fact_gondor",
                    "turn": 1,
                    "choices": [
                        {"key": "lotr_fact_gondor", "is_human": True},
                        {"key": "lotr_fact_mordor", "is_human": False},
                    ],
                })
                self.assertTrue(ui.choices_live_scanned)
                self.assertEqual(len(ui._invalid_roster_keys()), len(ui.raw["watched"]))
                self.assertTrue(bool(ui.remove_invalid_btn.winfo_manager()))
                # Closing Attila resets stale scan and swaps gold CTA back to Play (Launch Attila)
                ui._apply_env_indicators(False)
                self.assertFalse(ui.choices_live_scanned)
                self.assertFalse(bool(ui.remove_invalid_btn.winfo_manager()))
                self.assertEqual(str(ui.buttons["start"].cget("style")), "Launch.TButton")

                # Scan clears stale mismatched pinned player and _add_faction accepts friendly name ("England")
                ui._load("custom")
                ui.vars["player"].set("mk_fact_england")
                # Loading/scanning a save where some watched factions are dead automatically prunes dead ones
                # while keeping surviving factions intact.
                ui.raw["watched"] = ["mk_fact_england", "mk_fact_flanders", "mk_fact_toulouse"]
                ui._handle({
                    "event": "factions",
                    "choices": [
                        {"key": "mk_fact_france", "is_human": True},
                        {"key": "mk_fact_england", "is_human": False},
                    ],
                    "player": "mk_fact_france",
                    "campaign": "main_attila",
                    "turn": 22,
                })
                self.assertEqual(ui.raw["watched"], ["mk_fact_england"])
                self.assertIn("Cleared 2 dead/unavailable", ui.choice_status.get())
                # Reset back to test the pinned player clearing check below
                ui._load("custom")
                ui.vars["player"].set("mk_fact_england")
                ui._handle({
                    "event": "factions",
                    "campaign": "main_attila",
                    "player": "mk_fact_france",
                    "turn": 1,
                    "choices": [
                        {"key": "mk_fact_france", "is_human": True},
                        {"key": "mk_fact_england", "is_human": False},
                    ],
                })
                self.assertEqual(ui.vars["player"].get(), "")
                # Keyword filter narrows combobox values and single-match keyword adds cleanly
                filtered = ui._apply_faction_filter("eng")
                self.assertEqual(len(filtered), 1)
                self.assertIn("mk_fact_england", filtered[0])
                ui.new_faction.set("eng")
                ui._add_faction()
                self.assertIn("mk_fact_england", ui.raw["watched"])

                # Randomize prompts assigns universal archetype prompts to watched factions
                ui._randomize_roster_prompts()
                self.assertIn(ui.raw["factions"]["mk_fact_england"]["prompt"], profiles.RANDOM_PROMPT_POOL)

                # Incoming diplomacy message updates tab badge and fires notification helper
                ui.active_courts = ["mk_fact_england"]
                ui.histories["mk_fact_england"] = []
                with mock.patch.object(ui, "_notify_incoming_message") as notify_mock:
                    ui._receive_history(
                        "mk_fact_england",
                        [{"sender": "mk_fact_england", "recipient": "mk_fact_france", "turn": 2, "text": "Truce?"}],
                    )
                notify_mock.assert_called_once_with("mk_fact_england", 1)
                self.assertEqual(ui.tabs.tab(ui.chat_tab, "text"), "Diplomacy Chat (1)")
                ui._reset_chat()
                self.assertEqual(ui.tabs.tab(ui.chat_tab, "text"), "Diplomacy Chat")

                # A court eliminated mid-session is closed: no sending, marked as eliminated
                ui.phase = "watching"
                ui.active_courts = ["mk_fact_england"]
                ui.court.set("mk_fact_england")
                self.assertTrue(ui._court_open("mk_fact_england"))
                ui._handle({"event": "courts_eliminated", "factions": ["mk_fact_england"]})
                self.assertFalse(ui._court_open("mk_fact_england"))
                self.assertIn("eliminated", ui.chat_hint.get())
                ui.message.set("Hello?")
                with mock.patch.object(ui, "_control_court") as control:
                    ui._send_chat()
                control.assert_not_called()
                ui._reset_chat()
                self.assertFalse(ui.dead_courts)
                ui.phase = "idle"

                # Gibberish search text is rejected instead of being added to the roster
                watched_before = list(ui.raw["watched"])
                ui.new_faction.set("dašsd")
                ui._add_faction()
                self.assertEqual(ui.raw["watched"], watched_before)
                # After a live scan, a key that is not in the open campaign is rejected
                self.assertTrue(ui.choices_live_scanned)
                ui.new_faction.set("att_fact_not_here")
                ui._add_faction()
                self.assertNotIn("att_fact_not_here", ui.raw["watched"])
                # Before a scan the cache may be from another campaign: a full faction key is accepted
                ui.choices_live_scanned = False
                ui.new_faction.set("att_fact_other_campaign")
                ui._add_faction()
                self.assertIn("att_fact_other_campaign", ui.raw["watched"])
                ui.raw["watched"].remove("att_fact_other_campaign")
                ui.choices_live_scanned = True

                # Error event in feed displays actual error text instead of hiding it
                title, body = ui._feed_copy({"event": "error", "error": "Missing 1-1212scripts.pack"})
                self.assertIn("Missing 1-1212scripts.pack", body)
                # Open and cleanly close Settings dialog
                ui._open_settings()
                root.update_idletasks()
                self.assertIsNotNone(ui.advanced)
                # Picking council asks for confirmation; declining restores the previous mode
                ui.vars["imperial_mode"].set("auto")
                ui._imperial_before = "auto"
                ui.vars["imperial_mode"].set("council")
                with mock.patch.object(app.messagebox, "askyesno", return_value=False) as ask:
                    ui._confirm_council_choice()
                ask.assert_called_once()
                self.assertEqual(ui.vars["imperial_mode"].get(), "auto")
                # Memory limits dialog stores only overrides in the profile
                with mock.patch.object(app.tk.Toplevel, "grab_set"):
                    ui._open_memory_limits()
                mem_dialog = [w for w in ui.advanced.winfo_children() if isinstance(w, app.tk.Toplevel)][-1]
                spin = [w for w in mem_dialog.winfo_children()[0].winfo_children() if isinstance(w, app.ttk.Spinbox)][0]
                spin.set("20")
                apply_btn = next(
                    w for frame in mem_dialog.winfo_children()[0].winfo_children() if isinstance(frame, app.ttk.Frame)
                    for w in frame.winfo_children() if isinstance(w, app.ttk.Button) and w.cget("text") == "Apply"
                )
                apply_btn.invoke()
                self.assertEqual(ui._profile()["memory_limits"], {"max_history": 20})
                self.assertEqual(profiles.resolve_profile(ui._profile()).memory_limits["max_history"], 20)
                # Switching to Ollama preselects an installed model (no "CLI default") and thinking "none"
                ui.model_catalog = {"providers": {"ollama": {"ok": True, "models": [
                    {"model": "qwen3.5:9b", "efforts": ["none", "low", "medium", "high"]}]}}}
                app.rebuild_ai_levels(ui.model_catalog)
                ui.vars["agent"].set("ollama")
                ui._change_provider()
                self.assertEqual(ui.vars["model"].get(), "qwen3.5:9b")
                self.assertEqual(ui.vars["thinking"].get(), "none")
                # Ollama context label <-> tokens round-trip through the profile
                self.assertEqual(ui.vars["ollama_num_ctx"].get(), "32K")
                ui.vars["ollama_num_ctx"].set("64K")
                self.assertEqual(ui._profile()["ollama_num_ctx"], 65536)
                self.assertIn("qwen3.5:9b (ollama · thinking: none)", app.AI_LEVELS)
                self.assertEqual(profiles.resolve_profile(ui._profile()).factions[-1].ai.agent, "ollama")
                ui.advanced.destroy()
                root.update_idletasks()
                self.assertIsNone(ui.advanced)
                # Clean close (confirming discard if dirty)
                with mock.patch.object(app.messagebox, "askyesno", return_value=True):
                    ui._close()
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass

    def test_preflight_reports_missing_save_without_aborting_other_checks(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            raw = {
                **profiles.builtin_profile("custom"),
                "game_root": str(root),
                "save_dir": str(root),
                "save_name": "deleted_save.save",
                "allow_vanilla": True,
            }
            prof = profiles.resolve_profile(raw)
            _, checks = worker.preflight(prof, starting=True)
            by_label = {c["label"]: c for c in checks}
            self.assertIn("Selected save", by_label)
            self.assertFalse(by_label["Selected save"]["ok"])
            self.assertIn("Writer DLL", by_label)
            self.assertIn("Reader and writer campaign scripts", by_label)

    def test_preflight_checks_ollama_server_and_installed_models(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            raw = {
                **profiles.builtin_profile("custom"),
                "game_root": str(root), "save_dir": str(root), "allow_vanilla": True,
                "ai": {"agent": "ollama", "model": "qwen3.5:9b", "thinking": "low"},
                "watched": ["mk_fact_scotland", "mk_fact_wales"],
                "factions": {"mk_fact_wales": {"agent": "ollama", "model": "missing:1b"}},
            }
            prof = profiles.resolve_profile(raw)
            self.assertEqual({f.ai.agent for f in prof.factions}, {"ollama"})
            with mock.patch.object(worker, "find_ollama", return_value="http://127.0.0.1:11434 (Ollama 0.35.1)"), \
                 mock.patch.object(worker, "ollama_models", return_value=[{"model": "qwen3.5:9b"}]):
                _, checks = worker.preflight(prof, starting=False)
            by_label = {c["label"]: c for c in checks}
            self.assertTrue(by_label["Ollama server"]["ok"])
            self.assertTrue(by_label["Ollama model qwen3.5:9b"]["ok"])
            self.assertFalse(by_label["Ollama model missing:1b"]["ok"])
            self.assertIn("ollama pull missing:1b", by_label["Ollama model missing:1b"]["detail"])
            self.assertNotIn("ollama CLI", by_label)
            with mock.patch.object(worker, "find_ollama", side_effect=RuntimeError("Start the Ollama app")):
                _, checks = worker.preflight(prof, starting=False)
            by_label = {c["label"]: c for c in checks}
            self.assertFalse(by_label["Ollama server"]["ok"])
            # Any unexpected setup error (e.g. a bad OLLAMA_HOST port) is a failed check, not a crash
            with mock.patch.object(worker, "find_ollama", side_effect=ValueError("Port could not be cast")):
                _, checks = worker.preflight(prof, starting=False)
            self.assertFalse({c["label"]: c for c in checks}["Ollama server"]["ok"])
            # Untagged names match Ollama's ":latest" tag
            untagged = profiles.resolve_profile({**raw, "ai": {"agent": "ollama", "model": "llama3"}, "factions": {}})
            with mock.patch.object(worker, "find_ollama", return_value="ok"), \
                 mock.patch.object(worker, "ollama_models", return_value=[{"model": "llama3:latest"}]):
                _, checks = worker.preflight(untagged, starting=False)
            self.assertTrue({c["label"]: c for c in checks}["Ollama model llama3"]["ok"])
        self.assertEqual(config.provider_timeout("ollama", 60), config.OLLAMA_MIN_TIMEOUT_S)
        # Ollama context is a per-profile choice from a fixed list
        self.assertEqual(profiles.resolve_profile(profiles.builtin_profile("custom")).ollama_num_ctx,
                         config.OLLAMA_NUM_CTX)
        self.assertEqual(profiles.resolve_profile({**raw, "ollama_num_ctx": 65536}).ollama_num_ctx, 65536)
        for bad in (12000, "32768", 0):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                profiles.resolve_profile({**raw, "ollama_num_ctx": bad})

    def test_worker_unloads_local_models_when_session_ends(self) -> None:
        emitted: list[tuple[str, dict[str, Any]]] = []
        w = worker.SessionWorker(lambda event, **fields: emitted.append((event, fields)))  # type: ignore[arg-type]
        prof = profiles.resolve_profile({
            **profiles.builtin_profile("custom"),
            "ai": {"agent": "ollama", "model": "qwen3.5:9b", "thinking": "none"},
            "watched": ["mk_fact_scotland", "mk_fact_wales"],
            "factions": {"mk_fact_wales": {"agent": "codex", "model": None}},
        })
        # Only a real session end frees VRAM (pause/turns keep the model loaded); it runs via _cleanup_session.
        w.profile = prof
        with mock.patch.object(worker, "unload_ollama_model", return_value=True) as unload:
            w._cleanup_session(status="stopped")
        unload.assert_called_once_with("qwen3.5:9b")
        self.assertIn(("local_models_unloaded", {"models": ["qwen3.5:9b"]}), emitted)
        self.assertIsNone(w.profile)
        self.assertEqual(config.provider_timeout("codex", 60), 60.0)

    def test_resume_prunes_dead_factions_and_pause_displays_real_error_reason(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            emitted: list[dict[str, Any]] = []
            w = worker.SessionWorker(lambda event, **fields: emitted.append({"event": event, **fields}), data_dir=root)  # type: ignore[arg-type]
            prof = profiles.resolve_profile({
                **profiles.builtin_profile("custom"),
                "game_root": str(root),
                "save_dir": str(root),
                "allow_vanilla": True,
                "watched": ["mk_fact_scotland", "mk_fact_wales"],
            })
            w.profile = prof
            w.player = "mk_fact_england"
            w.campaign = "main_attila"
            w.process = mock.Mock(identity="game1")
            state_after_death = {
                "campaign_name": "main_attila",
                "player_faction": "mk_fact_england",
                "factions": [
                    {"key": "mk_fact_england", "name": "England", "is_human": True, "regions": ["r1"], "forces": []},
                    {"key": "mk_fact_scotland", "name": "Scotland", "is_human": False, "regions": ["r2"], "forces": []},
                    {"key": "mk_fact_wales", "name": "Wales", "is_human": False, "regions": [], "forces": []},
                ],
            }
            with mock.patch.object(w, "_attach_snapshot", return_value=state_after_death), \
                 mock.patch.object(w, "_bind_campaign_memory"), \
                 mock.patch.object(w, "_watch") as watch_mock:
                w._perform({"cmd": "resume"})
            watch_mock.assert_called_once()
            self.assertEqual([f.key for f in w.profile.factions], ["mk_fact_scotland"])
            self.assertTrue(any(e["event"] == "pruned_dead_factions" and e["factions"] == ["mk_fact_wales"] for e in emitted))

    @staticmethod
    def _rival_state(*living: str, turn: int = 5) -> dict:
        """A chain of regions r0..r11: the player owns r0, goths sit next door, huns are a regionless horde."""
        owners = {"att_fact_player": ["r0"], "att_fact_goths": ["r1"], "att_fact_franci": ["r2", "r3"],
                  "att_fact_rome": ["r4", "r5", "r6"], "att_fact_huns": []}
        army = [{"units": [{}] * 15, "is_garrison": False}]
        return {
            "campaign_name": "main_attila", "player_faction": "att_fact_player", "turn": turn,
            "regions": [
                {"key": r, "x": int(r[1:]) * 10, "y": 0, "owner": key, "adjacent": [f"r{int(r[1:]) + 1}"]}
                for key, regions in owners.items() for r in regions
            ],
            "factions": [
                {"key": key, "is_human": key == "att_fact_player", "regions": regions,
                 "forces": army if key == "att_fact_huns" else [],
                 "characters": [{"x": 5, "y": 5}] if key == "att_fact_huns" else []}
                for key, regions in owners.items() if key == "att_fact_player" or key in living
            ],
        }

    def test_biggest_nearby_ranks_by_size_and_counts_hordes(self) -> None:
        state = self._rival_state("att_fact_goths", "att_fact_franci", "att_fact_rome", "att_fact_huns")
        self.assertEqual(profiles.select_ai_factions(state, 4, "biggest_nearby"),
                         ["att_fact_rome", "att_fact_franci", "att_fact_huns", "att_fact_goths"])
        with mock.patch.object(profiles, "NEARBY_POOL", 1):  # the horde is nearest, goths share a border
            self.assertEqual(profiles.select_ai_factions(state, 1, "biggest_nearby"), ["att_fact_huns"])

    def test_destroyed_automatic_rival_is_replaced_by_the_next_biggest(self) -> None:
        emitted: list[dict] = []
        with tempfile.TemporaryDirectory() as tmp:
            w = worker.SessionWorker(lambda event, **fields: emitted.append({"event": event, **fields}), data_dir=Path(tmp))
            raw = {**profiles.builtin_profile("custom"), "auto_rivals": 2}
            before = self._rival_state("att_fact_goths", "att_fact_franci", "att_fact_rome")
            after = self._rival_state("att_fact_goths", "att_fact_rome", turn=6)
            rosters: list[list[str]] = []

            def watch_turns(**kwargs):
                rosters.append([kwargs["faction_key"], *kwargs["additional_factions"]])
                changed = kwargs["on_player_turn_fn"](6)
                self.assertFalse(kwargs["on_player_turn_fn"](6))  # one check per turn
                return {"status": "roster_changed" if changed else "paused", "release_status": "released"}

            slot = lambda *_a: worker.campaign_slots._write_json(  # noqa: E731
                w_folder / "campaign_slots.json", {"active": "a", "campaigns": {"a": {}}})
            w_folder = profiles.resolve_profile(raw).folder(Path(tmp))
            with (
                mock.patch.object(worker, "preflight", return_value=({"attila_running": True}, [])),
                mock.patch.object(worker, "bridge_lock", side_effect=lambda _folder: worker.contextlib.nullcontext()),
                mock.patch.object(worker, "GameProcess", return_value=mock.Mock(identity="1:1")),
                mock.patch.object(w, "_attach_snapshot", return_value=before),
                mock.patch.object(w, "_bind_campaign_memory", side_effect=slot),
                mock.patch.object(worker.launch, "read_campaign_state", return_value=after),
                mock.patch.object(worker.watcher, "watch_turns", side_effect=watch_turns),
            ):
                w._perform({"cmd": "attach", "profile": raw})
            self.assertEqual(rosters, [["att_fact_rome", "att_fact_franci"], ["att_fact_rome", "att_fact_goths"]])
            change, = [e for e in emitted if e["event"] == "rivals_changed"]
            self.assertEqual((change["lost"], change["joined"]), (["att_fact_franci"], ["att_fact_goths"]))
            self.assertEqual(worker.campaign_slots.load_rivals(w_folder), ["att_fact_rome", "att_fact_goths"])
            self.assertEqual(w.phase, "paused")
            worker.writer.enable_serialized_writes(False)

    def test_loading_another_campaign_stops_the_ai_without_touching_its_rivals(self) -> None:
        emitted: list[dict] = []
        with tempfile.TemporaryDirectory() as tmp:
            w = worker.SessionWorker(lambda event, **fields: emitted.append({"event": event, **fields}), data_dir=Path(tmp))
            raw = {**profiles.builtin_profile("custom"), "watched": ["att_fact_goths"]}
            w.rivals, w.profile, w.player, w.campaign = {"count": 1}, profiles.resolve_profile(raw), "att_fact_rome", "main_attila"
            state = self._rival_state("att_fact_franci", "att_fact_rome", turn=6)  # here the human is att_fact_player
            with (
                mock.patch.object(worker.launch, "read_campaign_state", return_value=state),
                mock.patch.object(worker.campaign_slots, "save_rivals") as save,
            ):
                self.assertFalse(w._rivals_need_change(6))
            save.assert_not_called()
            self.assertTrue(w.stop.is_set())
            self.assertNotIn("rivals_changed", [e["event"] for e in emitted])

    def test_resume_in_another_playthrough_uses_its_own_rivals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            w = worker.SessionWorker(lambda *_a, **_f: None, data_dir=Path(tmp))
            raw = {**profiles.builtin_profile("custom"), "auto_rivals": 1}
            w.rivals, w.rivals_raw, w.player, w.campaign = {"count": 1}, raw, "att_fact_player", "main_attila"
            w.profile = profiles.resolve_profile({**raw, "watched": ["att_fact_rome"]})
            state = self._rival_state("att_fact_goths", "att_fact_rome")
            with (
                mock.patch.object(w, "_attach_snapshot", return_value=state),
                mock.patch.object(w, "_bind_campaign_memory", return_value="saved_id"),
                mock.patch.object(worker.campaign_slots, "load_rivals", return_value=["att_fact_goths"]),
                mock.patch.object(w, "_watch"),
            ):
                w._perform({"cmd": "resume"})
            self.assertEqual([f.key for f in w.profile.factions], ["att_fact_goths"])

    def test_a_new_playthrough_does_not_inherit_older_rivals(self) -> None:
        state = self._rival_state("att_fact_goths", "att_fact_rome")
        for how, expected in (("new", "att_fact_rome"), ("saved_id", "att_fact_goths")):
            chosen: list[str] = []
            with tempfile.TemporaryDirectory() as tmp, self.subTest(how=how):
                w = worker.SessionWorker(
                    lambda event, **f: chosen.extend(f["factions"]) if event == "rivals_chosen" else None, data_dir=Path(tmp))
                rivals = {"count": 1, "remembered": {profiles.campaign_key("main_attila", "att_fact_player"): ["att_fact_goths"]}}
                with (
                    mock.patch.object(worker, "preflight", return_value=({"attila_running": True}, [])),
                    mock.patch.object(worker, "bridge_lock", side_effect=lambda _folder: worker.contextlib.nullcontext()),
                    mock.patch.object(worker, "GameProcess", return_value=mock.Mock(identity="1:1")),
                    mock.patch.object(w, "_attach_snapshot", return_value=state),
                    mock.patch.object(w, "_bind_campaign_memory", return_value=how),
                    mock.patch.object(w, "_watch"),
                ):
                    w._perform({"cmd": "attach", "profile": profiles.builtin_profile("custom"), "rivals": rivals})
                worker.writer.enable_serialized_writes(False)
                self.assertEqual(chosen, [expected])

    def test_automatic_rivals_ignore_what_only_the_hidden_list_uses(self) -> None:
        raw = {**profiles.builtin_profile("custom"), "auto_rivals": 1, "player": "att_fact_goths", "watched": ["att_fact_goths"],
               "factions": {"att_fact_rome": {"agent": "codex", "model": "gpt-6-luna", "thinking": "low"}}}
        profiles.resolve_profile(raw)  # the unused list does not clash with the pinned player
        with self.assertRaises(ValueError):
            profiles.resolve_profile({**raw, "auto_rivals": 0})
        roster = profiles.automatic_roster(raw, self._rival_state("att_fact_rome"), {"count": 1})
        self.assertNotIn("agent", roster["factions"]["att_fact_rome"])

    def test_old_profiles_keep_their_own_list(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            raw = {**profiles.builtin_profile("custom"), "name": "old"}
            profiles.save_profile(raw, Path(tmp))
            path = profiles.profile_path("old", Path(tmp))
            path.write_text(json.dumps({k: v for k, v in raw.items() if k != "auto_rivals"}), encoding="utf-8")
            self.assertEqual(profiles.load_profile("old", Path(tmp))["auto_rivals"], 0)
        self.assertEqual(profiles.builtin_profile("custom")["auto_rivals"], 3)

    def test_worker_chooses_rivals_from_the_loaded_campaign(self) -> None:
        emitted: list[dict] = []
        w = worker.SessionWorker(lambda event, **fields: emitted.append({"event": event, **fields}))
        state = {
            "campaign_name": "main_attila", "player_faction": "att_fact_huns",
            "regions": [{"key": "a", "x": 0, "y": 0}, {"key": "b", "x": 5, "y": 0}, {"key": "c", "x": 90, "y": 0}],
            "factions": [
                {"key": "att_fact_huns", "is_human": True, "regions": ["a"], "forces": []},
                {"key": "att_fact_franci", "is_human": False, "regions": ["c"], "forces": []},
                {"key": "att_fact_goths", "is_human": False, "regions": ["b"], "forces": []},
            ],
        }
        raw = {**profiles.builtin_profile("custom"), "watched": ["att_fact_not_in_this_campaign"],
               "ai": {"agent": "claude", "model": "sonnet", "thinking": "medium"}}
        with (
            mock.patch.object(worker, "preflight", return_value=({"attila_running": True}, [])),
            mock.patch.object(worker, "bridge_lock", side_effect=lambda _folder: worker.contextlib.nullcontext()),
            mock.patch.object(worker, "GameProcess"),
            mock.patch.object(w, "_attach_snapshot", return_value=state),
            mock.patch.object(w, "_bind_campaign_memory"),
            mock.patch.object(w, "_watch"),
        ):
            w._perform({"cmd": "attach", "profile": raw, "rivals": {"count": 1, "style": "schemer"}})
        self.assertEqual([(f.key, f.ai.agent, f.ai.model) for f in w.profile.factions], [("att_fact_goths", "claude", "sonnet")])
        self.assertEqual(w.profile.factions[0].prompt.name, "archetype_trickster_schemer.txt")
        chosen, = [e for e in emitted if e["event"] == "rivals_chosen"]
        self.assertEqual((chosen["factions"], chosen["player"]), (["att_fact_goths"], "att_fact_huns"))
        worker.writer.enable_serialized_writes(False)

    def test_overlay_hotkey_parser_and_profile_round_trip(self) -> None:
        self.assertEqual(overlay.parse_hotkey("F9"), (overlay.MOD_NOREPEAT, 0x78))
        self.assertEqual(
            overlay.parse_hotkey("Ctrl+Shift+D"),
            (overlay.MOD_NOREPEAT | overlay.MOD_CONTROL | overlay.MOD_SHIFT, ord("D")),
        )
        self.assertIsNone(overlay.parse_hotkey("Off"))
        self.assertIsNone(overlay.parse_hotkey(""))
        with self.assertRaises(ValueError):
            overlay.parse_hotkey("Win+F9")
        with self.assertRaises(ValueError):
            overlay.parse_hotkey("Ctrl+Space")

        raw = {
            **profiles.builtin_profile("custom"),
            "overlay_hotkey": "Ctrl+Shift+D",
            "borderless_attila": True,
        }
        prof = profiles.resolve_profile(raw)
        self.assertEqual(prof.overlay_hotkey, "Ctrl+Shift+D")
        self.assertTrue(prof.borderless_attila)
        with self.assertRaises(ValueError):
            profiles.resolve_profile({**raw, "overlay_hotkey": "Alt+Z"})

    def test_overlay_window_toggle_sync_and_hide(self) -> None:
        import tkinter as tk
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("Tk display unavailable")
        root.withdraw()
        try:
            ui = app.Launcher(root, auto_poll=False)
            ui.active_courts = ["mk_fact_venice"]
            ui.phase = "watching"
            ui.court.set("mk_fact_venice")
            ui.histories["mk_fact_venice"] = [
                {"sender": "mk_fact_venice", "recipient": "player", "turn": 3, "text": "Venice greets you."},
            ]
            self.assertFalse(ui.overlay.is_visible)
            ui._toggle_overlay()
            root.update_idletasks()
            self.assertTrue(ui.overlay.is_visible)
            self.assertTrue(ui._chat_visible())
            self.assertIsNotNone(ui.overlay._transcript)
            transcript = ui.overlay._transcript.get("1.0", "end")  # type: ignore[union-attr]
            self.assertIn("Venice greets you.", transcript)
            with mock.patch.object(overlay, "focus_attila") as focus_mock:
                ui.overlay.hide(return_focus=True)
            focus_mock.assert_called_once()
            self.assertFalse(ui.overlay.is_visible)
            ui.overlay.destroy()
            ui.hotkey.stop()
        finally:
            root.destroy()


class PackagingAndPathsTests(unittest.TestCase):
    def test_app_paths_isolated_data_mode_seeds_prompts_without_overwriting_custom(self) -> None:
        import app_paths

        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td) / "user_data"
            with mock.patch.dict(os.environ, {"ATTILA_AI_DATA_DIR": str(data_dir)}):
                prompts = app_paths.prompt_dir()
                self.assertEqual(prompts, data_dir.resolve() / "prompts")
                target = prompts / config.UNIVERSAL_PROMPT_NAME
                self.assertTrue(target.is_file())
                target.write_text("CUSTOM_USER_PROMPT", encoding="utf-8")
                prompts_again = app_paths.prompt_dir()
                self.assertEqual((prompts_again / config.UNIVERSAL_PROMPT_NAME).read_text(encoding="utf-8"), "CUSTOM_USER_PROMPT")
                self.assertEqual(app_paths.state_reader_dir(), data_dir.resolve() / "state_reader")
                self.assertEqual(app_paths.state_writer_dir(), data_dir.resolve() / "state_writer")
                self.assertEqual(app_paths.launcher_data_dir(), data_dir.resolve() / "launcher")

    def test_app_paths_frozen_worker_and_bundle_root(self) -> None:
        import app_paths

        with mock.patch.object(sys, "frozen", True, create=True), \
             mock.patch.object(sys, "_MEIPASS", r"C:\bundle\_internal", create=True), \
             mock.patch.object(sys, "executable", r"C:\bundle\ATTILA LLM AI.exe"):
            self.assertTrue(app_paths.is_frozen())
            self.assertEqual(app_paths.bundle_root(), Path(r"C:\bundle\_internal").resolve())
            self.assertEqual(app_paths.worker_command(), [r"C:\bundle\ATTILA LLM AI.exe", "--worker"])

    def test_builtin_vanilla_profiles_one_faction_one_app_each(self) -> None:
        self.assertEqual(list(app.BUILTIN_PROFILES), ["vanilla-agy", "vanilla-codex", "vanilla-claude", "vanilla-ollama", "vanilla-player2"])
        self.assertEqual(app.DEFAULT_PROFILE, "vanilla-agy")
        expected = {
            "vanilla-agy": ("agy", "gemini-4-hydrogen-low", "low"),
            "vanilla-codex": ("codex", "gpt-6.1-terra", "medium"),
            "vanilla-claude": ("claude", "sonnet", "medium"),
            "vanilla-ollama": ("ollama", "qwen3.5:9b", "none"),
            "vanilla-player2": ("player2", None, None),
        }
        for name, ai in expected.items():
            with self.subTest(name=name):
                resolved = profiles.resolve_profile(app._profile_template(name))
                self.assertEqual(resolved.name, name)
                self.assertTrue(resolved.allow_vanilla)
                self.assertIsNone(resolved.player)
                self.assertEqual([f.key for f in resolved.factions], ["att_fact_western_roman_empire"])
                f = resolved.factions[0]
                self.assertEqual((f.ai.agent, f.ai.model, f.ai.thinking), ai)
                self.assertEqual(f.prompt.name, app.config.UNIVERSAL_PROMPT_NAME)

    def test_perform_uninstall_removes_everything_and_only_owned_twase(self) -> None:
        import tkinter as tk
        from campaign_data.launcher import uninstall_app

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            game = root / "game"
            (game / "data" / "campaigns" / "main_attila").mkdir(parents=True)
            (game / "empire.retail.dll").write_bytes(b"FAKE")
            bundle = root / "bundle"
            (bundle / "TWASE").mkdir(parents=True)
            (bundle / "winmm.dll").write_bytes(b"TWASE")
            (bundle / "TWASE" / "TWASE.dll").write_bytes(b"TWASE")
            (bundle / "TWASE" / "config.ini").write_text("auto_load_mods = true\n", encoding="utf-8")
            worker.install.install_twase(game, bundle_dir=bundle, check_running=False)

            ipc_data = root / "appdata"
            plan = worker.install.plan_install(game, check_running=False, with_state_reader=True)
            worker.install.apply_install(plan, require_engine_sha=False, repo_root=ipc_data)

            out = uninstall_app.perform_uninstall(game, data_dir=ipc_data, check_running=False)
            self.assertEqual(len(out["removed_bridge"]), 3)
            self.assertEqual(len(out["removed_twase"]), 3)
            self.assertEqual(out["twase_kept"], [])
            self.assertEqual(out["removed_appdata"], str(ipc_data))
            self.assertFalse(ipc_data.exists())
            self.assertFalse((game / "state_writer.dll").exists())
            self.assertFalse((game / "winmm.dll").exists())
            self.assertFalse((game / "TWASE").exists())

        tk_root = tk.Tk()
        tk_root.withdraw()
        try:
            ui = uninstall_app.UninstallApp(tk_root, headless=True)
            self.assertFalse(ui.keep_var.get())
        finally:
            tk_root.destroy()

    def test_perform_uninstall_keep_personal_and_profile_game_roots(self) -> None:
        from campaign_data.launcher import uninstall_app

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            other_game = root / "other_game"
            (other_game / "data" / "campaigns" / "main_attila").mkdir(parents=True)
            (other_game / "empire.retail.dll").write_bytes(b"FAKE")
            (other_game / "TWASE").mkdir()
            (other_game / "winmm.dll").write_bytes(b"FOREIGN")
            (other_game / "TWASE" / "TWASE.dll").write_bytes(b"FOREIGN")
            data = root / "appdata"
            plan = worker.install.plan_install(other_game, check_running=False, with_state_reader=True)
            worker.install.apply_install(plan, require_engine_sha=False, repo_root=data)
            (data / "launcher" / "profiles").mkdir(parents=True)
            (data / "launcher" / "profiles" / "mine.json").write_text(
                json.dumps({"game_root": str(other_game)}), encoding="utf-8"
            )
            (data / "launcher" / "sessions" / "mine").mkdir(parents=True)
            (data / "launcher" / "model_cache.json").write_text("{}", encoding="utf-8")
            (data / "prompts").mkdir()
            (data / "prompts" / "custom.txt").write_text("x", encoding="utf-8")
            (data / "cache").mkdir()

            missing_game = root / "not_installed_here"
            out = uninstall_app.perform_uninstall(
                missing_game, keep_personal=True, data_dir=data, check_running=False
            )
            self.assertEqual(out["game_roots"], [str(other_game.resolve())])
            self.assertEqual(len(out["removed_bridge"]), 3)
            self.assertEqual(out["removed_twase"], [])
            self.assertEqual(out["twase_kept"], [str(other_game.resolve())])
            self.assertTrue((other_game / "winmm.dll").is_file())
            self.assertTrue((data / "launcher" / "profiles" / "mine.json").is_file())
            self.assertTrue((data / "launcher" / "sessions" / "mine").is_dir())
            self.assertTrue((data / "prompts" / "custom.txt").is_file())
            self.assertFalse((data / "launcher" / "model_cache.json").exists())
            self.assertFalse((data / "cache").exists())
            self.assertFalse((data / "state_reader").exists())
            self.assertFalse((data / "state_writer").exists())

    def test_perform_uninstall_refuses_without_attila_folder(self) -> None:
        from campaign_data.launcher import uninstall_app

        with tempfile.TemporaryDirectory() as td:
            data = Path(td) / "appdata"
            (data / "launcher").mkdir(parents=True)
            with self.assertRaisesRegex(RuntimeError, "not found"):
                uninstall_app.perform_uninstall(Path(td) / "nope", data_dir=data, check_running=False)
            self.assertTrue(data.is_dir())  # nothing deleted

    def test_deleted_prompt_references_are_removed_from_other_profiles(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            (base / "profiles").mkdir()
            other = {"name": "other", "prompt": "gone.txt",
                     "factions": {"mk_fact_a": {"prompt": "gone.txt"}, "mk_fact_b": {"prompt": "keep.txt"}}}
            (base / "profiles" / "other.json").write_text(json.dumps(other), encoding="utf-8")
            (base / "profiles" / "current.json").write_text(json.dumps(other), encoding="utf-8")
            self.assertEqual(profiles.profiles_referencing_prompt("gone.txt", base, exclude="current"), ["other"])
            self.assertEqual(profiles.remove_prompt_references("gone.txt", base, exclude="current"), ["other"])
            cleaned = json.loads((base / "profiles" / "other.json").read_text(encoding="utf-8"))
            self.assertNotIn("prompt", cleaned)
            self.assertNotIn("prompt", cleaned["factions"]["mk_fact_a"])
            self.assertEqual(cleaned["factions"]["mk_fact_b"]["prompt"], "keep.txt")
            untouched = json.loads((base / "profiles" / "current.json").read_text(encoding="utf-8"))
            self.assertEqual(untouched["prompt"], "gone.txt")

    def test_data_dir_removal_never_touches_running_program_folder(self) -> None:
        from campaign_data.launcher import uninstall_app

        with tempfile.TemporaryDirectory() as td:
            # Program extracted *as* the data folder: only data entries go, executables stay for post-exit cleanup.
            shared = Path(td) / "shared"
            (shared / "_internal").mkdir(parents=True)
            (shared / "ATTILA LLM AI.exe").write_bytes(b"")
            (shared / "launcher" / "profiles").mkdir(parents=True)
            (shared / "cache").mkdir()
            uninstall_app._remove_data_dir(shared, False, protect=shared)
            self.assertTrue((shared / "ATTILA LLM AI.exe").is_file())
            self.assertTrue((shared / "_internal").is_dir())
            self.assertFalse((shared / "launcher").exists())
            self.assertFalse((shared / "cache").exists())
            # Program extracted *inside* the data folder: it is skipped, everything else removed.
            data = Path(td) / "data"
            app_dir = data / "ATTILA LLM AI"
            (app_dir / "_internal").mkdir(parents=True)
            (data / "prompts").mkdir()
            kept = uninstall_app._remove_data_dir(data, False, protect=app_dir)
            self.assertEqual(kept, [])
            self.assertTrue(app_dir.is_dir())
            self.assertFalse((data / "prompts").exists())

    def test_install_dir_guard_requires_app_executables(self) -> None:
        from campaign_data.launcher import uninstall_app

        with tempfile.TemporaryDirectory() as td:
            folder = Path(td) / "app"
            folder.mkdir()
            self.assertFalse(uninstall_app.is_app_install_dir(folder))
            (folder / "_internal").mkdir()
            (folder / "ATTILA LLM AI.exe").write_bytes(b"")
            (folder / "Uninstall.exe").write_bytes(b"")
            self.assertTrue(uninstall_app.is_app_install_dir(folder))

    def test_legacy_writer_needs_confirmation_and_survives_failure(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            game = root / "game"
            game.mkdir()
            (game / "Attila.exe").touch()
            engine = game / "empire.retail.dll"
            engine.write_bytes(b"fixture")
            dll = game / "state_writer.dll"
            current = worker.install.DLL_SOURCE.read_bytes()
            old = current + b"test older build"
            dll.write_bytes(old)
            sw = worker.SessionWorker(lambda *a, **kw: None, data_dir=root / "launcher")
            bundle = root / "bundle"
            (bundle / "TWASE").mkdir(parents=True)
            for name in ("winmm.dll", "TWASE/TWASE.dll", "TWASE/config.ini"):
                (bundle / name).write_bytes(b"")
            with mock.patch.object(worker.install, "is_attila_running", return_value=False), \
                 mock.patch.object(worker.install, "twase_bundle_dir", return_value=bundle), \
                 mock.patch.object(worker.install, "EXPECTED_ENGINE_SHA256", worker.install.file_sha256(engine)), \
                 mock.patch.dict("os.environ", {"ATTILA_AI_DATA_DIR": str(root / "data")}), \
                 mock.patch.object(worker, "_confirm_writer_backup", return_value=False) as confirm:
                with self.assertRaisesRegex(RuntimeError, "cancelled"):
                    sw._setup_action("install", None, game_root=game)
                self.assertEqual(dll.read_bytes(), old)
                self.assertFalse((game / "TWASE").exists())
                confirm.return_value = True
                with mock.patch.object(worker.install, "apply_install", side_effect=OSError("disk full")):
                    with self.assertRaisesRegex(OSError, "disk full"):
                        sw._setup_action("install", None, game_root=game)
                self.assertEqual(dll.read_bytes(), old)
                sw._setup_action("install", None, game_root=game)
                self.assertEqual(confirm.call_args.args[1].read_bytes(), old)
                self.assertEqual(dll.read_bytes(), current)
                dll.write_bytes(b"unrelated mod")
                confirm.reset_mock()
                with self.assertRaisesRegex(RuntimeError, "Unrecognized DLL"):
                    sw._setup_action("install", None, game_root=game)
                confirm.assert_not_called()
                self.assertEqual(dll.read_bytes(), b"unrelated mod")

    def test_failed_install_keeps_original_folder(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            game = root / "game"
            game.mkdir()
            sw = worker.SessionWorker(lambda *a, **kw: None, data_dir=root / "launcher")
            with mock.patch.object(worker.install, "is_attila_running", return_value=False):
                with self.assertRaisesRegex(RuntimeError, "Attila.exe"):
                    sw._setup_action("install", None, game_root=game)
                self.assertEqual(list(game.iterdir()), [])
                (game / "Attila.exe").touch()
                (game / "empire.retail.dll").write_bytes(b"unknown")
                with self.assertRaisesRegex(RuntimeError, "Unsupported"):
                    sw._setup_action("install", None, game_root=game)
                self.assertFalse((game / "TWASE").exists())
                bundle = root / "bundle"
                (bundle / "TWASE").mkdir(parents=True)
                for name in ("winmm.dll", "TWASE/TWASE.dll", "TWASE/config.ini"):
                    (bundle / name).write_bytes(b"")
                with mock.patch.object(worker.install, "twase_bundle_dir", return_value=bundle), \
                     mock.patch.object(worker.install, "EXPECTED_ENGINE_SHA256",
                                       worker.install.file_sha256(game / "empire.retail.dll")), \
                     mock.patch.object(worker.install, "apply_install", side_effect=OSError("disk full")):
                    with self.assertRaisesRegex(OSError, "disk full"):
                        sw._setup_action("install", None, game_root=game)
                self.assertEqual({p.name for p in game.iterdir()}, {"Attila.exe", "empire.retail.dll"})

    def test_shared_folder_and_custom_override_survive_cleanup(self):
        from campaign_data.launcher import uninstall_app
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            file = root / "personal.txt"
            file.write_bytes(b"mine")
            with mock.patch.dict("os.environ", {"ATTILA_AI_DATA_DIR": td}):
                self.assertIsNone(uninstall_app._isolated_data_dir())
            for keep in (False, True):
                uninstall_app._remove_data_dir(root, keep)
                self.assertEqual(file.read_bytes(), b"mine")

    def test_silent_uninstall_returns_error_when_launcher_open(self):
        from campaign_data.launcher import uninstall_app
        with mock.patch.object(uninstall_app, "is_attila_running", return_value=False), \
             mock.patch.object(uninstall_app, "launcher_running", return_value=True), \
             mock.patch.object(uninstall_app.install, "uninstall") as remove, \
             mock.patch.object(uninstall_app.sys, "stderr", None):
            self.assertEqual(uninstall_app.main(["--silent"]), 1)
            remove.assert_not_called()

    def test_worker_uninstall_action_emits_uninstall_complete(self) -> None:
        events: list[tuple[str, dict[str, Any]]] = []

        class FakeEmit:
            def __call__(self, event: str, **fields: Any) -> None:
                events.append((event, fields))

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            game = root / "game"
            (game / "data" / "campaigns" / "main_attila").mkdir(parents=True)
            (game / "empire.retail.dll").write_bytes(b"FAKE")
            (game / "winmm.dll").write_bytes(b"TWASE")
            (game / "TWASE").mkdir()
            (game / "TWASE" / "TWASE.dll").write_bytes(b"TWASE")
            (game / "TWASE" / "config.ini").write_text("auto_load_mods = true\n", encoding="utf-8")
            save_dir = root / "saves"
            save_dir.mkdir()

            plan = worker.install.plan_install(game, check_running=False, with_state_reader=True)
            worker.install.apply_install(plan, require_engine_sha=False, repo_root=root / "ipc")

            raw = profiles.builtin_profile("mk1212")
            raw["game_root"] = str(game)
            raw["save_dir"] = str(save_dir)
            raw["watched"] = ["mk_fact_scotland"]
            resolved = profiles.resolve_profile(raw)

            session_worker = worker.SessionWorker(FakeEmit(), data_dir=root / "launcher")  # type: ignore[arg-type]
            session_worker._setup_action("uninstall", resolved)

            names = [ev for ev, _ in events]
            self.assertIn("uninstall_complete", names)
            self.assertIn("preflight", names)
            removed = dict(events)["uninstall_complete"]["removed"]
            self.assertEqual(len(removed), 3)


if __name__ == "__main__":
    unittest.main()
