"""plan_ahead "early": when drafts start, and answers to the letters of a draft."""

import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ai_agent.faction_ai import run_turn, early_turn
from ai_agent.faction_ai.draft_timing import CLICK, DraftTiming, PLAYER_START


class StartTests(unittest.TestCase):
    def test_unknown_times_mean_the_end_turn_click(self):
        timing = DraftTiming()
        self.assertNotIn(timing.start_for("west", ["east"]), ["east"])
        self.assertEqual(timing.start_for("east", []), PLAYER_START)
        self.assertEqual(timing.start_for("west", ["east"]), CLICK)
        timing.draft_took("west", 40)
        self.assertNotIn(timing.start_for("west", ["east"]), ["east"])

    def test_promotes_second_and_third_faction_to_player_start_when_click_is_too_late(self):
        timing = DraftTiming()
        timing.end_turn_clicked(1, 0.0)
        timing.turn_reached("f1", 1, 12.0, drafted=True)
        timing.turn_reached("f2", 1, 32.0, drafted=True)
        timing.turn_reached("f3", 1, 70.0, drafted=True)
        for fk in ("f1", "f2", "f3"):
            timing.draft_took(fk, 35.0)
        # f1 (12s) and f2 (32s) arrive before 35+3=38s -> both move up to PLAYER_START!
        self.assertEqual(timing.start_for("f1", []), PLAYER_START)
        self.assertEqual(timing.start_for("f2", ["f1"]), PLAYER_START)
        # f3 arrives 58s after f1 (>= 38s), 38s after f2 (>= 38s) -> starts at f2 (freshest!)
        self.assertEqual(timing.start_for("f3", ["f1", "f2"]), "f2")

    def test_fast_late_single_faction_waits_for_end_turn_click(self):
        timing = DraftTiming()
        timing.end_turn_clicked(1, 0.0)
        timing.turn_reached("late_fac", 1, 45.0, drafted=True)
        timing.draft_took("late_fac", 15.0)
        # 45s >= 15 + 3 -> even the first faction can safely wait until End Turn click!
        self.assertEqual(timing.start_for("late_fac", []), CLICK)

    def test_subtracts_earlier_draft_wait_so_round_one_does_not_inflate_gaps(self):
        timing = DraftTiming()
        timing.end_turn_clicked(1, 0.0)
        # f1 arrived at 15s and waited 20s for its Round-1 draft -> f2 arrived at 55s (true wait-free gap = 35s).
        timing.turn_reached("f1", 1, 15.0, drafted=True, draft_wait_s=20.0)
        timing.turn_reached("f2", 1, 55.0, drafted=True, draft_wait_s=0.0)
        timing.draft_took("f2", 40.0)
        # Without subtracting f1's 20s wait, click->f2 would look like 55s >= 43s (wrong!).
        # With subtraction, click->f2 is 35s < 43s -> correctly promoted to PLAYER_START.
        self.assertEqual(timing.start_for("f2", ["f1"]), PLAYER_START)

    def test_newly_added_rival_uses_median_draft_time_of_peers(self):
        timing = DraftTiming()
        timing.draft_took("f1", 30.0)
        timing.draft_took("f2", 40.0)
        timing.end_turn_clicked(1, 0.0)
        timing.turn_reached("f1", 1, 10.0, drafted=True)
        timing.turn_reached("new_rival", 1, 25.0, drafted=True)
        # new_rival has no own draft time yet, median peer = 40s -> 25s < 43s -> PLAYER_START.
        self.assertEqual(timing.start_for("new_rival", ["f1"]), PLAYER_START)

    def test_reset_round_clears_inflated_mid_round_reload_gaps(self):
        timing = DraftTiming()
        timing.draft_took("f2", 20.0)
        timing.end_turn_clicked(1, 0.0)
        timing.turn_reached("f1", 1, 10.0, drafted=True)
        timing.reset_round()  # save reloaded mid-round on turn 1
        timing.turn_reached("f2", 1, 500.0, drafted=True)
        self.assertEqual(timing.start_for("f2", ["f1"]), CLICK)  # not fooled by 490s reload gap

    def test_latest_start_that_leaves_enough_time(self):
        timing = DraftTiming()
        timing.draft_took("west", 40)
        for name, now in (("huns", 0), ("east", 30), ("west", 55)):
            timing.turn_reached(name, 1, now, drafted=True)
        self.assertEqual(timing.start_for("west", ["huns", "east"]), "huns")  # east leaves 25 s only
        timing.draft_took("east", 20)
        self.assertEqual(timing.start_for("east", ["huns"]), "huns")

    def test_the_slowest_recent_draft_counts(self):
        timing = DraftTiming()
        timing.turn_reached("east", 1, 0, drafted=True)
        timing.turn_reached("west", 1, 50, drafted=True)
        timing.draft_took("west", 40)
        self.assertEqual(timing.start_for("west", ["east"]), "east")
        timing.draft_took("west", 49)
        self.assertNotIn(timing.start_for("west", ["east"]), ["east"])
        for _ in range(3):
            timing.draft_took("west", 40)
        self.assertEqual(timing.start_for("west", ["east"]), "east")

    def test_turns_without_a_draft_and_other_rounds_teach_nothing(self):
        timing = DraftTiming()
        timing.draft_took("west", 40)
        timing.turn_reached("east", 1, 0, drafted=False)
        timing.turn_reached("west", 1, 90, drafted=True)
        timing.turn_reached("east", 2, 200, drafted=True)
        timing.turn_reached("east", 2, 400, drafted=True)  # the save was loaded again
        self.assertNotIn(timing.start_for("west", ["east"]), ["east"])
        self.assertNotIn(timing.start_for("east", ["west"]), ["west"])


class _Session:
    def __init__(self, *answers):
        self.answers, self.prompts, self.last_usage = list(answers), [], None

    def plan_prompt(self, prompt):
        self.prompts.append(prompt)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return {"plan": answer}


MOVE = {"type": "move_army", "cqi": 1, "x": 5, "y": 5}
BUILD = {"type": "construct_building", "region_key": "rome", "slot_index": 1, "building_key": "farm"}
OWN = {"sender": "ere", "recipient": "wre", "text": "Shall we attack?"}
ANSWER = {"sender": "wre", "recipient": "ere", "text": "Yes, go north."}


class AnswerTests(unittest.TestCase):
    PLAN = {"orders": [MOVE, BUILD], "diplomatic_messages": [{"recipient": "wre", "text": "Shall we attack?"}]}

    def test_the_draft_is_corrected_by_the_answer(self):
        north = {**MOVE, "y": 50}
        more = {"recipient": "wre", "text": "On my way."}
        session = _Session({"orders": [north], "diplomatic_messages": [more]})
        plan, new, _log = run_turn._read_answers(session, self.PLAN, [OWN, ANSWER], "ere")
        self.assertEqual(plan["orders"], [BUILD, north])
        self.assertEqual(new, [more])
        self.assertEqual(len(plan["diplomatic_messages"]), 2)
        self.assertIn("Yes, go north.", session.prompts[0])
        self.assertNotIn("Shall we attack?", session.prompts[0])

    def test_keep_draft_changes_nothing(self):
        plan, new, _log = run_turn._read_answers(_Session({"keep_draft": True}), self.PLAN, [OWN, ANSWER], "ere")
        self.assertEqual((plan["orders"], plan["diplomatic_messages"], new), (self.PLAN["orders"], self.PLAN["diplomatic_messages"], []))

    def test_without_an_answer_or_with_a_failed_app_the_letter_stays_new(self):
        self.assertIsNone(run_turn._read_answers(_Session(), self.PLAN, [OWN], "ere"))
        self.assertIsNone(run_turn._read_answers(_Session(RuntimeError("gone")), self.PLAN, [OWN, ANSWER], "ere"))

    def test_read_letters_are_not_new_at_the_turn_start(self):
        now = {"diplomatic_court_chat": [OWN, ANSWER, {**ANSWER, "text": "Wait!"}]}
        found = early_turn.new_letters({"diplomatic_court_chat": [OWN, ANSWER]}, now)
        self.assertEqual([m["text"] for m in found], ["Wait!"])

    def test_the_exchange_holds_letters_and_answers(self):
        with TemporaryDirectory() as folder, patch.object(run_turn, "_court_reply", return_value=("Yes.", 1.0, {})):
            sent, letters = run_turn._talk_before_turn(
                self.PLAN, faction_key="ere", turn=3, chat_dir=Path(folder), history=[OWN], state={},
                profiles={"wre": (Path("p"), Path("m"))}, settings={"wre": None}, player_faction_key=None, timeout=5,
                include_leader_profile=False,
            )
        self.assertEqual(sent, {"wre": ["Shall we attack?"]})
        self.assertEqual([m["text"] for m in letters], ["Shall we attack?", "Yes."])

    def test_a_dropped_draft_sends_no_letters(self):
        dropped = threading.Event()
        dropped.set()
        with patch.object(run_turn.diplomatic_chat, "send") as send, self.assertRaises(RuntimeError):
            run_turn._talk_before_turn(
                self.PLAN, faction_key="ere", turn=3, chat_dir=Path("unused"), history=[], state={},
                profiles={"wre": (Path("p"), Path("m"))}, settings={"wre": None}, player_faction_key=None, timeout=5,
                include_leader_profile=False, dropped=dropped,
            )
        send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
