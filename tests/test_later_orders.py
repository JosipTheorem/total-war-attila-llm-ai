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


if __name__ == "__main__":
    unittest.main()
