"""Short prompt text (prompt_format.py): nothing gets lost, and `count` means the same as single orders."""

import copy
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "tests", ROOT / "campaign_data" / "live_test"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from ai_agent.faction_ai import briefing as br
from ai_agent.faction_ai import config, executor, front_checks, plan_ahead, planner, prompt_format
from ai_agent.faction_ai import two_part_turn as two
from read_compact_prompt import expand_facts
from test_faction_ai import _sample_state

PIKES = {"type": "recruit_unit", "cqi": 38, "unit_key": "pikes"}

# One record with every rare field; the values are made up.
FACTS = {
    "turn": 9,
    "our_faction": {
        "key": "scots", "treasury": 5000, "at_war_with": ["england"],
        "regions": [{
            "key": "reg_a", "name": "Edinburgh", "x": 1, "y": 2, "town_wealth_growth": 0, "siege_attrition_risk": True,
            "slots": ["0:primary:castle_1", "1:secondary:farm_1@55%", "2:secondary:empty"],
            "build_options": [
                {"kind": "upgrade", "slot_index": 0, "building_key": "castle_2", "cost": 2500, "create_time": 3, "upkeep_cost": 40, "from_building": "castle_1"},
                {"kind": "new_building", "slot_index": 2, "building_key": "port_1", "cost": 900, "create_time": 2, "note": "new field"},
            ],
            "repair_options": [{"slot_index": 1, "building_key": "farm_1", "health_pct": 55, "estimated_cost": 120}],
            "adjacent": [{"key": "reg_b", "name": "York", "owner": "england"}, {"key": "reg_c", "name": "Perth", "owner": "scots"}],
        }],
        "armies": [{
            "cqi": 38, "name": "Alexander", "region_key": "reg_a", "region_name": "Edinburgh", "max_units": 20, "avg_strength_pct": 87.5,
            "role_summary": {"cavalry": 1, "inf_melee": 3},
            "units": [{"idx": 0, "key": "king", "cmd": True}, {"key": "pikes", "count": 2, "indices": [1, 2]}, {"idx": 3, "key": "pikes", "pct": 12.5}],
            "recruit_options": [{"unit_key": "pikes", "cost": 400, "create_time": 1, "upkeep_cost": 90, "needs_muster": True},
                                {"unit_key": "bows", "cost": 300, "needs_muster": False, "instant": True}],
        }],
        "interior_summary": {
            "quiet_cities": [{"key": "reg_c", "name": "Perth", "x": 5, "y": 6}],
            "top_interior_upgrades": [{"region_key": "reg_c", "slot_index": 0, "building_key": "castle_2", "cost": 2500}],
        },
    },
    "notable_factions": {
        "distant": ["france|neutral|9r|d=80"],
        "tactical": [{
            "key": "england", "rel": "at_war", "reg": 3, "dist": 12.5, "rank": 4, "att": "-60(bitter_enemy)", "trade": True,
            "religion": "catholic", "treaties": ["trade_agreement"], "wars": ["france", "scots"], "allies": ["wales"], "vassals": ["ireland"], "overlord": ["rome"],
            "regs": [
                {"key": "reg_b", "name": "York", "x": 7, "y": 8, "dist": 6.5, "adj": True, "walled": True, "port": True, "besieged": True,
                 "siege": {"can_assault": True, "turns_left": 3}, "gar": "8u/600m",
                 "reinf": {"defending_armies": [{"cqi": 90, "unit_count": 12, "distance": 3.5, "faction": "wales"}],
                           "defending_garrisons": [{"avg_strength_pct": 61.0, "region_key": "reg_d", "distance": 4.0, "unit_count": 5}]},
                 "naval_odds": "cqi38:0.4x(RISKY)", "odds": "cqi38:1.8x(FAVORABLE)|1t_relief=12u@3.5t(hold=0.7x)"},
                {"key": "reg_e", "name": "Ruins", "x": 9, "y": 9, "is_ruin": True, "new_field": {"a": 1}},
            ],
            "armies": [{"cqi": 70, "name": "Henry (II)", "x": 3, "y": 4, "dist": 2.0, "reg": "reg_a", "u": 18, "men": 1500, "val": 4200, "hp": 73.2,
                        "stance": "MARCH", "role": "4cav/14inf", "home_raid": True, "at_sea": True, "odds": "cqi38:0.9x(EVEN)"}],
        }],
    },
}


def _drop_defaults(value):
    """What the legend says about unlisted fields: strength 100 %, town wealth growth 0, no upkeep."""
    if isinstance(value, list):
        return [_drop_defaults(v) for v in value]
    if not isinstance(value, dict):
        return value
    return {k: _drop_defaults(v) for k, v in value.items()
            if (k, v) not in (("pct", 100), ("pct", 100.0), ("town_wealth_growth", 0), ("upkeep_cost", 0), ("treasury", None)) and k != "force_cqi"}


class RoundTripTests(unittest.TestCase):
    def assertSameFacts(self, facts: dict) -> None:
        before = copy.deepcopy(facts)
        short = json.loads(json.dumps(prompt_format.compact_facts(facts)))
        self.assertEqual(facts, before)
        self.assertEqual(_drop_defaults(expand_facts(short)), _drop_defaults(facts))

    def test_every_field_can_be_read_back(self) -> None:
        self.assertSameFacts(FACTS)

    def test_briefing_from_a_game_state(self) -> None:
        facts, _ = planner._prepare_briefing_for_prompt(br.build_briefing(_sample_state(), config.FACTION_KEY))
        short = json.dumps(prompt_format.compact_facts(facts))
        for key in ("att_reg_eildon", "mk_bld_weskingdoms_castle_2", "att_reg_eboracum", "mk_fact_england"):
            self.assertIn(key, short)
        self.assertLess(len(short), len(json.dumps(facts)))

    def test_unknown_strength_is_not_full_strength(self) -> None:
        self.assertEqual(prompt_format.unit_card({"idx": 1, "key": "pikes", "pct": None}), "1:pikes@?%")
        self.assertEqual(prompt_format.unit_card({"idx": 1, "key": "pikes", "pct": 100}), "1:pikes")

    def test_records_of_an_unknown_shape_stay_as_they_are(self) -> None:
        for write in (prompt_format.build_option, prompt_format.repair_option, prompt_format.recruit_option,
                      prompt_format.unit_card, prompt_format.foreign_city, prompt_format.foreign_army):
            self.assertEqual(write({"odd": 1}), {"odd": 1})
            self.assertEqual(write("text"), "text")

    def test_an_upgrade_of_another_city_names_its_city(self) -> None:
        inner = prompt_format.compact_facts(FACTS)["our_faction"]["interior_summary"]
        self.assertEqual(inner["top_interior_upgrades"], FACTS["our_faction"]["interior_summary"]["top_interior_upgrades"])


class MemoryAndFollowupTests(unittest.TestCase):
    def test_own_name_leaves_only_the_war_lists_of_enemies(self) -> None:
        enemy = {"key": "england", "rel": "at_war", "reg": 1, "wars": ["scots", "france"]}
        self.assertEqual(prompt_format.foreign_faction(enemy, "scots"), {"f": "england|at_war|1r|war=france"})
        self.assertIn("war=scots,france", prompt_format.foreign_faction({**enemy, "rel": "neutral"}, "scots")["f"])

    def test_step_results_keep_outcome_place_and_reason(self) -> None:
        def row(kind, ok, message, slot=None):
            return {"type": kind, "ok": ok, "message": message, "slot_name": slot}
        recruit = "queued unit=pikes mode=settled_land item="
        rows = [
            row("recruit_unit", True, recruit + "0x41BA2BF0"), row("recruit_unit", True, recruit + "0x24CD6490"),
            row("move_to", True, "queued=false ret=nil"),
            row("force_character_force_into_stance", True, "stance=MILITARY_FORCE_ACTIVE_STANCE_TYPE_MUSTER"),
            row("construct_building", False, "engine rejected construction for farm_2 (check treasury)", "reg_a:1"),
            row("repair_building", False, "slot already has an active project (project=0x1B073B30)", "reg_a:2"),
            row("attack", True, "target=faction:england,character_cqi:353 queued=true ret=false"),
        ]
        before = copy.deepcopy(rows)
        self.assertEqual(prompt_format.compact_delta({"step_results": rows})["step_results"], [
            "2x ok recruit_unit: queued unit=pikes",
            "ok move_to",
            "ok force_character_force_into_stance: stance=MUSTER",
            "FAILED construct_building reg_a:1: engine rejected construction for farm_2 (check treasury)",
            "FAILED repair_building reg_a:2: slot already has an active project",
            "ok attack: target=faction:england,character_cqi:353 ret=false",
        ])
        self.assertEqual(rows, before)
        self.assertEqual(prompt_format.step_result({"odd": 1}), {"odd": 1})

    def test_memory_keeps_field_names_and_values(self) -> None:
        memory = {
            "combat_history": [{"turn": 9, "army": "Alexander", "captured": False, "distance_to_target_before_after": [9.8, 0.0], "stalled_attempts": 2}],
            "declined_deals": {"england:peace": {"last_turn": 8, "max_gold": 0, "fails": 2}, "odd": {"note": "a|b"}},
            "last_order_results": [{"order_counts": {"move_army": 2}, "dispatched": ["move_to: dispatched"] * 2, "failures": [{"reason": "x"}]}],
            "recent_history": ["Turn 8: Unverified planner note — T8: marched"],
        }
        before = copy.deepcopy(memory)
        self.assertEqual(prompt_format.compact_memory(memory), {
            "combat_history": ["turn=9|army=Alexander|captured=false|distance_to_target_before_after=[9.8,0.0]|stalled_attempts=2"],
            "declined_deals": {"england:peace": "last_turn=8|max_gold=0|fails=2", "odd": {"note": "a|b"}},
            "last_order_results": [{"order_counts": {"move_army": 2}, "dispatched": ["2x move_to: dispatched"], "failures": [{"reason": "x"}]}],
            "recent_history": ["Turn 8: Unverified: T8: marched"],
        })
        self.assertEqual(memory, before)


class CountTests(unittest.TestCase):
    def _briefing(self, treasury: int = 99999, unit_count: int = 5) -> dict:
        brief = br.build_briefing(_sample_state(), config.FACTION_KEY)
        brief["our_faction"]["treasury"] = treasury
        army = next(a for a in brief["our_faction"]["armies"] if a["cqi"] == 38)
        army.update(unit_count=unit_count, max_units=20, region_key="att_reg_eildon",
                    recruit_options=[{"unit_key": "pikes", "cost": 400, "create_time": 1, "needs_muster": True}])
        return brief

    @staticmethod
    def _sent(valid: list) -> list:
        """What goes to the game, without the random command ids."""
        return [{k: v for k, v in batch.items() if k != "command_id"} for batch in executor.build_state_writer_batches(valid, config.FACTION_KEY)]

    def test_count_is_the_same_as_single_orders(self) -> None:
        for treasury, unit_count, accepted in ((99999, 5, 3), (900, 5, 2), (100, 5, 0), (99999, 19, 1), (99999, 20, 0)):
            with self.subTest(treasury=treasury, unit_count=unit_count):
                brief = self._briefing(treasury, unit_count)
                valid, rejected = executor.validate_orders([{**PIKES, "count": 3}], brief)
                self.assertEqual((valid, rejected), executor.validate_orders([PIKES] * 3, brief))
                self.assertEqual((len(valid), len(rejected)), (accepted, 3 - accepted))
                self.assertEqual(self._sent(valid), self._sent(executor.validate_orders([PIKES] * 3, brief)[0]))

    def test_limit_per_turn_counts_every_unit(self) -> None:
        limit = config.MAX_RECRUITS_PER_ARMY_PER_TURN
        valid, rejected = executor.validate_orders([{**PIKES, "count": limit + 2}], self._briefing())
        self.assertEqual((len(valid), len(rejected)), (limit, 2))

    def test_unusable_count_is_refused_with_a_reason(self) -> None:
        for count in (0, -1, 21, "3", 2.0, True, None):
            with self.subTest(count=count):
                valid, rejected = executor.validate_orders([{**PIKES, "count": count}], self._briefing())
                self.assertEqual(valid, [])
                self.assertIn("count must be a whole number", rejected[0]["reason"])

    def test_answer_is_expanded_when_it_is_read(self) -> None:
        move = {"type": "move_army", "cqi": 1, "x": 1, "y": 2, "count": 2}
        plan = planner.extract_json_object(json.dumps({"orders": [{**PIKES, "count": 2}, move]}))
        self.assertEqual(plan["orders"], [PIKES, PIKES, move])


class PromptTests(unittest.TestCase):
    def test_switch_off_brings_the_long_text_back(self) -> None:
        brief = br.build_briefing(_sample_state(), config.FACTION_KEY)
        short = planner.build_turn_prompt("Persona", {}, brief)
        with mock.patch.object(config, "COMPACT_PROMPT_TEXT", False):
            long = planner.build_turn_prompt("Persona", {}, brief)
        self.assertIn("- Compact fields", short)
        self.assertIn('"kind":"upgrade"', long)
        for text in ("- Compact fields", '"count":2'):
            self.assertNotIn(text, long)

    def test_every_mode_explains_the_short_fields_once(self) -> None:
        brief = br.build_briefing(_sample_state(), config.FACTION_KEY)
        system, user = planner.build_turn_messages("Persona", {}, brief)
        split, split_user = planner.build_turn_messages("Persona", {}, {**brief, "split_tactical_mode": True})
        for text in (planner.build_turn_prompt("Persona", {}, brief), system + user, split + split_user):
            self.assertEqual(text.count("- Compact fields"), 1)
        native_system, native_user = planner.build_turn_messages("Persona", {}, br.hand_construction_to_native_ai(brief))
        self.assertEqual((native_system + native_user).count("- Compact fields"), 1)
        for name in ("build_options", "repair_options", "top_interior_upgrades"):
            self.assertNotIn(name, native_system + native_user)
        self.assertIn('`slots` "slot_index', native_system + native_user)

    def test_changes_come_with_the_names_they_have_in_the_briefing(self) -> None:
        changes = {"notable_factions": {"changed": [{"key": "england", "rel": "at_war"}]}}
        late = two.build_late_changes_prompt(changes, invalid=[], gold=1, letters=[])
        self.assertIn(prompt_format.CHANGES_NOTE, late)
        self.assertIn(prompt_format.CHANGES_NOTE, plan_ahead.build_review_prompt(changes, []))
        self.assertNotIn(prompt_format.CHANGES_NOTE, two.build_late_changes_prompt({}, invalid=[], gold=1, letters=[]))
        with mock.patch.object(config, "COMPACT_PROMPT_TEXT", False):
            self.assertNotIn(prompt_format.CHANGES_NOTE, two.build_late_changes_prompt(changes, invalid=[], gold=1, letters=[]))

    def test_two_part_turn_and_front_agents_get_the_legend(self) -> None:
        self.assertIn("- Compact fields", two._SHARED_RULES)
        self.assertTrue(prompt_format.LEGEND.startswith("- Compact fields"))
        self.assertNotIn("\n", prompt_format.LEGEND)
        self.assertIn("- Compact fields", front_checks.build_front_system_prompt())


if __name__ == "__main__":
    unittest.main()
