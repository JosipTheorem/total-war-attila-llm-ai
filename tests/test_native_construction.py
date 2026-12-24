"""Construction mode "native": Attila's own AI builds, the LLM plays everything else."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from ai_agent.faction_ai import briefing as br
from ai_agent.faction_ai import config, executor, imperial, planner, run_turn as rt, split_turn
from campaign_data.launcher import profiles
from test_faction_ai import _sample_state

CITY_ORDERS = [
    {"type": "construct_building", "region_key": "att_reg_eildon", "slot_index": 1,
     "building_key": "mk_bld_weskingdoms_industry_1"},
    {"type": "upgrade_building", "region_key": "att_reg_eildon", "slot_index": 0,
     "building_key": "mk_bld_weskingdoms_castle_2"},
    {"type": "repair_building", "region_key": "att_reg_eildon", "slot_index": 0},
    {"type": "dismantle_building", "region_key": "att_reg_eildon", "slot_index": 1},
]


def _briefing() -> dict:
    return br.build_briefing(_sample_state(), config.FACTION_KEY)


class BriefingTests(unittest.TestCase):
    def test_strips_construction_choices_but_keeps_slots_and_input(self) -> None:
        full = _briefing()
        full["our_faction"]["redevelop_for_military_hint"] = {"region_key": "att_reg_eildon", "slot_index": 1}
        full["our_faction"]["regions"][0]["repair_options"] = [{"slot_index": 0, "estimated_cost": 100}]
        full["our_faction"]["interior_summary"] = {
            "calm_interior_regions": 3, "detailed_regions_shown": 1,
            "native_ai_handles_routine_builds": True, "top_interior_upgrades": [{"region_key": "x"}],
        }
        before = deepcopy(full)
        view = br.hand_construction_to_native_ai(full)

        self.assertEqual(full, before)
        self.assertTrue(view["native_construction"])
        region = view["our_faction"]["regions"][0]
        self.assertNotIn("build_options", region)
        self.assertNotIn("repair_options", region)
        self.assertEqual(region["slots"], before["our_faction"]["regions"][0]["slots"])
        self.assertNotIn("redevelop_for_military_hint", view["our_faction"])
        self.assertEqual(view["our_faction"]["interior_summary"],
                         {"calm_interior_regions": 3, "detailed_regions_shown": 1})
        self.assertEqual(view["our_faction"]["armies"], before["our_faction"]["armies"])


class ValidatorTests(unittest.TestCase):
    def test_city_orders_refused_in_native_mode_other_orders_unchanged(self) -> None:
        full = _briefing()
        recruit = {"type": "move_army", "cqi": 38, "x": 139, "y": 612}
        llm_valid, _ = executor.validate_orders([CITY_ORDERS[0], recruit], full)
        self.assertEqual([o["type"] for o in llm_valid], ["construct_building", "move_army"])

        for kwargs, board in (({"native_construction": True}, full), ({}, br.hand_construction_to_native_ai(full))):
            valid, rejected = executor.validate_orders([*CITY_ORDERS, recruit], board, **kwargs)
            self.assertEqual([o["type"] for o in valid], ["move_army"])
            self.assertEqual(len(rejected), len(CITY_ORDERS))
            self.assertTrue(all(r["reason"] == executor.NATIVE_CONSTRUCTION_REJECT_REASON for r in rejected))

    def test_refused_city_order_alone_does_not_cost_a_followup_call(self) -> None:
        full = _briefing()
        _, rejected = executor.validate_orders(CITY_ORDERS[:1], full, native_construction=True)
        triggers, _delta = rt._assess_step_and_build_delta(
            prev_briefing=full, next_briefing=full, step_valid=[], step_rejected=rejected, step_acks=[],
            step_imm=[], succeeded_builds=[], failed_builds=[], failed_repairs=[], deal_outcomes=[],
            retry_failed_builds=False, live_refreshed=True,
        )
        self.assertNotIn("validation_rejected", triggers)


class PromptTests(unittest.TestCase):
    def test_default_system_prompt_is_unchanged_and_native_drops_city_orders(self) -> None:
        default = planner.build_turn_system_prompt("Persona")
        self.assertIn(planner.RESPONSE_FORMAT_INSTRUCTIONS, default)
        self.assertIn('"type":"construct_building"', default)
        native = planner.build_turn_system_prompt("Persona", native_construction=True)
        for order_type in ("construct_building", "repair_building", "dismantle_building"):
            self.assertNotIn(f'"type":"{order_type}"', native)
        self.assertIn(planner.NATIVE_CONSTRUCTION_RULE, native)
        self.assertNotIn("build_options", native)

    def test_turn_messages_follow_the_briefing_marker(self) -> None:
        full = _briefing()
        full["our_faction"]["treasury"] = 20000
        full["our_faction"]["regions"][0]["repair_options"] = [{"slot_index": 0, "estimated_cost": 100}]
        memory = {"locked_slots": {"att_reg_eildon:1": "x"}}
        system, user = planner.build_turn_messages("Persona", memory, br.hand_construction_to_native_ai(full))
        self.assertNotIn('"type":"construct_building"', system)
        self.assertNotIn("build_options", user)
        self.assertNotIn("repair_building", user)
        self.assertNotIn("locked_slots", user)
        self.assertIn("recruitment or armies", user)  # large-treasury rule without build_options
        one_shot = planner.build_turn_prompt("Persona", memory, br.hand_construction_to_native_ai(full))
        self.assertNotIn('"type":"construct_building"', one_shot)
        self.assertIn(planner.NATIVE_CONSTRUCTION_RULE, one_shot)

        _, user_llm = planner.build_turn_messages("Persona", memory, full)
        self.assertIn("build_options", user_llm)
        self.assertNotIn("locked_slots", user_llm)

    def test_split_preparation_skips_building_advice(self) -> None:
        full = _briefing()
        native = split_turn.build_preparation_prompt("Persona", {}, full, native_construction=True)
        self.assertNotIn("building_recommendations", native)
        self.assertNotIn("build_options", native)
        self.assertIn("building_recommendations", split_turn.build_preparation_prompt("Persona", {}, full))

    def test_council_governor_and_emperor_skip_construction(self) -> None:
        native = br.hand_construction_to_native_ai(_briefing())
        theater = imperial.cluster_empire_theaters(native, max_theaters=1)[0]
        gov = imperial.build_governor_briefing(native, theater)
        self.assertTrue(gov["native_construction"])
        prompt = imperial.build_governor_prompt("Persona", {}, gov)
        self.assertNotIn('"type":"construct_building"', prompt)
        self.assertIn("Attila's own AI builds and repairs here", prompt)
        emperor = imperial.build_emperor_prompt("Persona", {}, native, [], emperor_budget=100)
        self.assertNotIn('"type":"construct_building"', emperor)


class RunTurnTests(unittest.TestCase):
    def test_native_turn_hides_options_and_never_sends_city_orders(self) -> None:
        plan = {"thought_summary": "Build and march",
                "orders": [CITY_ORDERS[0], {"type": "move_army", "cqi": 38, "x": 139, "y": 612}]}
        prompts: list[str] = []

        def fake_plan(self, prompt, **kwargs):
            prompts.append(prompt)
            return {"plan": plan}

        with tempfile.TemporaryDirectory() as td:
            state_path = Path(td) / "state.json"
            state_path.write_text(json.dumps(_sample_state()), encoding="utf-8")
            preview = rt.run_faction_turn(state_file=state_path, memory_file=Path(td) / "m.json", no_ai=True,
                                          native_construction=True)
            self.assertNotIn("build_options", preview["prompt"])
            self.assertNotIn('"type":"construct_building"', preview["prompt"])
            with mock.patch.object(rt.TurnSession, "plan_prompt", fake_plan):
                out = rt.run_faction_turn(agent="codex", state_file=state_path, memory_file=Path(td) / "m.json",
                                          max_steps=1, strategic_review=False, native_construction=True)
        self.assertEqual(out["construction"], "native")
        self.assertEqual([o["type"] for o in out["valid_orders"]], ["move_army"])
        self.assertEqual(out["rejected_orders"][0]["reason"], executor.NATIVE_CONSTRUCTION_REJECT_REASON)
        sent = json.dumps(out["state_writer_batches"])
        self.assertNotIn("construct_building", sent)
        self.assertTrue(prompts and all("build_options" not in p for p in prompts))


class ProfileTests(unittest.TestCase):
    def test_default_old_profiles_and_validation(self) -> None:
        raw = profiles.builtin_profile("custom")
        self.assertEqual(profiles.resolve_profile(raw).construction, "llm")
        legacy = {k: v for k, v in raw.items() if k != "construction"}
        self.assertEqual(profiles.resolve_profile(legacy).construction, "llm")
        self.assertEqual(profiles.resolve_profile({**raw, "construction": "native"}).construction, "native")
        with self.assertRaisesRegex(ValueError, "Construction"):
            profiles.resolve_profile({**raw, "construction": "governors"})


if __name__ == "__main__":
    unittest.main()
