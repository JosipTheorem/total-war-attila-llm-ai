"""Orders that ran out of movement are shown next turn; wrong movement readings; exact building prices."""
from __future__ import annotations

import unittest

from ai_agent.faction_ai import briefing as br
from ai_agent.faction_ai import executor as ex
from ai_agent.faction_ai import planner as pl
from ai_agent.faction_ai import unfinished_orders as uo
from ai_agent.faction_ai.unfinished_orders import show_unfinished_orders, unfinished_orders

ATTACK = {"type": "attack_army", "cqi": 28, "target_cqi": 199}
FACT = {"army_cqi": 28, "target_cqi": 199, "target": "Trulda", "battle_result": "unconfirmed", "turn": 6}
ARMY = {"cqi": 28, "x": 368, "y": 407}


class UnfinishedOrderTests(unittest.TestCase):
    def test_attack_cut_short_is_shown_until_replaced_or_fought(self) -> None:
        pending = unfinished_orders([ATTACK], [], [FACT], [ARMY], {}, 6)
        memory = {"_unfinished_orders": pending, "combat_history": [FACT]}
        brief = {"our_faction": {"key": "rohan", "armies": [dict(ARMY)]}}
        show_unfinished_orders(memory, brief)
        self.assertIn("attack on cqi199 Trulda (turn 6) continues", brief["our_faction"]["armies"][0]["unfinished_order"])
        self.assertIn("unless you order a move", pl.build_turn_prompt("p", {}, {"turn": 7, **brief}))

        for order in ({"type": "hold", "cqi": 28}, {"type": "move_army", "cqi": 28, "x": 1, "y": 1}):
            self.assertEqual(unfinished_orders([order], [], [], [ARMY], pending, 7), {})
        self.assertEqual(unfinished_orders([], [], [], [ARMY], pending, 7), pending)
        self.assertEqual(unfinished_orders([], [], [], [ARMY], pending, 8), {})

        memory["combat_history"] = [{**FACT, "battle_result": "defeat", "resolved_turn": 7}]
        brief = {"our_faction": {"armies": [dict(ARMY)]}}
        show_unfinished_orders(memory, brief)
        self.assertNotIn("unfinished_order", brief["our_faction"]["armies"][0])
        self.assertEqual(memory["_unfinished_orders"], {})

    def test_only_marches_cut_short_continue(self) -> None:
        order = {"type": "move_army", "cqi": 28, "x": 400, "y": 400}
        base = {"cqi": 28, "requested_xy": (400, 400), "dispatched_xy": [(400, 400)], "to_xy": (368, 407), "movement_left_pct": 0}
        for status, end, expected in (("moved", (368, 407), True), ("arrived", (400, 400), False), ("waypoint_reached", (400, 400), False)):
            got = unfinished_orders([order], [{**base, "status": status, "to_xy": end}], [], [ARMY], {}, 3)
            self.assertEqual(bool(got), expected, status)
        refused = {**base, "status": "blocked", "movement_left_pct": 80}
        self.assertEqual(unfinished_orders([order], [refused], [], [ARMY], {}, 3), {})


class HoldTests(unittest.TestCase):
    def test_hold_steps_aside_only_to_drop_an_unfinished_order(self) -> None:
        army = {**ARMY, "stance": "DEFAULT", "can_move": True}
        brief = {"our_faction": {"key": "rohan", "regions": [], "armies": [army]}}
        for note, expected in ((None, []), ("attack on cqi199", ["move_to"])):
            if note:
                army["unfinished_order"] = note
            valid, _ = ex.validate_orders([{"type": "hold", "cqi": 28}], brief)
            sent = [a for b in ex.build_state_writer_batches(valid, "rohan", mid_turn=True) for a in b["actions"]]
            self.assertEqual([a["type"] for a in sent if a["type"] == "move_to"], expected)


class RefusedEntryTests(unittest.TestCase):
    def test_a_refused_entry_is_shown_on_the_city_until_an_army_gets_in(self) -> None:
        def outcome(status: str, left: int) -> dict:
            return {"cqi": 1, "target_region_key": "mt", "status": status, "movement_left_pct": left}
        self.assertEqual(uo.refused_entries([outcome("settlement_not_entered", 0)], {}, 8), {})
        refused = uo.refused_entries([outcome("settlement_not_entered", 100)] * 2, {"old": [1]}, 21)
        self.assertEqual(refused, {"mt": [21]})
        brief = {"our_faction": {"regions": [{"key": "mt"}, {"key": "other"}], "armies": []}}
        uo.show_unfinished_orders({"_refused_entries": refused}, brief)
        self.assertIn("[21]", brief["our_faction"]["regions"][0]["entry_refused"])
        self.assertNotIn("entry_refused", brief["our_faction"]["regions"][1])
        self.assertEqual(uo.refused_entries([outcome("entered_settlement", 50)], refused, 22), {})


class GameReadingTests(unittest.TestCase):
    def test_zero_movement_is_wrong_only_when_garrisons_read_zero_too(self) -> None:
        def faction(garrison: int) -> dict:
            return {
                "characters": [{"cqi": 1, "movement_percent": 100}, {"cqi": 2, "movement_percent": garrison},
                               {"cqi": 3, "movement_percent": 100}],
                "forces": [{"general_cqi": 1}, {"general_cqi": 2, "is_garrison": True}, {"general_cqi": 3, "is_garrison": True}],
            }
        self.assertTrue(br._movement_reading_is_wrong(faction(100)))
        self.assertFalse(br._movement_reading_is_wrong(faction(0)))

    def test_build_options_show_the_price_the_game_charges(self) -> None:
        reg = {"key": "r", "slots": [{"type": "primary", "has_building": True, "building": {"key": "x_city_1", "chain": "c"}}]}
        _, options = br._build_region_slots_and_options(
            reg, treasury=3500, db_buildings={"x_city_1": {"level": 1}, "x_city_2": {"level": 2, "create_cost": 4500, "chain": "c"}},
            by_chain={}, faction_secondary_chains=[], non_secondary_chains=set(),
            buildable_by_slot={"r:0": ["x_city_2"]}, buildable_cost_by_slot={"r:0": {"x_city_2": 3375}},
        )
        self.assertEqual([o["cost"] for o in options], [3375])


if __name__ == "__main__":
    unittest.main()
