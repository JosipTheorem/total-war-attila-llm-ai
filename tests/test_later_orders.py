"""Orders that run after an army's move or attack, and the packet order that keeps marches whole."""

import unittest

from ai_agent.faction_ai import executor, run_turn


def _briefing() -> dict:
    army = {"x": 10, "y": 10, "can_move": True, "movement_remaining_pct": 100, "stance": "DEFAULT", "region_key": "r1",
            "unit_count": 5, "max_units": 20, "recruit_options": [{"unit_key": "u", "cost": 100}]}
    return {
        "our_faction": {"key": "me", "treasury": 1000, "armies": [{**army, "cqi": 1}, {**army, "cqi": 2, "x": 12}],
                        "regions": [{"key": "r1", "x": 50, "y": 50}], "at_war_with": ["e"]},
        "notable_factions": [{"key": "e", "relation": "at_war", "nearby_armies": [{"cqi": 9, "x": 14, "y": 10}]}],
    }


class LaterOrders(unittest.TestCase):
    def test_recruits_and_resting_stances_wait_for_the_move_or_attack(self):
        orders = [
            {"type": "recruit_unit", "cqi": 1, "unit_key": "u", "count": 3},
            {"type": "attack_army", "cqi": 1, "target_cqi": 9},
            {"type": "enter_settlement", "cqi": 2, "target_region_key": "r1"},
            {"type": "set_stance", "cqi": 2, "stance": "SET_CAMP"},
            {"type": "set_stance", "cqi": 2, "stance": "DEFAULT"},
            {"type": "recruit_unit", "cqi": 3, "unit_key": "u"},
        ]
        now, later = executor.split_later_orders(orders)
        self.assertEqual(later, [orders[0], orders[3]])
        self.assertEqual(now, [orders[1], orders[2], orders[4], orders[5]])
        self.assertEqual(executor.recruit_cost(later, _briefing()), 300)

    def test_marches_leave_before_any_attack(self):
        valid, rejected = executor.validate_orders(
            [{"type": "attack_army", "cqi": 1, "target_cqi": 9}, {"type": "move_army", "cqi": 2, "x": 20, "y": 20}], _briefing())
        self.assertEqual(rejected, [])
        packets = [[a["type"] for a in b["actions"]] for b in executor.build_state_writer_batches(valid, "me", mid_turn=True)]
        self.assertEqual(packets, [["move_to"], ["attack"]])

    def test_an_order_is_held_back_when_the_first_part_did_not_happen(self):
        reason = run_turn._hold_back_reason
        self.assertIn("retreated", reason(1, [{"army_cqi": 1, "battle_result": "target_retreated"}], []))
        self.assertIn("did not get there", reason(2, [], [{"cqi": 2, "status": "blocked"}]))
        self.assertIsNone(reason(1, [{"army_cqi": 1, "battle_result": "victory"}], [{"cqi": 2, "status": "blocked"}]))

    def test_no_new_call_only_after_a_clear_success_with_its_next_order_done(self):
        done = run_turn._attacks_finished
        win = [{"army_cqi": 1, "battle_result": "victory", "target_cqi": 9}]
        self.assertTrue(done({1}, win, {1}))
        self.assertFalse(done({1}, win, set()))
        self.assertFalse(done({1, 2}, win, {1, 2}))
        self.assertFalse(done({1}, [{"army_cqi": 1, "battle_result": "unconfirmed", "target_cqi": 9}], {1}))
        self.assertTrue(done({1}, [{"army_cqi": 1, "battle_result": "unconfirmed", "captured": True}], {1}))

    def test_follow_up_shows_recruits_that_are_already_queued(self):
        before = _briefing()
        after = _briefing()
        after["our_faction"]["armies"].append({**after["our_faction"]["armies"][0], "cqi": 5, "unit_count": 1})
        triggers, delta = run_turn._assess_step_and_build_delta(
            prev_briefing=before, next_briefing=after, step_valid=[], step_rejected=[{"order": {}, "reason": "bad"}], step_acks=[],
            step_imm=[], succeeded_builds=[], failed_builds=[], failed_repairs=[], deal_outcomes=[], retry_failed_builds=False,
            live_refreshed=True, recruits_queued={5: 3},
        )
        self.assertEqual(triggers, ["validation_rejected"])
        (army,) = delta["changed_armies"]
        self.assertEqual(army["recruits_queued"], 3)
        self.assertNotIn("recruit_options", army)

    def test_movement_restored_skips_armies_that_already_acted_in_same_step(self):
        before = _briefing()
        before["our_faction"]["armies"][0].update(stance="MUSTER", can_move=False, movement_remaining_pct=0)
        after = _briefing()
        after["our_faction"]["armies"][0].update(stance="DEFAULT", can_move=True, movement_remaining_pct=60, movement_estimated=True)
        # Same-step DEFAULT + enter_settlement should NOT trigger movement_restored.
        triggers, _ = run_turn._assess_step_and_build_delta(
            prev_briefing=before, next_briefing=after,
            step_valid=[
                {"type": "set_stance", "cqi": 1, "stance": "DEFAULT"},
                {"type": "enter_settlement", "cqi": 1, "target_region_key": "r1"},
            ],
            step_rejected=[], step_acks=[], step_imm=[],
            succeeded_builds=[], failed_builds=[], failed_repairs=[], deal_outcomes=[],
            retry_failed_builds=False, live_refreshed=True,
        )
        self.assertNotIn("movement_restored", triggers)
        # Standalone DEFAULT without a move/attack still triggers movement_restored.
        triggers2, _ = run_turn._assess_step_and_build_delta(
            prev_briefing=before, next_briefing=after,
            step_valid=[{"type": "set_stance", "cqi": 1, "stance": "DEFAULT"}],
            step_rejected=[], step_acks=[], step_imm=[],
            succeeded_builds=[], failed_builds=[], failed_repairs=[], deal_outcomes=[],
            retry_failed_builds=False, live_refreshed=True,
        )
        self.assertIn("movement_restored", triggers2)

    def test_new_visible_ignores_distant_regions_but_keeps_nearby_enemies(self):
        before = _briefing()
        after = _briefing()
        after["notable_factions"][0]["nearby_regions"] = [
            {"key": "far_city", "x": 200, "y": 200, "distance_to_us": 89.4},
        ]
        acks = [{"actions": [{"type": "move_to", "ok": True}]}]
        triggers, _ = run_turn._assess_step_and_build_delta(
            prev_briefing=before, next_briefing=after,
            step_valid=[], step_rejected=[], step_acks=acks, step_imm=[],
            succeeded_builds=[], failed_builds=[], failed_repairs=[], deal_outcomes=[],
            retry_failed_builds=False, live_refreshed=True,
        )
        self.assertNotIn("new_visible", triggers)
        after["notable_factions"][0]["nearby_regions"].append({"key": "near_city", "x": 30, "y": 10, "distance_to_us": 20.0})
        triggers2, delta2 = run_turn._assess_step_and_build_delta(
            prev_briefing=before, next_briefing=after,
            step_valid=[], step_rejected=[], step_acks=acks, step_imm=[],
            succeeded_builds=[], failed_builds=[], failed_repairs=[], deal_outcomes=[],
            retry_failed_builds=False, live_refreshed=True,
        )
        self.assertIn("new_visible", triggers2)
        self.assertEqual([r["key"] for r in delta2["new_visible"]["regions"]], ["near_city"])

    def test_zero_mp_default_rejection_does_not_wake_followup(self):
        before = _briefing()
        after = _briefing()
        after["our_faction"]["armies"][0].update(can_move=False, movement_remaining_pct=0)
        triggers, _ = run_turn._assess_step_and_build_delta(
            prev_briefing=before, next_briefing=after,
            step_valid=[],
            step_rejected=[
                {"order": {"type": "attack_army", "cqi": 1, "target_cqi": 9}, "reason": "army 1 cannot move (stance=DEFAULT, movement_remaining_pct=0)"},
                {"order": {"type": "set_stance", "cqi": 1, "stance": "SET_CAMP"}, "reason": "not sent: this army's move or attack was refused"},
            ],
            step_acks=[], step_imm=[],
            succeeded_builds=[], failed_builds=[], failed_repairs=[], deal_outcomes=[],
            retry_failed_builds=False, live_refreshed=True,
        )
        self.assertEqual(triggers, [])

    def test_front_followup_skips_quiet_holding_front_with_only_movement_left(self):
        from ai_agent.faction_ai import front_checks
        fronts = [
            {"cqis": {1}, "regions": {"r1"}, "places": [(10.0, 10.0)]},
            {"cqis": {2}, "regions": {"r2"}, "places": [(80.0, 80.0)]},
        ]
        delta = {
            "triggers": ["post_combat_or_siege"],
            "treasury": 1000,
            "committed_orders": [{"cqi": 1, "type": "attack_army"}],
            "changed_armies": [
                {"cqi": 1, "x": 10, "y": 10, "can_move": False},
                {"cqi": 2, "x": 80, "y": 80, "can_move": True, "in_settlement": True},
            ],
        }
        parts = front_checks.split_followup(delta, fronts)
        self.assertEqual([i for i, _ in parts], [0])
        # If army 2 moved part-way (movement_estimated=True), its front IS still asked.
        delta["changed_armies"][1]["movement_estimated"] = True
        parts2 = front_checks.split_followup(delta, fronts)
        self.assertEqual([i for i, _ in parts2], [0, 1])


if __name__ == "__main__":
    unittest.main()
