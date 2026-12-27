"""Shorter waits: the result file Attila decodes before every command, and calls that hang."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from ai_agent.faction_ai import config, run_turn
from ai_agent.faction_ai.draft_timing import DraftTiming
from ai_agent.faction_ai.planner import TurnSession
from state_writer import write


class LastResultTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        (self.dir / "results").mkdir()
        self.result = self.dir / "result.json"

    def _save(self, *, receipt: bool = True, **more) -> dict:
        data = {"command_id": "watch_prep-1", "status": "executed", "after": {"is_player_turn": False},
                "actions": [{"type": "watch_prep"}], "prepared": {"text": "x" * 20000}, **more}
        for path in [self.result, *([self.dir / "results/watch_prep-1.json"] if receipt else [])]:
            path.write_text(json.dumps(data), encoding="utf-8")
            os.utime(path, (1000, 1000))
        return data

    def test_the_briefing_leaves_result_json_before_the_next_command(self) -> None:
        full = self._save()
        write.write_command({"command_id": "next-1", "actions": []}, self.dir / "command.json")
        slim = json.loads(self.result.read_text(encoding="utf-8"))
        self.assertEqual(slim, {k: v for k, v in full.items() if k != "prepared"})
        self.assertEqual(self.result.stat().st_mtime, 1000)  # end_turn.py reads the file time
        self.assertEqual(write.wait_for_result("watch_prep-1", self.result, timeout_s=1), full)

    def test_nothing_is_dropped_without_a_full_receipt(self) -> None:
        full = self._save(receipt=False)
        self.assertFalse(write.drop_prepared_from_last_result(self.result))
        self.assertEqual(json.loads(self.result.read_text(encoding="utf-8")), full)


class HangingCallTests(unittest.TestCase):
    def test_one_hanging_draft_does_not_change_the_usual_time(self) -> None:
        timing = DraftTiming()
        self.assertIsNone(timing.usual_seconds("a"))
        for seconds in (20, 22, 314, 21):
            timing.draft_took("a", seconds)
        self.assertEqual(timing.usual_seconds("a"), 22)

    def test_front_agents_get_the_time_of_the_draft_within_limits(self) -> None:
        made = []
        def fake(**kw):
            made.append(kw["timeout"])
            return SimpleNamespace(prestart=lambda: None)
        session = SimpleNamespace(agent="codex", model=None, thinking=None, timeout=300.0, draft_seconds=None)
        with mock.patch.object(run_turn, "TurnSession", side_effect=fake):
            for seconds in (None, 12.0, 40.0, 200.0):
                session.draft_seconds = seconds
                run_turn.start_front_agents(session, 1)
            session.agent, session.draft_seconds = "ollama", 12.0
            run_turn.start_front_agents(session, 1)
        self.assertEqual(made, [60.0, 25.0, 40.0, 60.0, float(config.OLLAMA_MIN_TIMEOUT_S)])

    def test_set_timeout_reaches_the_client(self) -> None:
        session = TurnSession(agent="codex", timeout=300.0)
        self.addCleanup(session.close)
        session.set_timeout(75)
        self.assertEqual((session.timeout, session._native.timeout), (75.0, 75.0))


if __name__ == "__main__":
    unittest.main()
