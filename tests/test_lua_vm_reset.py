"""Unit tests for campaign Lua VM reset detection and auto-rearm in watch_turns."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from ai_agent.faction_ai import watch_turns as wt


def _sample_state() -> dict:
    return {
        "turn": 1,
        "campaign_name": "main_attila",
        "player_faction": "att_fact_western_roman_empire",
        "factions": [
            {
                "key": "att_fact_eastern_roman_empire",
                "name": "Eastern Roman Empire",
                "treasury": 5000,
                "regions": ["att_reg_thracia_constantinopolis"],
                "forces": [],
                "characters": [],
                "at_war_with": [],
                "allied_with": ["att_fact_western_roman_empire"],
                "trading_with": ["att_fact_western_roman_empire"],
            },
            {
                "key": "mk_fact_scotland",
                "name": "Kingdom of Scotland",
                "treasury": 3000,
                "regions": ["att_reg_eildon"],
                "forces": [],
                "characters": [],
                "at_war_with": [],
                "allied_with": [],
                "trading_with": [],
            },
            {
                "key": "mk_fact_wales",
                "name": "Kingdom of Wales",
                "treasury": 2000,
                "regions": ["att_reg_segontium"],
                "forces": [],
                "characters": [],
                "at_war_with": [],
                "allied_with": [],
                "trading_with": [],
            },
        ],
        "regions": [],
    }


class TestLuaVmResetRecovery(unittest.TestCase):
    def test_watch_turns_rearms_after_lua_vm_reset_manual_battle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            p1 = td_path / "p1.txt"
            m1 = td_path / "m1.json"
            s1 = td_path / "state.json"
            res_path = td_path / "result.json"
            p1.write_text("One", encoding="utf-8")
            s1.write_text(json.dumps(_sample_state()), encoding="utf-8")

            armed_calls: list[tuple[str, int | None, str]] = []
            lock_calls: list[str] = []
            probe_seq = iter([
                {"turn_number": 1, "is_player_turn": True, "blocking_ui": [], "pending_command_ids": []},
                {"turn_number": 2, "is_player_turn": True, "blocking_ui": [], "pending_command_ids": []},
                {"turn_number": 2, "is_player_turn": True, "blocking_ui": [], "pending_command_ids": ["h-3"]},
            ])
            wait_calls = {"n": 0}

            def fake_arm(fk, min_turn=1, **_kw):
                cid = f"h-{len(armed_calls) + 1}"
                armed_calls.append((fk, min_turn, cid))
                return {"command_id": cid}, {}

            def fake_wait_hold(cmd_id, *, tick_fn=None, **_kw):
                wait_calls["n"] += 1
                if wait_calls["n"] == 2 and tick_fn is not None:
                    tick_fn()
                t_num = 1 if wait_calls["n"] == 1 else 2
                return {"status": "held", "command_id": cmd_id, "hold_result": {"after": {"turn_number": t_num}}}

            turns_seen: list[int] = []
            res = wt.watch_turns(
                agent="agy",
                faction_key="att_fact_eastern_roman_empire",
                player_faction_key="att_fact_western_roman_empire",
                prompt_file=p1,
                memory_file=m1,
                state_file=s1,
                result_path=res_path,
                max_turns=2,
                interactive=True,
                lock_native_diplomacy=True,
                lock_diplomacy_fn=lambda fk, **_kw: (
                    lock_calls.append(fk) or {"status": "executed", "actions": [{"message": "locked"}]}
                ),
                check_running=False,
                arm_fn=fake_arm,
                wait_hold_fn=fake_wait_hold,
                wait_phase_fn=lambda *_a, **_kw: {"status": "ready"},
                run_turn_fn=lambda **_kw: (
                    turns_seen.append(len(turns_seen) + 1)
                    or {"turn": len(turns_seen), "valid_orders": [], "rejected_orders": []}
                ),
                release_fn=lambda *_a, **_kw: {"status": "released"},
                probe_fn=lambda *_a, **_kw: (
                    next(probe_seq, {"turn_number": 2, "is_player_turn": False, "blocking_ui": [], "pending_command_ids": ["h-3"]}),
                    {},
                ),
                poll_interval_s=0.0,
                sleep_fn=lambda _s: None,
            )
            self.assertEqual(res["status"], "completed")
            self.assertEqual(res["turns_handled"], 2)
            self.assertEqual(armed_calls, [
                ("att_fact_eastern_roman_empire", 1, "h-1"),
                ("att_fact_eastern_roman_empire", 2, "h-2"),
                ("att_fact_eastern_roman_empire", 2, "h-3"),
            ])
            self.assertEqual(len(lock_calls), 2)

    def test_watch_turns_mid_ai_turn_manual_battle_rearms_peers_locks_and_skips_force_end_turn(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            p1, p2 = td_path / "p1.txt", td_path / "p2.txt"
            m1, m2 = td_path / "m1.json", td_path / "m2.json"
            s1 = td_path / "state.json"
            res_path = td_path / "result.json"
            p1.write_text("One", encoding="utf-8")
            p2.write_text("Two", encoding="utf-8")
            s1.write_text(json.dumps(_sample_state()), encoding="utf-8")

            armed_calls: list[tuple[str, int | None, str]] = []
            lock_calls: list[str] = []
            release_force_flags: list[bool] = []
            probe_seq = iter([
                {"turn_number": 1, "is_player_turn": True, "blocking_ui": [], "lua_session_id": "sid-1", "pending_command_ids": []},
                {"turn_number": 1, "is_player_turn": False, "active_faction": "mk_fact_scotland", "blocking_ui": [{"id": "popup_pre_battle"}], "pending_battle": {"is_active": True}, "lua_session_id": "sid-1"},
                {"turn_number": 2, "is_player_turn": True, "active_faction": "mk_fact_england", "blocking_ui": [], "pending_battle": {"is_active": False}, "lua_session_id": "sid-2", "pending_command_ids": []},
            ])

            def fake_arm(fk, min_turn=1, **_kw):
                cid = f"h-{fk}-{len(armed_calls) + 1}"
                armed_calls.append((fk, min_turn, cid))
                return {"command_id": cid}, {}

            def fake_release(_fk, *, force_end_turn=False, **_kw):
                release_force_flags.append(bool(force_end_turn))
                return {"status": "released"}

            res = wt.watch_turns(
                agent="agy",
                faction_key="mk_fact_scotland",
                player_faction_key="mk_fact_england",
                prompt_file=p1,
                memory_file=m1,
                additional_factions={"mk_fact_wales": (p2, m2)},
                state_file=s1,
                result_path=res_path,
                max_turns=1,
                interactive=True,
                lock_native_diplomacy=True,
                lock_diplomacy_fn=lambda fk, **_kw: (
                    lock_calls.append(fk) or {"status": "executed", "actions": [{"message": "locked"}]}
                ),
                check_running=False,
                arm_fn=fake_arm,
                wait_any_hold_fn=lambda pm, **_kw: {
                    "status": "held",
                    "faction_key": "mk_fact_scotland",
                    "hold_result": {"after": {"turn_number": 1}},
                },
                wait_phase_fn=lambda *_a, **_kw: {"status": "ready"},
                run_turn_fn=lambda **_kw: {"turn": 1, "valid_orders": [], "rejected_orders": []},
                release_fn=fake_release,
                probe_fn=lambda *_a, **_kw: (
                    next(probe_seq, {"turn_number": 2, "is_player_turn": True, "blocking_ui": [], "lua_session_id": "sid-2", "pending_command_ids": []}),
                    {},
                ),
                poll_interval_s=0.0,
                sleep_fn=lambda _s: None,
            )
            self.assertEqual(res["status"], "completed")
            self.assertEqual(len(lock_calls), 4)
            wales_arms = [a for a in armed_calls if a[0] == "mk_fact_wales"]
            self.assertEqual(len(wales_arms), 2)
            self.assertEqual(release_force_flags, [False])

    def test_watch_turns_session_id_change_triggers_rearm_even_when_hold_requeued(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            p1 = td_path / "p1.txt"
            m1 = td_path / "m1.json"
            s1 = td_path / "state.json"
            res_path = td_path / "result.json"
            p1.write_text("One", encoding="utf-8")
            s1.write_text(json.dumps(_sample_state()), encoding="utf-8")

            armed_calls: list[str] = []
            lock_calls: list[str] = []
            probe_seq = iter([
                {"turn_number": 1, "is_player_turn": True, "blocking_ui": [], "lua_session_id": "sid-1", "pending_command_ids": []},
                {"turn_number": 1, "is_player_turn": False, "active_faction": "att_fact_eastern_roman_empire", "blocking_ui": [], "lua_session_id": "sid-1", "pending_command_ids": []},
                {"turn_number": 2, "is_player_turn": True, "blocking_ui": [], "lua_session_id": "sid-2", "pending_command_ids": ["h-2"]},
            ])
            wait_calls = {"n": 0}

            def fake_arm(fk, min_turn=1, **_kw):
                cid = f"h-{len(armed_calls) + 1}"
                armed_calls.append(cid)
                return {"command_id": cid}, {}

            def fake_wait_hold(cmd_id, *, tick_fn=None, **_kw):
                wait_calls["n"] += 1
                if wait_calls["n"] == 2 and tick_fn is not None:
                    tick_fn()
                t_num = 1 if wait_calls["n"] == 1 else 2
                return {"status": "held", "command_id": cmd_id, "hold_result": {"after": {"turn_number": t_num}}}

            res = wt.watch_turns(
                agent="agy",
                faction_key="att_fact_eastern_roman_empire",
                player_faction_key="att_fact_western_roman_empire",
                prompt_file=p1,
                memory_file=m1,
                state_file=s1,
                result_path=res_path,
                max_turns=2,
                interactive=True,
                lock_native_diplomacy=True,
                lock_diplomacy_fn=lambda fk, **_kw: (
                    lock_calls.append(fk) or {"status": "executed", "actions": [{"message": "locked"}]}
                ),
                check_running=False,
                arm_fn=fake_arm,
                wait_hold_fn=fake_wait_hold,
                wait_phase_fn=lambda *_a, **_kw: {"status": "ready"},
                run_turn_fn=lambda **_kw: {"turn": 1 if len(armed_calls) == 1 else 2, "valid_orders": [], "rejected_orders": []},
                release_fn=lambda *_a, **_kw: {"status": "released"},
                probe_fn=lambda *_a, **_kw: (
                    next(probe_seq, {"turn_number": 2, "is_player_turn": False, "blocking_ui": [], "lua_session_id": "sid-2", "pending_command_ids": ["h-3"]}),
                    {},
                ),
                poll_interval_s=0.0,
                sleep_fn=lambda _s: None,
            )
            self.assertEqual(res["status"], "completed")
            self.assertEqual(armed_calls, ["h-1", "h-2", "h-3"])
            self.assertEqual(len(lock_calls), 2)


if __name__ == "__main__":
    unittest.main()
