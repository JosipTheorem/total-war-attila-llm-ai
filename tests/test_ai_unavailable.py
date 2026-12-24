"""An AI app that fails or runs out of usage must cost as little of the campaign as possible."""

from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ai_agent import usage_limits
from ai_agent.faction_ai import briefing as br
from ai_agent.faction_ai import config
from ai_agent.faction_ai import memory as mem
from ai_agent.faction_ai import run_turn as rt
from ai_agent.faction_ai import watch_turns as wt
from game_controler.start_game_continue import launch_continue
from tests.test_faction_ai import _sample_state

CLAUDE_LIMIT = "claude error: You've hit your 5-hour limit \u00b7 resets 12:40pm (Europe/Zagreb)"
US, THEM = "mk_fact_scotland", "mk_fact_england"


class UsageLimitTextTests(unittest.TestCase):
    NOW = datetime(2026, 12, 22, 10, 22)

    def test_messages_of_the_three_apps(self) -> None:
        for text, expected in {
            CLAUDE_LIMIT: datetime(2026, 12, 22, 12, 40),
            "5-hour limit reached \u2219 resets 3pm": datetime(2026, 12, 22, 15),
            "You're out of extra usage \u00b7 resets 3pm": datetime(2026, 12, 22, 15),
            "You\u2019ve hit your weekly limit \u00b7 resets Dec 26, 5pm": datetime(2026, 12, 26, 17),
            "You've hit your limit \u00b7 resets 3am": datetime(2026, 12, 23, 3),
            "You've hit your usage limit. Upgrade to Plus, or try again at Dec 27th, 2026 2:02 PM.": datetime(2026, 12, 27, 14, 2),
            "You've hit your usage limit. Try again in 1 day 2 hours 3 minutes.": datetime(2026, 12, 23, 12, 25),
            "RESOURCE_EXHAUSTED (code 429): Individual quota reached. Resets in 3h16m34s.": datetime(2026, 12, 22, 13, 38, 34),
            "You've hit your usage limit. Upgrade to Pro or try again later.": None,
            "You've hit your usage limit, or try again at Jul 10th, 2027 2:02 PM.": None,  # not believable
        }.items():
            with self.subTest(text=text):
                self.assertTrue(usage_limits.is_usage_limit(text))
                self.assertEqual(usage_limits.reset_time(text, self.NOW), expected)
        self.assertEqual(usage_limits.limited_model("You've hit your Opus limit \u00b7 resets 3am"), "opus")
        self.assertIsNone(usage_limits.limited_model(CLAUDE_LIMIT))

    def test_other_failures_are_not_limits(self) -> None:
        for text in (
            "Error 429, Message: Resource has been exhausted (e.g. check quota).",
            "claude session timed out after 60.0s waiting for response",
            "Context limit reached \u00b7 /compact or /clear to continue",
            "codex failed: exceeded retry limit, last status: 401 Unauthorized",
        ):
            self.assertFalse(usage_limits.is_usage_limit(text), text)


class FailedModelCallTests(unittest.TestCase):
    """`replies`: what each model call gives, in order; an exception is raised."""

    def _run(self, *replies: object, chat: bool = False, refresh: object = None, **kwargs: object):
        state = _sample_state()
        state["factions"][0]["at_war_with"] = state["factions"][1]["at_war_with"] = []
        state["player_faction"] = "mk_fact_france"  # both factions here are AIs
        for faction in state["factions"]:
            faction["is_human"] = False
        briefing = br.build_briefing(state, US)
        self.prompts: list[str] = []
        self.sessions = 0
        queue = list(replies)
        test = self

        class Session:
            session_kind, uses_native_session, uses_custom_system_prompt, is_alive = "fake", True, False, True

            def __init__(self, **_kwargs: object) -> None:
                test.sessions += 1

            def __enter__(self):
                return self

            def __exit__(self, *_exc: object) -> None:
                self.close()

            def close(self) -> None:
                pass

            def plan_prompt(self, prompt: str) -> dict:
                test.prompts.append(prompt)
                reply = queue.pop(0)
                if isinstance(reply, Exception):
                    raise reply
                return {"plan": reply}

        def submit(batches: list[dict], **_kwargs: object) -> list[dict]:
            return [{"status": "executed", "actions": [
                {"type": a["type"], "ok": a["type"] != "propose_deal", "message": "ai_evaluated outcome=2 accepted=false",
                 "return_value": {"accepted": False}} for a in batch["actions"]
            ]} for batch in batches]

        with tempfile.TemporaryDirectory() as folder:
            self.memory_file = Path(folder) / "memory.json"
            if kwargs.get("memory"):
                mem.save_memory(self.memory_file, kwargs.pop("memory"))
            if chat:
                kwargs.update(chat_dir=Path(folder) / "chat", watched_factions={US, THEM}, chat_profiles={THEM: "archetype_legend_of_total_war.txt"})
            loads = [(state, briefing, True), *([refresh] if refresh else [(state, briefing, True)] * 5)]
            with (
                mock.patch.object(rt, "_load_and_probe_briefing", side_effect=loads),
                mock.patch.object(rt, "TurnSession", side_effect=Session),
                mock.patch.object(rt, "submit_batches", side_effect=submit) as self.submitted,
                mock.patch.object(rt, "_court_reply", return_value=("We agree.", 1.0)),
                mock.patch.object(rt.time, "sleep"),
                mock.patch.object(rt.config, "SKIP_DEAL_ONLY_FOLLOWUP", False),  # the refused deal starts step 2
            ):
                try:
                    return rt.run_faction_turn(
                        execute=True, refresh_state=True, mid_turn=True, strategic_review=False,
                        faction_key=US, player_faction_key="mk_fact_france", memory_file=self.memory_file, **kwargs,
                    )
                finally:
                    self.saved = json.loads(self.memory_file.read_text(encoding="utf-8")) if self.memory_file.is_file() else {}

    DEAL = {"orders": [{"type": "propose_deal", "target_faction_key": THEM, "actions": ["non_aggression_pact", "payments"], "offer_gold": 100}],
            "thought_summary": "Buy a pact."}

    def test_one_failure_is_retried_in_a_fresh_session_with_the_whole_prompt(self) -> None:
        out = self._run(TimeoutError("timed out"), {"orders": [], "thought_summary": "Wait."})
        self.assertIsNone(out["model_error"])
        self.assertIn("Wait.", out["thought_summary"])
        self.assertEqual(self.sessions, 2)
        self.assertEqual(self.prompts[0], self.prompts[1])

    def test_a_retry_in_a_later_step_repeats_the_context_but_no_order(self) -> None:
        out = self._run(self.DEAL, RuntimeError("connection reset"), {"orders": []})
        self.assertIsNone(out["model_error"])
        sent = [a["type"] for call in self.submitted.call_args_list for batch in call.args[0] for a in batch["actions"]]
        self.assertEqual(sent.count("propose_deal"), 1)
        self.assertTrue(self.prompts[2].endswith(self.prompts[1]))
        self.assertGreater(len(self.prompts[2]), len(self.prompts[1]) + 1000)

    def test_a_limit_is_not_retried_and_nothing_is_sent(self) -> None:
        with self.assertRaisesRegex(rt.ModelUnavailableError, "5-hour limit"):
            self._run(RuntimeError(CLAUDE_LIMIT))
        self.assertEqual(len(self.prompts), 1)
        self.submitted.assert_not_called()
        self.assertEqual(self.saved, {})

    def test_two_failures_in_a_row_give_up(self) -> None:
        with self.assertRaisesRegex(rt.ModelUnavailableError, "second"):
            self._run(ValueError("first"), RuntimeError("second"))

    def test_the_plan_made_before_a_talk_is_used_when_the_next_call_fails(self) -> None:
        talk = {**self.DEAL, "diplomatic_messages": [{"recipient": THEM, "text": "Shall we make peace?"}]}
        out = self._run(talk, RuntimeError(CLAUDE_LIMIT), chat=True)
        self.assertEqual([o["type"] for o in out["valid_orders"]], ["propose_deal"])
        self.assertIn("5-hour limit", out["model_error"])
        self.assertEqual((self.submitted.call_count, len(self.prompts), self.saved["last_turn"]), (1, 2, out["turn"]))

    def test_orders_already_in_the_game_are_remembered_when_a_later_step_fails(self) -> None:
        out = self._run(self.DEAL, RuntimeError(CLAUDE_LIMIT))
        self.assertIn("5-hour limit", out["model_error"])
        self.assertEqual((out["steps_executed"], self.saved["last_turn"]), (1, out["turn"]))
        self.assertIn("Buy a pact.", out["thought_summary"])
        self.assertIn(f"{THEM}:non_aggression_pact,payments", " ".join(self.saved["declined_deals"]))

    def test_a_missing_state_after_the_orders_also_keeps_them(self) -> None:
        with mock.patch.object(rt, "_followup_buildables", return_value={}):
            out = self._run(
                {"orders": [{"type": "set_stance", "cqi": 101, "stance": "DEFAULT"}], "thought_summary": "Stand."},
                refresh=rt.StateReadTimeout("state_reader timeout waiting for game."),
            )
        self.assertIsNone(out["model_error"])
        self.assertEqual(self.saved["last_turn"], out["turn"])

    def test_the_model_learns_which_turns_it_missed(self) -> None:
        memory = {**mem.default_memory(US), "last_turn": 10}
        mem.note_unplayed_turns(memory, 11)
        self.assertEqual(memory["recent_history"], [])
        mem.note_unplayed_turns(memory, 15)
        self.assertEqual(memory["recent_history"], [
            "Turn 14: You gave no orders on turns 11-14. Attila's own AI ran the faction."
        ])


class StateRequestTests(unittest.TestCase):
    """A fake Attila answers through the real files. `ignore`: how many requests it never answers."""

    def _ask(self, read, *, ignore: int = 0, locked_once: bool = False) -> tuple[float, int]:
        with tempfile.TemporaryDirectory() as folder:
            request, answer = Path(folder) / "request.txt", Path(folder) / "state.json"
            seen: list[str] = []
            stop = threading.Event()

            def game() -> None:
                while not stop.wait(0.005):
                    text = request.read_text(encoding="utf-8") if request.is_file() else ""
                    if text and text not in seen:
                        seen.append(text)
                        if len(seen) > ignore:
                            temporary = answer.with_suffix(".tmp")
                            temporary.write_text(json.dumps({"request_id": text.split("|")[0]}), encoding="utf-8")
                            temporary.replace(answer)

            real_open, locks = Path.open, [locked_once]

            def open_file(path: Path, *args: object, **kwargs: object):
                if path == answer and locks[0]:
                    locks[0] = False
                    raise PermissionError("locked by another program")
                return real_open(path, *args, **kwargs)

            thread = threading.Thread(target=game, daemon=True)
            thread.start()
            started = time.monotonic()
            try:
                with mock.patch.object(Path, "open", open_file):
                    read(Path(folder))
            finally:
                stop.set()
                thread.join()
            return time.monotonic() - started, len(seen)

    @staticmethod
    def _refresh(folder: Path) -> None:
        with mock.patch.object(rt.app_paths, "state_reader_dir", return_value=folder):
            rt.refresh_live_state(timeout=1.5, focus_factions=[US])

    def test_an_answer_locked_for_a_moment_is_read_on_the_next_look(self) -> None:
        for read in (self._refresh, lambda folder: launch_continue.read_campaign_state(folder, timeout_s=1.5)):
            seconds, requests = self._ask(read, locked_once=True)
            self.assertLess(seconds, 1.0)
            self.assertEqual(requests, 1)

    def test_a_lost_request_is_repeated(self) -> None:
        with mock.patch.object(rt, "STATE_REQUEST_REPEAT_S", 0.2):
            _seconds, requests = self._ask(self._refresh, ignore=1)
            self.assertEqual(requests, 2)
            with self.assertRaises(rt.StateReadTimeout):
                self._ask(self._refresh, ignore=99)


class LeftToAttilaTests(unittest.TestCase):
    """A fake game: each round West moves, then East. `played` says who gave each faction its turn."""

    WEST, EAST = "att_fact_western_roman_empire", "att_fact_eastern_roman_empire"

    def _campaign(self, fail, *, rounds: int, east_agent: str = "claude", minutes_per_turn: int = 10, **kwargs):
        clock = {"now": datetime(2026, 12, 22, 12, 0)}
        game = {"turn": 5, "next": 0, "player": True}
        played: list[tuple[int, str, str]] = []
        events: list[dict] = []
        armed: dict[str, int] = {}
        stop = threading.Event()
        order = [self.WEST, self.EAST]

        def step_game() -> str | None:
            """Advance to the next faction. Returns it when a hold catches it."""
            if game["next"] == len(order):
                game.update(turn=game["turn"] + 1, next=0, player=True)
                if game["turn"] >= 5 + rounds:
                    stop.set()
                return None
            faction = order[game["next"]]
            game.update(next=game["next"] + 1, player=False)
            clock["now"] += timedelta(minutes=minutes_per_turn / 2)
            if armed.get(faction, 10**6) <= game["turn"]:
                del armed[faction]
                return faction
            played.append((game["turn"], faction, "attila"))
            return None

        def arm(faction, *, min_turn, **_kwargs):
            armed[faction] = min_turn
            return {"command_id": f"hold-{faction}-{min_turn}"}, {"status": "queued"}

        def wait_any(pending, *, tick_fn, **_kwargs):
            while True:
                tick_fn()
                if stop.is_set():
                    raise wt._WatchInterrupted("stopped")
                faction = step_game()
                if faction:
                    self.assertIn(faction, pending)
                    return {"status": "held", "faction_key": faction, "hold_result": {"after": {"turn_number": game["turn"]}}}

        def run_turn(*, faction_key, **_kwargs):
            error = fail(clock["now"], faction_key)
            if isinstance(error, Exception):
                played.append((game["turn"], faction_key, "frozen"))
                raise error
            played.append((game["turn"], faction_key, "ai"))
            return {"turn": game["turn"], "valid_orders": [], "rejected_orders": [], "model_error": error}

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return clock["now"]

        with (
            tempfile.TemporaryDirectory() as folder,
            mock.patch.object(wt, "datetime", Clock),
            mock.patch.object(wt.sw_write, "write_command"),
            mock.patch.object(wt.sw_write, "wait_for_result", return_value={"status": "executed"}),
        ):
            personality = Path(folder) / "p.txt"
            personality.write_text("Rule.", encoding="utf-8")

            def on_event(event):
                events.append(event)
                if event["event"] == "ai_unavailable":
                    for faction in event["factions"]:
                        armed.pop(faction, None)

            out = wt.watch_turns(
                faction_key=self.WEST, player_faction_key="att_fact_axum", prompt_file=personality,
                memory_file=Path(folder) / "w.json", additional_factions={self.EAST: (personality, Path(folder) / "e.json")},
                ai_settings_by_faction={
                    self.WEST: config.AISettings("claude", "opus", "low"), self.EAST: config.AISettings(east_agent, None, None),
                },
                command_path=Path(folder) / "command.json", result_path=Path(folder) / "result.json",
                check_running=False, lock_native_diplomacy=False, poll_interval_s=0.0, post_execute_wait_s=0.0,
                probe_fn=lambda _t: ({"turn_number": game["turn"], "is_player_turn": game["player"], "blocking_ui": [],
                                      "pending_battle": {"is_active": False}}, {}),
                arm_fn=arm, wait_any_hold_fn=wait_any, run_turn_fn=run_turn,
                wait_phase_fn=lambda *_a, **_k: {"status": "ready", "snapshot": {"turn_number": game["turn"]}},
                release_fn=lambda *_a, **_k: {"status": "executed"}, sleep_fn=lambda _s: step_game(),
                stop_event=stop, on_event_fn=on_event, **kwargs,
            )
        return played, events, out

    @staticmethod
    def _limit_until_1240(now: datetime, _faction: str) -> Exception | None:
        return rt.ModelUnavailableError(CLAUDE_LIMIT) if datetime(2026, 12, 22, 12, 12) <= now < datetime(2026, 12, 22, 12, 40) else None

    def test_attila_plays_both_until_the_limit_resets(self) -> None:
        played, events, out = self._campaign(self._limit_until_1240, rounds=8, native_ai_fallback=True)
        by = {(turn, "W" if faction == self.WEST else "E"): who for turn, faction, who in played}
        # West finds the limit at 12:15, so that turn stands still. From then on both are Attila's.
        # At 12:41 round 9 is already running, so both AIs come back with round 10.
        self.assertEqual([by[t, "W"] for t in range(5, 13)], ["ai", "frozen", "attila", "attila", "attila", "ai", "ai", "ai"])
        self.assertEqual([by[t, "E"] for t in range(5, 13)], ["ai", "attila", "attila", "attila", "attila", "ai", "ai", "ai"])
        self.assertEqual([e["event"] for e in events if e["event"] in ("ai_unavailable", "ai_available", "error")],
                         ["ai_unavailable", "ai_available"])
        paused = next(e for e in events if e["event"] == "ai_unavailable")
        self.assertEqual((paused["until"], paused["limit"], len(paused["factions"])), ("2026-12-22T12:41", True, 2))
        self.assertEqual(out["status"], "stopped")

    def test_a_faction_on_another_ai_app_plays_on(self) -> None:
        def fail(now, faction):
            return self._limit_until_1240(now, faction) if faction == self.WEST else None

        played, events, _out = self._campaign(fail, rounds=8, east_agent="codex", native_ai_fallback=True)
        self.assertEqual({who for _t, faction, who in played if faction == self.EAST}, {"ai"})
        west = [who for _t, faction, who in played if faction == self.WEST]
        self.assertEqual((west.count("frozen"), west[0], west[-1]), (1, "ai", "ai"))
        self.assertGreater(west.count("attila"), 1)

    def test_a_limit_found_after_the_orders_pauses_from_the_next_turn(self) -> None:
        def fail(now, faction):
            error = self._limit_until_1240(now, faction)
            return str(error) if error else None

        played, _events, _out = self._campaign(fail, rounds=6, native_ai_fallback=True)
        self.assertNotIn("frozen", {who for *_x, who in played})
        self.assertIn("attila", {who for *_x, who in played})

    def test_a_game_that_does_not_answer_costs_only_that_turn(self) -> None:
        def fail(now, faction):
            slow = faction == self.WEST and now < datetime(2026, 12, 22, 12, 6)
            return rt.StateReadTimeout("state_reader timeout waiting for game.") if slow else None

        played, events, _out = self._campaign(fail, rounds=3, native_ai_fallback=True)
        self.assertEqual([who for _t, _f, who in played], ["frozen", *["ai"] * 5])
        self.assertEqual([e["event"] for e in events if e["event"] in ("turn_skipped", "ai_unavailable", "error")], ["turn_skipped"])

    def test_without_the_fallback_a_failed_turn_still_stops_the_watcher(self) -> None:
        played, events, out = self._campaign(self._limit_until_1240, rounds=8)
        self.assertEqual((out["status"], played[-1][2]), ("error", "frozen"))
        self.assertIn("error", [e["event"] for e in events])

    def _limit_with_real_holds(self, *, east_already_held: bool) -> tuple[list[dict], dict, list[dict]]:
        sent: list[dict] = []
        waits: list[dict] = []
        holds: dict[str, str] = {}
        arm = wt.arm_faction_hold
        with (
            mock.patch.object(wt.sw_write, "write_command", side_effect=lambda command, *_a, **_k: sent.append(command)),
            mock.patch.object(wt.sw_write, "wait_for_result", return_value={"status": "executed"}),
            tempfile.TemporaryDirectory() as folder,
        ):
            personality = Path(folder) / "p.txt"
            personality.write_text("Rule.", encoding="utf-8")
            stop = threading.Event()

            def run_turn(**_kwargs: object) -> dict:
                holds.update({c["faction_key"]: c["command_id"] for c in sent
                              if any(a["type"] == "disable_movement_for_faction" for a in c["actions"])})
                if east_already_held:
                    results = Path(folder) / "results"
                    results.mkdir(exist_ok=True)
                    (results / f"{holds[self.EAST]}.json").write_text(
                        json.dumps({"command_id": holds[self.EAST], "status": "executed"}), encoding="utf-8")
                raise rt.ModelUnavailableError(CLAUDE_LIMIT)

            def wait_any(pending: dict, **_kwargs: object) -> dict:
                waits.append(dict(pending))
                if len(waits) > 1:
                    raise wt._WatchInterrupted("stopped")
                return {"status": "held", "faction_key": self.WEST, "hold_result": {"after": {"turn_number": 5}}}

            wt.watch_turns(
                faction_key=self.WEST, player_faction_key="att_fact_axum", prompt_file=personality,
                memory_file=Path(folder) / "w.json", additional_factions={self.EAST: (personality, Path(folder) / "e.json")},
                agent="claude", ai_settings_by_faction={k: config.AISettings("claude", None, None) for k in (self.WEST, self.EAST)},
                command_path=Path(folder) / "command.json", result_path=Path(folder) / "result.json",
                check_running=False, lock_native_diplomacy=False, native_ai_fallback=True, arm_fn=arm, stop_event=stop,
                probe_fn=lambda _t: ({"turn_number": 5, "is_player_turn": True}, {}),
                wait_any_hold_fn=wait_any,
                wait_phase_fn=lambda *_a, **_k: {"status": "ready", "snapshot": {"turn_number": 5}},
                run_turn_fn=run_turn,
                release_fn=lambda *_a, **_k: {"status": "executed"}, sleep_fn=lambda _s: stop.set(),
            )
        return sent, holds, waits

    def test_armed_holds_of_the_same_app_are_cancelled_in_the_game(self) -> None:
        sent, holds, waits = self._limit_with_real_holds(east_already_held=False)
        cleared = [a["target_command_id"] for c in sent for a in c["actions"] if a["type"] == "clear_pending"]
        self.assertIn(holds[self.EAST], cleared)
        self.assertEqual(len(waits), 1)

    def test_a_faction_the_game_already_holds_stays_watched(self) -> None:
        _sent, holds, waits = self._limit_with_real_holds(east_already_held=True)
        self.assertEqual(waits[1], {self.EAST: holds[self.EAST]})


if __name__ == "__main__":
    unittest.main()
