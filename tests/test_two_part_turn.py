"""Two-part turn: economy and diplomacy before the faction's turn, armies during it."""

import unittest

from ai_agent.faction_ai import planner
from ai_agent.faction_ai import two_part_turn as two
from ai_agent.faction_ai.run_turn import settle_economy_orders

BUILD = {"type": "construct_building", "region_key": "rome", "slot_index": 1, "building_key": "farm"}
FORT = {"type": "construct_building", "region_key": "rome", "slot_index": 2, "building_key": "fort"}
RECRUIT = {"type": "recruit_unit", "cqi": 1, "unit_key": "legion"}
PEACE = {"type": "offer_peace", "target_faction_key": "huns"}


def _briefing(treasury: int = 1000, **own) -> dict:
    return {
        "turn": 5, "season": 0,
        "our_faction": {
            "key": "wre", "treasury": treasury, "net_income": 100, "at_war_with": ["huns"], "trading_with": ["ere"],
            "regions": [{"key": "rome", "x": 1, "y": 1, "threatened": True, "sanitation": 3, "build_options": [
                {"slot_index": 1, "building_key": "farm", "cost": 500}, {"slot_index": 2, "building_key": "fort", "cost": 400},
            ]}],
            "armies": [{"cqi": 1, "x": 1, "y": 1, "can_move": True, "unit_count": 2, "units": [{"key": "legion", "count": 2}],
                        "recruit_options": [{"unit_key": "legion", "cost": 100}]}],
            **own,
        },
        "notable_factions": [{"key": "huns", "relation": "at_war"}],
    }


def _facts(briefing: dict, **more) -> two.TurnFacts:
    return two.TurnFacts(turn=5, briefing=briefing, memory={"current_goal": "Hold Rome"}, **more)


class PromptTests(unittest.TestCase):
    def test_rule_groups_still_match_the_planner_rules(self):
        lines = two._rule_lines()
        for start in two._SHARED_RULES + two._ECONOMY_RULES:
            self.assertEqual(sum(line.startswith(start) for line in lines), 1, start)
        economy = "\n".join(two._economy_rules())
        for army_word in ("declare_war", "break_treaty", "armies instead"):
            self.assertNotIn(army_word, economy)

    def test_each_part_shows_only_its_own_orders_and_facts(self):
        facts = _facts(_briefing(), ascii_map="MAP", rules=[planner._rebellion_rule_text(), planner._large_treasury_rule_text()])
        first = two.build_economy_prompt(facts, gold=750, gold_share=0.75)
        second = two.build_military_prompt(facts, gold=500, sent=[BUILD], skipped=[], part_one=facts)
        self.assertIn('"treasury":750', first)
        self.assertIn('"build_options"', first)
        for text in ("recruit_options", "attack_army", "MAP"):
            self.assertNotIn(text, first)
        self.assertIn('"treasury":500', second)
        self.assertIn('"season":0', second)
        for text in ("build_options", "sanitation", "trading_with", '"type":"propose_deal"', "YOUR MEMORY FROM"):
            self.assertNotIn(text, second)

    def test_a_new_session_gets_the_whole_memory(self):
        text = two.build_military_prompt(_facts(_briefing()), gold=1, sent=[], skipped=[], part_one=None)
        self.assertIn("Hold Rome", text)

    def test_only_letters_that_came_after_part_one_are_new(self):
        old, new = {"sender": "ere", "text": "Hello"}, {"sender": "ere", "text": "We march"}
        self.assertEqual(two.new_letters({"diplomatic_inbox": [old]}, {"diplomatic_court_chat": [old, new]}), [new])


class OrderTests(unittest.TestCase):
    def test_orders_stay_in_their_part(self):
        orders = [BUILD, RECRUIT, PEACE, "junk"]
        self.assertEqual(two.part_orders(orders, economy=True), [BUILD, PEACE])
        self.assertEqual(two.part_orders(orders, economy=False), [RECRUIT])

    def test_impossible_builds_are_skipped_and_unaffordable_ones_wait(self):
        gone = {**BUILD, "slot_index": 7, "building_key": "gone"}
        kept, waiting, skipped, gold = settle_economy_orders({"orders": [BUILD, FORT, gone]}, _briefing(), terrain_map=None)
        self.assertEqual((kept, waiting, [s["order"] for s in skipped], gold), ([BUILD], [FORT], [gone], 500))

    def test_nothing_waits_for_gold_while_the_faction_loses_money(self):
        _, waiting, skipped, _ = settle_economy_orders({"orders": [BUILD, FORT]}, _briefing(net_income=-5), terrain_map=None)
        self.assertEqual((waiting, len(skipped)), ([], 1))

    def test_joined_plan_pays_part_one_first_and_keeps_both_notes(self):
        plan = two.join_parts({"memory_update": {"diplomatic_note": "a"}}, [BUILD], {"orders": [RECRUIT, FORT], "memory_update": {"turn_note": "b"}})
        self.assertEqual(plan["orders"], [BUILD, RECRUIT])
        self.assertEqual(plan["memory_update"], {"diplomatic_note": "a", "turn_note": "b"})


if __name__ == "__main__":
    unittest.main()
