"""Regression tests for save-scumming chat rewind, >10-turn memory rewind, Reset All, and live campaign-ID guard."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ai_agent.faction_ai import diplomatic_chat, memory as mem_mod, watch_turns
from campaign_data.launcher import campaign_slots, profiles, worker


class SaveMemoryBugFixTests(unittest.TestCase):
    def test_diplomatic_chat_until_turn_and_max_recorded_turn(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            chat_dir = Path(tmp) / "chat"
            read_dir = chat_dir / "read"
            read_dir.mkdir(parents=True)
            for idx, (turn, text) in enumerate([(5, "turn5"), (8, "turn8"), (12, "future12")], start=1):
                msg = {
                    "sender": "mk_fact_england",
                    "recipient": "mk_fact_scotland",
                    "text": text,
                    "turn": turn,
                    "live": True,
                }
                (read_dir / f"{idx:04d}.json").write_text(json.dumps(msg), encoding="utf-8")

            self.assertEqual(diplomatic_chat.max_recorded_turn(chat_dir), 12)
            filtered = diplomatic_chat.thread(
                chat_dir, "mk_fact_england", "mk_fact_scotland", since_turn=1, until_turn=8
            )
            self.assertEqual([m["text"] for m in filtered], ["turn5", "turn8"])
            court = diplomatic_chat.court_history(chat_dir, "mk_fact_scotland", 1, until_turn=8)
            self.assertEqual([m["text"] for m in court], ["turn5", "turn8"])

            # Offline rewind to turn 8 prunes >= 8; turn 5 stays.
            removed = diplomatic_chat.prune_future_turns(chat_dir, 8)
            self.assertEqual(removed, 2)
            self.assertEqual(diplomatic_chat.max_recorded_turn(chat_dir), 5)

    def test_memory_rewind_beyond_checkpoint_window_clears_future_goal_and_plan(self) -> None:
        mem = mem_mod.default_memory("mk_fact_scotland")
        mem["last_turn"] = 25
        mem["current_goal"] = "Invade France on Turn 26"
        mem["plan_notes"] = "Secret Turn 25 plan"
        mem["strategic_plan"] = {"focus": "Conquer Paris"}
        # Only checkpoints for turns 16..25 exist (none before turn 10).
        mem["_turn_checkpoints"] = {"20": {"last_turn": 20, "current_goal": "Turn 20 goal"}}

        changed = mem_mod.sync_memory_for_turn(mem, 10)
        self.assertTrue(changed)
        self.assertEqual(mem["last_turn"], 9)
        self.assertNotIn("France", mem["current_goal"])
        self.assertEqual(mem["plan_notes"], "")
        self.assertNotIn("strategic_plan", mem)

    def test_reset_faction_memory_all_cleans_chat_fingerprints_and_parked_campaigns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            session_dir = base / "sessions" / "myprof"
            (session_dir / "memory").mkdir(parents=True)
            (session_dir / "chat" / "read").mkdir(parents=True)
            (session_dir / "campaigns" / "camp-old" / "memory").mkdir(parents=True)
            (session_dir / "memory" / "mk_fact_scotland.json").write_text("{}", encoding="utf-8")
            (session_dir / "chat" / "read" / "0001.json").write_text('{"turn": 5}', encoding="utf-8")
            (session_dir / "fingerprints.json").write_text('{"5": ["abc"]}', encoding="utf-8")
            (session_dir / "campaign_slots.json").write_text('{"active": "camp-1", "campaigns": {}}', encoding="utf-8")
            (session_dir / "campaigns" / "camp-old" / "memory" / "mk_fact_scotland.json").write_text("{}", encoding="utf-8")

            removed = profiles.reset_faction_memory("myprof", None, base=base)
            self.assertEqual(removed, 1)
            self.assertFalse((session_dir / "chat").exists())
            self.assertFalse((session_dir / "campaigns").exists())
            self.assertFalse((session_dir / "fingerprints.json").exists())
            self.assertFalse((session_dir / "campaign_slots.json").exists())

    def test_worker_bind_campaign_memory_prunes_future_chat_only_on_rewind(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            prof_dir = base / "sessions" / "testprof"
            chat_read = prof_dir / "chat" / "read"
            chat_read.mkdir(parents=True)
            for idx, turn in enumerate((5, 8, 12), start=1):
                (chat_read / f"{idx:04d}.json").write_text(json.dumps({"turn": turn, "text": f"t{turn}"}), encoding="utf-8")

            fake_profile = mock.Mock()
            fake_profile.folder.return_value = prof_dir
            w = worker.SessionWorker(mock.Mock(), data_dir=base)
            w.process = mock.Mock()
            w.emit = mock.Mock()

            with mock.patch.object(
                campaign_slots,
                "resolve_campaign",
                return_value={"campaign_id": "cid-1", "how": "saved_id"},
            ):
                # Normal pause/resume on turn 12 (max chat turn == 12): keeps turn 12 chat.
                w._bind_campaign_memory(fake_profile, {"turn": 12})
                self.assertEqual(diplomatic_chat.max_recorded_turn(prof_dir / "chat"), 12)
                self.assertEqual(w.campaign_id, "cid-1")

                # Offline save-scum back to turn 8 (max chat turn 12 > 8): prunes >= 8.
                w._bind_campaign_memory(fake_profile, {"turn": 8})
                self.assertEqual(diplomatic_chat.max_recorded_turn(prof_dir / "chat"), 5)

    def test_watch_turns_stops_cleanly_when_different_campaign_loaded_on_turn_drop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            prompt = tmp_dir / "prompt.txt"
            prompt.write_text("Test ruler", encoding="utf-8")
            mem_file = tmp_dir / "scotland.json"
            chat_dir = tmp_dir / "chat"
            (chat_dir / "read").mkdir(parents=True)
            (chat_dir / "read" / "0001.json").write_text(
                json.dumps({"turn": 12, "sender": "mk_fact_england", "recipient": "mk_fact_scotland", "text": "keep me"}),
                encoding="utf-8",
            )
            state_file = tmp_dir / "state.json"
            state_file.write_text(json.dumps({"turn": 12, "player_faction": "mk_fact_england", "factions": []}), encoding="utf-8")

            snap_init = {"turn_number": 12, "is_player_turn": True, "lua_session_id": "sess-A"}
            snap_other_campaign = {"turn_number": 5, "is_player_turn": True, "lua_session_id": "sess-B"}

            probe_calls = iter([
                (snap_init, {"status": "executed"}),
                (snap_other_campaign, {"status": "executed"}),
            ])

            def fake_probe(_timeout: float = 10.0):
                try:
                    return next(probe_calls)
                except StopIteration:
                    return (snap_other_campaign, {"status": "executed"})

            clock = {"t": 100.0}

            def fake_wait_hold(*_args, **kwargs):
                tick_fn = kwargs.get("tick_fn")
                if tick_fn:
                    clock["t"] += 10.0
                    tick_fn()
                return {"status": "stopped", "reason": "stopped"}

            with mock.patch.object(watch_turns.time, "monotonic", side_effect=lambda: clock["t"]):
                res = watch_turns.watch_turns(
                    faction_key="mk_fact_scotland",
                    player_faction_key="mk_fact_england",
                    prompt_file=prompt,
                    memory_file=mem_file,
                    chat_dir=chat_dir,
                    state_file=state_file,
                    lock_native_diplomacy=False,
                    check_running=False,
                    probe_fn=fake_probe,
                    arm_fn=lambda *a, **kw: ({"command_id": "hold-1"}, {"status": "queued"}),
                    wait_hold_fn=fake_wait_hold,
                    wait_any_hold_fn=fake_wait_hold,
                    release_fn=lambda *a, **kw: {"status": "executed"},
                    expected_campaign_id="camp-A",
                    read_campaign_id_fn=lambda: "camp-B",
                    command_path=tmp_dir / "command.json",
                    result_path=tmp_dir / "result.json",
                )

            self.assertEqual(res["status"], "campaign_changed")
            # Campaign A's Turn 12 chat MUST NOT have been pruned!
            self.assertEqual(diplomatic_chat.max_recorded_turn(chat_dir), 12)


if __name__ == "__main__":
    unittest.main()
