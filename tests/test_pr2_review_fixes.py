"""Regression tests for PR #2 review fixes (early mode, fronts, change_filter, unfinished orders, rolling sessions, clients, tools)."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from ai_agent.codex_agent import client as codex_client
from ai_agent.faction_ai import (
    change_filter,
    config,
    executor,
    front_checks,
    memory as mem_mod,
    movement,
    plan_ahead,
    planner,
    prompt_format,
    rolling_session,
    run_turn,
    unfinished_orders as uo,
)
from ai_agent.ollama_agent import client as ollama_client
from campaign_data.live_test import read_compact_prompt, run_live_test


class UnfinishedOrdersFixTests(unittest.TestCase):
    def test_earlier_capture_does_not_drop_new_unfinished_attack(self) -> None:
        memory = {
            "_unfinished_orders": {
                "10": {"turn": 9, "what": "attack on reg_york", "target_region": "reg_york", "target_cqi": None},
            },
            "combat_history": [
                {"army_cqi": 10, "target_region": "reg_york", "target_cqi": None, "captured": True, "turn": 3},
            ],
        }
        briefing = {"our_faction": {"armies": [{"cqi": 10, "x": 50, "y": 50, "is_besieging": False}]}}
        uo.show_unfinished_orders(memory, briefing)
        self.assertIn("10", memory["_unfinished_orders"])
        self.assertIn("unfinished_order", briefing["our_faction"]["armies"][0])

    def test_refused_settlement_entry_not_recorded_as_continuing_march(self) -> None:
        orders = [{"type": "enter_settlement", "cqi": 10, "target_region_key": "reg_mt"}]
        outcomes = [{
            "cqi": 10, "status": "settlement_not_entered", "movement_left_pct": 60,
            "to_xy": [10, 10], "requested_xy": [11, 10], "dispatched_xy": [[11, 10]],
        }]
        pending = uo.unfinished_orders(orders, outcomes, [], [{"cqi": 10}], {}, turn=5)
        self.assertEqual(pending, {})

    def test_enter_settlement_stopped_adjacent_is_not_cleared_until_inside(self) -> None:
        orders = [{"type": "enter_settlement", "cqi": 10, "target_region_key": "reg_a"}]
        outcomes = [{
            "cqi": 10, "status": "settlement_not_entered", "movement_left_pct": 0,
            "to_xy": [10, 10], "requested_xy": [11, 10], "dispatched_xy": [[11, 10]],
        }]
        pending = uo.unfinished_orders(orders, outcomes, [], [{"cqi": 10}], {}, turn=5)
        self.assertTrue(pending["10"]["enter_settlement"])
        memory = {"_unfinished_orders": pending}
        briefing = {"our_faction": {"armies": [{"cqi": 10, "x": 10, "y": 10, "in_settlement": False}]}}
        uo.show_unfinished_orders(memory, briefing)
        self.assertIn("10", memory["_unfinished_orders"])
        briefing["our_faction"]["armies"][0]["in_settlement"] = True
        uo.show_unfinished_orders(memory, briefing)
        self.assertNotIn("10", memory["_unfinished_orders"])

    def test_resting_stance_clears_unfinished_order(self) -> None:
        earlier = {"10": {"turn": 4, "xy": [20, 20], "what": "march to (20, 20)"}}
        pending = uo.unfinished_orders(
            [{"type": "set_stance", "cqi": 10, "stance": "MUSTER"}], [], [], [{"cqi": 10}], earlier, turn=5,
        )
        self.assertEqual(pending, {})


class PlanAheadAndChangeFilterFixTests(unittest.TestCase):
    def test_leave_muster_first_prepends_default_even_with_post_march_stance(self) -> None:
        briefing = {"our_faction": {"armies": [{"cqi": 7, "stance": "MUSTER", "can_restore_move_via_default": True}]}}
        orders = [
            {"type": "move_army", "cqi": 7, "x": 10, "y": 10},
            {"type": "set_stance", "cqi": 7, "stance": "SET_CAMP"},
        ]
        out = plan_ahead.leave_muster_first(orders, briefing)
        self.assertEqual(out[0], {"type": "set_stance", "cqi": 7, "stance": "DEFAULT"})
        self.assertEqual(out[1]["type"], "move_army")

    def test_diff_view_empty_to_nonempty_list_emits_new_dict(self) -> None:
        before = {"our_faction": {"regions": []}}
        now = {"our_faction": {"regions": [{"key": "reg_a", "under_siege": True}]}}
        delta = plan_ahead.diff_view(before, now, plan_ahead.is_drift)
        self.assertIsInstance(delta["our_faction"]["regions"], dict)
        self.assertEqual(len(delta["our_faction"]["regions"]["new"]), 1)
        urgent = change_filter.urgent_changes(delta)
        self.assertIn("regions", urgent.get("our_faction", {}))
        self.assertEqual(urgent["our_faction"]["regions"]["new"][0]["key"], "reg_a")

    def test_urgent_changes_keeps_battered_own_army_without_card_loss(self) -> None:
        before = {"our_faction": {"armies": [{"cqi": 1, "men": 1000, "avg_strength_pct": 100.0, "units": [{"key": "u1", "count": 5}]}]}}
        now = {"our_faction": {"armies": [{"cqi": 1, "men": 400, "avg_strength_pct": 40.0, "units": [{"key": "u1", "count": 5}]}]}}
        delta = plan_ahead.diff_view(before, now, plan_ahead.is_drift)
        urgent = change_filter.urgent_changes(delta)
        self.assertIn("armies", urgent.get("our_faction", {}))

    def test_faction_allies_kept_in_army_changes(self) -> None:
        before = {"our_faction": {"armies": [], "regions": []}, "notable_factions": {"tactical": [{"key": "f_b", "rel": "neutral", "allies": []}]}}
        now = {"our_faction": {"armies": [], "regions": []}, "notable_factions": {"tactical": [{"key": "f_b", "rel": "neutral", "allies": ["f_big"]}]}}
        delta = plan_ahead.diff_view(before, now, plan_ahead.is_drift)
        filtered, _ = change_filter.army_changes(delta, before, now, {"orders": []})
        self.assertIn("notable_factions", filtered)


class FrontChecksFixTests(unittest.TestCase):
    def test_merged_tactical_patch_included_in_front_prompt(self) -> None:
        report = {
            "front": {"cqis": {1, 2}, "regions": set(), "factions": set()},
            "orders": [], "problems": [], "idle": [], "changes": {},
            "armies": [{"cqi": 1, "name": "Alpha"}, {"cqi": 2, "name": "Beta"}],
            "regions": [], "neighbours": [],
        }
        ascii_map = "TACTICAL PATCH (A=Alpha + B=Beta)\n....\n\nTACTICAL PATCH (C=Gamma)\nxxxx"
        prompt = front_checks.build_front_prompt(
            report, turn=5, faction={"key": "f_us", "name": "Us"}, intent={}, gold=1000, elsewhere=[], ascii_map=ascii_map,
        )
        self.assertIn("TACTICAL PATCH (A=Alpha + B=Beta)", prompt)
        self.assertNotIn("TACTICAL PATCH (C=Gamma)", prompt)

    def test_declare_war_assigned_to_targeting_front_and_join_answers_isolates_fronts(self) -> None:
        before = {
            "our_faction": {"armies": [{"cqi": 1, "name": "North", "x": 10, "y": 10}, {"cqi": 2, "name": "South", "x": 200, "y": 200}], "regions": []},
            "notable_factions": {"tactical": [{"key": "f_enemy", "rel": "neutral", "armies": [{"cqi": 99, "x": 20, "y": 10}]}]},
        }
        orders = [
            {"type": "declare_war", "target_faction_key": "f_enemy"},
            {"type": "attack_army", "cqi": 1, "target_cqi": 99},
        ]
        reports = front_checks.front_reports(
            before, before, orders=orders,
            problems=[{"order": orders[0], "reason": "already at war"}], holdings={},
        )
        north = next(r for r in reports if 1 in r["front"]["cqis"])
        south = next(r for r in reports if 2 in r["front"]["cqis"])
        self.assertIn(orders[0], north["orders"])
        self.assertNotIn(orders[0], south["orders"])
        self.assertIn("impossible_orders", north["reasons"])

        # Cross-front raise_army and cancel must be blocked
        front_a = {"front": {"cqis": {1}, "regions": {"reg_a"}, "factions": {"f_enemy"}}}
        front_b = {"front": {"cqis": {2}, "regions": {"reg_b"}, "factions": {"f_other"}}}
        joined = front_checks.join_answers(
            {},
            [
                (front_a, {"orders": [{"type": "raise_army", "region_key": "reg_b"}], "cancel": ["reg_b", "f_other", "2"]}),
                (front_b, {"orders": [{"type": "raise_army", "region_key": "reg_b"}], "cancel": ["reg_b"]}),
            ],
        )
        self.assertEqual(len(joined["orders"]), 1)
        self.assertEqual(joined["cancel"], ["reg_b"])

    def test_quiet_interior_city_loss_wakes_front(self) -> None:
        view = {"our_faction": {"armies": [{"cqi": 1, "name": "A", "x": 10, "y": 10}], "regions": []}, "notable_factions": {"tactical": []}}
        reports = front_checks.front_reports(view, view, orders=[], problems=[], holdings={"cities_lost": ["reg_quiet"]})
        self.assertEqual(len(reports), 1)
        self.assertIn("cities_lost", reports[0]["reasons"])


class RollingSessionAndPlannerFixTests(unittest.TestCase):
    def test_rolling_session_diffs_distant_factions_on_raw_briefing_list(self) -> None:
        raw_t1 = {
            "our_faction": {"key": "f_us", "regions": [], "armies": []},
            "notable_factions": [
                {"key": "f_near", "relation": "at_war", "at_war": True, "nearby_armies": [{"cqi": 5}]},
                {"key": "f_far", "relation": "neutral", "total_regions": 4},
            ],
            "ascii_map": "",
        }
        regs, distant, amap = rolling_session.capture_snapshot(raw_t1)
        self.assertEqual(len(distant or []), 1)
        state = rolling_session.RollingSessionState(
            session=object(), agent="claude", model="m", thinking="low", system_prompt="s",
            turn_num=1, prev_regions=regs, prev_distant=distant, prev_ascii_map=amap,
        )
        diffed = rolling_session.apply_rolling_diff(raw_t1, state)
        self.assertTrue(diffed.get("_distant_unchanged"))
        facts, _ = planner._prepare_briefing_for_prompt(diffed)
        self.assertTrue(facts["notable_factions"].get("distant_unchanged"))

    def test_planner_respects_runtime_compact_prompt_toggle(self) -> None:
        with mock.patch.object(config, "COMPACT_PROMPT_TEXT", False):
            sys_prompt = planner.build_turn_system_prompt("Be bold.")
        self.assertNotIn("Compact fields", sys_prompt)


class ExecutorAndMovementFixTests(unittest.TestCase):
    def test_enter_settlement_rejected_when_holder_departure_fails_validation(self) -> None:
        briefing = {
            "our_faction": {
                "key": "f_us", "treasury": 5000, "at_war_with": [],
                "regions": [{"key": "reg_a", "name": "CityA", "x": 10, "y": 10, "under_siege": False}],
                "armies": [
                    {"cqi": 1, "name": "Holder", "x": 10, "y": 10, "in_settlement": True, "region_key": "reg_a", "can_move": False, "stance": "MUSTER", "unit_count": 5},
                    {"cqi": 2, "name": "Visitor", "x": 12, "y": 10, "in_settlement": False, "can_move": True, "stance": "DEFAULT", "unit_count": 5},
                ],
            },
            "notable_factions": [],
        }
        orders = [
            {"type": "move_army", "cqi": 1, "x": 15, "y": 15},  # invalid: can_move=False / MUSTER
            {"type": "enter_settlement", "cqi": 2, "target_region_key": "reg_a"},
        ]
        valid, rejected = executor.validate_orders(orders, briefing)
        self.assertEqual(valid, [])
        self.assertEqual(len(rejected), 2)

    def test_recovery_order_does_not_retry_after_merged_into_city_army(self) -> None:
        order = {"type": "enter_settlement", "cqi": 2, "join_settlement": True, "target_region_key": "reg_a"}
        observed = {
            "status": "merged_into_city_army", "movement_left_pct": 50,
            "from_xy": [11, 10], "to_xy": [11, 10], "requested_xy": [10, 10], "dispatched_xy": [[10, 10]],
            "stance_after": "DEFAULT",
        }
        res = movement.recovery_order(order, {"cqi": 2}, observed, {"our_faction": {"key": "f_us"}}, None, avoid=set())
        self.assertIsNone(res)


class ClientsAndToolsFixTests(unittest.TestCase):
    def test_codex_session_closed_state(self) -> None:
        sess = codex_client.CodexSession()
        sess._use_app_server = False
        self.assertTrue(sess.is_alive)
        sess.close()
        self.assertFalse(sess.is_alive)
        with self.assertRaisesRegex(RuntimeError, "closed"):
            sess.ask("hello")

    def test_ollama_nested_background_calls_restores_flag(self) -> None:
        with ollama_client.background_calls():
            self.assertTrue(getattr(ollama_client._this_thread, "background", False))
            with ollama_client.background_calls():
                self.assertTrue(getattr(ollama_client._this_thread, "background", False))
            self.assertTrue(getattr(ollama_client._this_thread, "background", False))
        self.assertFalse(getattr(ollama_client._this_thread, "background", False))

    def test_memory_sync_clears_refused_entries_on_reload(self) -> None:
        memory = {"last_turn": 6, "_refused_entries": {"reg_a": [5]}, "_turn_checkpoints": {}}
        mem_mod.sync_memory_for_turn(memory, current_turn=4)
        self.assertNotIn("_refused_entries", memory)

    def test_run_live_test_accepts_tagged_ollama_ai(self) -> None:
        args = run_live_test.parse_args([
            "--world", "vanilla", "--fresh",
            "--factions", "att_fact_western_roman_empire",
            "--ai", "att_fact_western_roman_empire=ollama:qwen3.5:9b:none",
            "--plan-ahead", "early",
        ])
        plan = run_live_test.build_plan(args, save_dir=Path("."), game_root=Path("."))
        ai = plan.ai_by_faction.get("att_fact_western_roman_empire")
        self.assertIsNotNone(ai)
        self.assertEqual((ai.agent, ai.model, ai.thinking), ("ollama", "qwen3.5:9b", "none"))

    def test_read_compact_prompt_handles_extras_and_empty_levy(self) -> None:
        self.assertEqual(read_compact_prompt.unit_card("1:pikes@50%|tag=vet"), {"key": "pikes", "idx": 1, "pct": 50, "tag": "vet"})
        self.assertEqual(
            read_compact_prompt.recruit_option("spears:400g/1t|muster|tier=2"),
            {"unit_key": "spears", "cost": 400, "create_time": 1, "needs_muster": True, "tier": 2},
        )
        expanded = read_compact_prompt.expand_facts({"our_faction": {"regions": [], "armies": [], "levy_pool": {"u_levy": ""}}})
        self.assertEqual(expanded["our_faction"]["levy_pool"]["u_levy"], {"unit": "u_levy", "group": "u_levy"})

    def test_settle_early_check_keeps_duplicate_newly_impossible_order(self) -> None:
        rec = {"type": "recruit_unit", "cqi": 1, "unit_key": "spears"}
        checked = {
            "review": {"keep_draft": True, "orders": []},
            "impossible": [{"order": rec, "reason": "r1"}],
            "facts": {"our_faction": {"armies": [], "regions": []}, "notable_factions": {"tactical": []}},
            "briefing": {"our_faction": {"armies": [], "regions": []}},
            "note": "",
        }
        settled = {
            "army_plan": {"orders": []},
            "impossible": [{"order": rec, "reason": "r1"}, {"order": rec, "reason": "r2"}],
            "gold": 0,
        }
        late = run_turn.settle_early_check(checked, settled, checked["facts"], checked["briefing"])
        self.assertEqual(len(late["impossible"]), 1)
        self.assertEqual(late["impossible"][0]["reason"], "r2")


if __name__ == "__main__":
    unittest.main()
