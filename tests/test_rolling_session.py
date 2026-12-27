"""Tests for rolling multi-turn sessions, safe diff briefings, and Codex rollout cleanup."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ai_agent.codex_agent import client as codex_client
from ai_agent.faction_ai import config, rolling_session


class _FakeSess:
    def __init__(self, *, alive: bool = True, native: bool = True, stale: bool = False) -> None:
        self.is_alive = alive
        self.uses_native_session = native
        self._stale = stale
        self.closed = False

    def is_stale(self) -> bool:
        return self._stale

    def close(self) -> None:
        self.closed = True
        self.is_alive = False


def _briefing(treasury: int = 5000, *, reg1_po: int = 10, map_text: str = "MAP_A") -> dict:
    return {
        "turn": 1,
        "our_faction": {
            "key": "ere",
            "treasury": treasury,
            "regions": [
                {"key": "r1", "public_order": reg1_po, "slots": ["0:town_1"], "build_options": [{"slot_index": 1, "building_key": "farm", "cost": 500}]},
                {"key": "r2", "public_order": 15, "slots": ["0:town_2"], "build_options": [{"slot_index": 1, "building_key": "market", "cost": 800}]},
            ],
            "armies": [{"cqi": 1, "x": 10, "y": 20}],
        },
        "notable_factions": {
            "tactical": [{"key": "huns", "rel": "at_war"}],
            "distant": [{"key": "franks", "rank": 5}],
        },
        "ascii_map": map_text,
    }


class RollingPolicyTests(unittest.TestCase):
    def test_provider_windows(self):
        with mock.patch.object(config, "ROLLING_SESSION_TURNS", 3):
            self.assertEqual(rolling_session.rolling_window_for("claude", faction_count=4), (3, 270.0))
            self.assertEqual(rolling_session.rolling_window_for("codex", faction_count=4), (3, 270.0))
            self.assertEqual(rolling_session.rolling_window_for("agy", faction_count=4), (3, 270.0))
            self.assertEqual(rolling_session.rolling_window_for("ollama", faction_count=1), (3, 1500.0))
            self.assertEqual(rolling_session.rolling_window_for("ollama", faction_count=2), (1, 0.0))
            self.assertEqual(rolling_session.rolling_window_for("player2", faction_count=1), (1, 0.0))
        with mock.patch.object(config, "ROLLING_SESSION_TURNS", 1):
            self.assertEqual(rolling_session.rolling_window_for("claude", faction_count=1), (1, 0.0))

    def test_can_reuse_checks_window_idle_consecutive_turn_and_config(self):
        sess = _FakeSess()
        state = rolling_session.RollingSessionState(
            session=sess, agent="claude", model="sonnet", thinking="low",
            system_prompt="SYS", turn_num=5, turns_used=1, last_used_at=100.0,
        )
        kw = dict(agent="claude", model="sonnet", thinking="low", system_prompt="SYS", turn_num=6, faction_count=2)
        self.assertTrue(rolling_session.can_reuse(state, now=200.0, **kw))
        # Idle > 270s -> reset before 5m cache expires
        self.assertFalse(rolling_session.can_reuse(state, now=371.0, **kw))
        # Non-consecutive turn (save reload) -> reset
        self.assertFalse(rolling_session.can_reuse(state, now=200.0, **{**kw, "turn_num": 5}))
        # Window exhausted (turns_used == 3) -> reset
        state.turns_used = 3
        self.assertFalse(rolling_session.can_reuse(state, now=200.0, **kw))
        state.turns_used = 1
        # Model changed -> reset
        self.assertFalse(rolling_session.can_reuse(state, now=200.0, **{**kw, "model": "opus"}))
        # Dead session -> reset
        sess.is_alive = False
        self.assertFalse(rolling_session.can_reuse(state, now=200.0, **kw))

    def test_apply_rolling_diff_omits_only_identical_semi_static_sections(self):
        b1 = _briefing(treasury=5000, reg1_po=10, map_text="MAP_A")
        regs, distant, amap = rolling_session.capture_snapshot(b1)
        state = rolling_session.RollingSessionState(
            session=_FakeSess(), agent="claude", model="sonnet", thinking="low",
            system_prompt="SYS", turn_num=1, prev_regions=regs, prev_distant=distant, prev_ascii_map=amap,
        )
        # Turn 2: r1 changed (public_order 10 -> 8) but its slots/build_options are unchanged; r2 identical
        b2 = _briefing(treasury=6200, reg1_po=8, map_text="MAP_A")
        diff, stats = rolling_session.apply_rolling_diff(b2, state)
        r1, r2 = diff["our_faction"]["regions"]
        # What the ruler can build is always listed, also for the identical region
        self.assertEqual(r2, {"key": "r2", "build_options": b2["our_faction"]["regions"][1]["build_options"]})
        self.assertEqual(r1["public_order"], 8)
        self.assertNotIn("slots", r1)
        self.assertEqual(r1["build_options"], b2["our_faction"]["regions"][0]["build_options"])
        self.assertEqual(r1["same_as_last_turn"], ["slots"])
        self.assertEqual(diff["our_faction"]["unchanged_regions"], ["r2"])
        self.assertEqual(diff["our_faction"]["treasury"], 6200)
        self.assertNotIn("distant", diff["notable_factions"])
        self.assertTrue(diff["notable_factions"]["distant_unchanged"])
        self.assertNotIn("ascii_map", diff)
        self.assertTrue(diff["ascii_map_unchanged"])
        self.assertEqual(stats["regions_omitted"], 1)
        self.assertEqual(stats["region_fields_omitted"], 1)
        self.assertEqual(stats["map_omitted"], 1)
        self.assertGreater(stats["chars_saved"], 0)
        # Input briefing was not mutated
        self.assertEqual(len(b2["our_faction"]["regions"]), 2)
        self.assertIn("slots", b2["our_faction"]["regions"][0])


class CodexRolloutCleanupTests(unittest.TestCase):
    def test_cleanup_exec_rollout_deletes_matching_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            sess_dir = Path(tmp) / "sessions" / "2026" / "12" / "26"
            sess_dir.mkdir(parents=True)
            target = sess_dir / "rollout-2026-12-26T18-00-00-019b5abc12345678.jsonl"
            other = sess_dir / "rollout-2026-12-26T18-00-00-9999999999999999.jsonl"
            target.write_text("{}", encoding="utf-8")
            other.write_text("{}", encoding="utf-8")
            with mock.patch.dict(os.environ, {"CODEX_HOME": tmp}):
                codex_client._cleanup_exec_rollout("019b5abc12345678")
            self.assertFalse(target.exists())
            self.assertTrue(other.exists())


class CodexClosedSessionTests(unittest.TestCase):
    def test_a_session_closed_while_it_answers_starts_no_new_call(self):
        session = codex_client.CodexSession(timeout=5)
        app = mock.Mock(thread_id="t")

        def closed_by_another_thread(_prompt):
            session.close()
            raise RuntimeError("codex app-server ended stream unexpectedly")

        app.ask.side_effect = closed_by_another_thread
        session._app = app
        with mock.patch.object(codex_client, "run_with_tree_timeout") as run, self.assertRaisesRegex(RuntimeError, "ended stream"):
            session.ask("front prompt")
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
