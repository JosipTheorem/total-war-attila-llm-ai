"""Drafting a turn early and reviewing it (ai_agent/faction_ai/plan_ahead.py)."""

import unittest

from ai_agent.faction_ai import plan_ahead as pa


class DiffTests(unittest.TestCase):
    def test_records_are_matched_by_id(self):
        old = {"armies": [{"cqi": 1, "x": 5}, {"cqi": 2, "x": 7}]}
        new = {"armies": [{"cqi": 2, "x": 8}, {"cqi": 3, "x": 1}]}
        self.assertEqual(pa.diff_view(old, new), {"armies": {
            "new": [{"cqi": 3, "x": 1}], "gone": [1], "changed": [{"cqi": 2, "x": 8}]}})

    def test_repeated_strings_are_not_lost(self):
        self.assertEqual(pa.diff_view({"built": ["tower"]}, {"built": ["tower", "tower"]}), {"built": ["tower", "tower"]})

    def test_drift_is_ignored_but_real_changes_are_not(self):
        old = {"att": "-131(bitter_enemy)", "gar": "7u/440m", "odds": "cqi1:1.50x(FAVORABLE)", "rank": 3}
        same = {"att": "-140(bitter_enemy)", "gar": "7u/443m@92.3%", "odds": "cqi1:1.55x(FAVORABLE)", "rank": 9}
        self.assertEqual(pa.diff_view(old, same, pa.is_drift), {})
        worse = {"att": "-20(unfriendly)", "gar": "12u/900m", "odds": "cqi1:0.60x(OUTNUMBERED)", "rank": 3}
        self.assertEqual(set(pa.diff_view(old, worse, pa.is_drift)), {"att", "gar", "odds"})


class ProjectionTests(unittest.TestCase):
    def test_turn_start_refills_movement_and_ends_muster(self):
        briefing = {"our_faction": {"treasury": 1000, "armies": [
            {"cqi": 1, "stance": "MUSTER", "can_move": False, "movement_remaining_pct": 0},
            {"cqi": 2, "stance": "SET_CAMP", "can_move": False, "movement_remaining_pct": 0},
        ]}}
        pa.project_turn_start(briefing, native_spend_share=0.25)
        own = briefing["our_faction"]
        self.assertEqual((own["treasury"], own["armies"][0]["stance"], own["armies"][0]["can_move"]), (750, "DEFAULT", True))
        self.assertFalse(own["armies"][1]["can_move"])


class ReviewTests(unittest.TestCase):
    def test_idle_armies_skips_ordered_supporting_and_stuck_ones(self):
        briefing = {"our_faction": {"armies": [{"cqi": c, "name": "n", "can_move": c != 4} for c in (1, 2, 3, 4)]}}
        orders = [{"type": "attack_army", "cqi": 1, "target_cqi": 9, "support_cqis": [2]}]
        self.assertEqual(pa.idle_armies(orders, briefing), [{"cqi": 3, "name": "n"}])

    draft = {"orders": [
        {"type": "set_stance", "cqi": 1, "stance": "DEFAULT"}, {"type": "move_army", "cqi": 1, "x": 1, "y": 1},
        {"type": "attack_army", "cqi": 2, "target_cqi": 9},
        {"type": "construct_building", "region_key": "r", "slot_index": 0, "building_key": "b"},
        {"type": "declare_war", "target_faction_key": "f"},
    ], "memory_update": {"current_goal": "a", "turn_note": "b"}}

    def test_keep_draft_sends_every_drafted_order(self):
        self.assertEqual(pa.apply_review(self.draft, {"keep_draft": True, "orders": []})["orders"], self.draft["orders"])

    def test_new_order_replaces_all_orders_of_that_army_only(self):
        hold = {"type": "hold", "cqi": 1}
        out = pa.apply_review(self.draft, {"orders": [hold], "memory_update": {"turn_note": "c"}})
        self.assertEqual(out["orders"], [*self.draft["orders"][2:], hold])
        self.assertEqual(out["memory_update"], {"current_goal": "a", "turn_note": "c"})

    def test_drafted_recruits_survive_a_new_attack_but_not_new_recruits_or_a_cancel(self):
        move = {"type": "move_army", "cqi": 1, "x": 1, "y": 1}
        recruit, other = ({"type": "recruit_unit", "cqi": 1, "unit_key": k} for k in ("a", "b"))
        attack = {"type": "attack_army", "cqi": 1, "target_cqi": 9}
        draft = {"orders": [move, recruit]}
        self.assertEqual(pa.apply_review(draft, {"orders": [attack]})["orders"], [attack, recruit])
        self.assertEqual(pa.apply_review(draft, {"orders": [attack, other]})["orders"], [attack, other])
        self.assertEqual(pa.apply_review(draft, {"orders": [attack], "cancel": [1]})["orders"], [attack])

    def test_cancel_by_army_region_and_faction(self):
        out = pa.apply_review(self.draft, {"orders": [], "cancel": [2, "r", "f"]})
        self.assertEqual(out["orders"], self.draft["orders"][:2])

    def test_new_plan_drops_the_draft(self):
        hold = {"type": "hold", "cqi": 2}
        self.assertEqual(pa.apply_review(self.draft, {"orders": [hold], "new_plan": True})["orders"], [hold])


class LeaveMusterTests(unittest.TestCase):
    """Live (MK 1212, Nicaea turn 3): the attack on a weak city was dropped because the army was in MUSTER again."""

    attack = {"type": "attack_settlement", "cqi": 274, "target_region_key": "r"}
    recruit = {"type": "recruit_unit", "cqi": 5, "unit_key": "u"}

    def _briefing(self, stance):
        flag = {"can_restore_move_via_default": True} if stance == "MUSTER" else {}
        return {"our_faction": {"armies": [{"cqi": c, "stance": stance, **flag} for c in (274, 5)]}}

    def test_a_drafted_march_gets_the_stance_order_it_needs(self):
        out = pa.leave_muster_first([self.recruit, self.attack], self._briefing("MUSTER"))
        self.assertEqual(out, [self.recruit, {"type": "set_stance", "cqi": 274, "stance": "DEFAULT"}, self.attack])

    def test_nothing_is_added_when_it_is_not_needed(self):
        own = [{"type": "set_stance", "cqi": 274, "stance": "MARCH"}, self.attack]
        self.assertEqual(pa.leave_muster_first(own, self._briefing("MUSTER")), own)
        self.assertEqual(pa.leave_muster_first([self.attack], self._briefing("DEFAULT")), [self.attack])


class DraftTradeTests(unittest.TestCase):
    def test_a_draft_keeps_the_last_trade_partners_after_a_deal_or_war(self) -> None:
        from ai_agent.faction_ai import run_turn
        probe = {"turn": 3, "status": "checked", "partners": ["a", "b", "c"], "inputs": {}}
        own = {"trading_with": ["a"], "at_war_with": ["b"]}
        self.assertEqual(run_turn._last_trade_probe({"_trade_probe": probe}, own), (["c"], "checked"))
        self.assertIsNone(run_turn._last_trade_probe({}, own))


class BusySlotTests(unittest.TestCase):
    """Live: Attila began a repair after the draft was written, and the drafted repair was refused."""

    def test_a_drafted_repair_is_dropped_once_attila_works_on_the_slot(self) -> None:
        from ai_agent.faction_ai import run_turn
        slots = [{"slot_index": i, "has_building": True, "health_pct": 50, "building_key": "b"} for i in (1, 2)]
        briefing = {"our_faction": {"treasury": 1000, "regions": [{"key": "r", "slots": slots}]}}
        orders = [{"type": "repair_building", "region_key": "r", "slot_index": i} for i in (1, 2)]
        draft = {"plan": {"orders": orders}, "briefing": briefing, "prompt_facts": briefing}
        def kept(busy):
            return run_turn.settle_early_draft(draft, briefing, briefing, terrain_map=None, movement_goals=None,
                                               busy_slots=busy)["economy"]
        self.assertEqual(kept(None), orders)
        self.assertEqual(kept({"r:1"}), orders[1:])


if __name__ == "__main__":
    unittest.main()
