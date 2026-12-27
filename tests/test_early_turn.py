"""An early drafted turn: which orders are sent as drafted and which are checked again."""

import unittest

from ai_agent.faction_ai import early_turn as two

BUILD = {"type": "construct_building", "region_key": "rome", "slot_index": 1, "building_key": "farm"}
FORT = {"type": "construct_building", "region_key": "rome", "slot_index": 2, "building_key": "fort"}
RECRUIT = {"type": "recruit_unit", "cqi": 1, "unit_key": "legion"}
PEACE = {"type": "offer_peace", "target_faction_key": "huns"}


class PromptTests(unittest.TestCase):
    def test_only_letters_that_came_after_the_draft_are_new(self):
        old, new = {"sender": "ere", "text": "Hello"}, {"sender": "ere", "text": "We march"}
        self.assertEqual(two.new_letters({"diplomatic_inbox": [old]}, {"diplomatic_court_chat": [old, new]}), [new])


class OrderTests(unittest.TestCase):
    def test_orders_stay_in_their_part(self):
        orders = [BUILD, RECRUIT, PEACE, "junk"]
        self.assertEqual(two.part_orders(orders, economy=True), [BUILD, PEACE])
        self.assertEqual(two.part_orders(orders, economy=False), [RECRUIT])

    def test_joined_plan_pays_part_one_first_and_keeps_both_notes(self):
        plan = two.join_parts({"memory_update": {"diplomatic_note": "a"}}, [BUILD], {"orders": [RECRUIT, FORT], "memory_update": {"turn_note": "b"}})
        self.assertEqual(plan["orders"], [BUILD, RECRUIT])
        self.assertEqual(plan["memory_update"], {"diplomatic_note": "a", "turn_note": "b"})


if __name__ == "__main__":
    unittest.main()
