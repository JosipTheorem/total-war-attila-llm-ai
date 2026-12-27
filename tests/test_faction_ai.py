"""Offline unit tests for ai_agent/faction_ai."""

from __future__ import annotations

import array
import copy
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ai_agent.faction_ai import briefing as br  # noqa: E402
from ai_agent.faction_ai import combat  # noqa: E402
from ai_agent.faction_ai import config as cfg  # noqa: E402
from ai_agent.faction_ai import executor as ex  # noqa: E402
from ai_agent.faction_ai import memory as mem  # noqa: E402
from ai_agent.faction_ai import planner as pl  # noqa: E402
from ai_agent.faction_ai import run_turn as rt  # noqa: E402
from ai_agent.faction_ai import terrain_map as tm  # noqa: E402
from ai_agent.faction_ai import watch_turns as wt  # noqa: E402


def _sample_state() -> dict:
    return {
        "turn": 4,
        "season": 3,
        "campaign_name": "main_attila",
        "player_faction": "mk_fact_england",
        "db_buildings": {
            "mk_bld_weskingdoms_castle_1": {"chain": "mk_bch_weskingdoms_castle", "level": 0, "create_cost": 1500, "create_time": 2, "upkeep_cost": 0},
            "mk_bld_weskingdoms_castle_2": {"chain": "mk_bch_weskingdoms_castle", "level": 1, "create_cost": 2500, "create_time": 3, "upkeep_cost": 0},
            "mk_bld_weskingdoms_industry_1": {"chain": "mk_bch_weskingdoms_industry", "level": 0, "create_cost": 1200, "create_time": 2, "upkeep_cost": 0},
        },
        "db_units": {
            "mk_sco_t1_pikemen": {"recruitment_cost": 500, "upkeep_cost": 150, "create_time": 2, "num_men": 160},
        },
        "recent_events": [
            {"event": "PanelOpenedCampaign", "turn": 4},
            {"event": "FactionLeaderSignsPeaceTreaty", "turn": 4},
        ],
        "regions": [
            {
                "key": "att_reg_eildon",
                "name": "Edinburgh",
                "owner": "mk_fact_scotland",
                "x": 118,
                "y": 632,
                "public_order": 20,
                "sanitation": 5,
                "squalor": 2,
                "under_siege": False,
                "garrison_unit_count": 6,
                "adjacent": ["att_reg_eboracum"],
                "slots": [
                    {
                        "name": "att_reg_eildon:0",
                        "type": "primary",
                        "has_building": True,
                        "building": {"key": "mk_bld_weskingdoms_castle_1", "chain": "mk_bch_weskingdoms_castle", "health_pct": 100},
                    },
                    {
                        "name": "att_reg_eildon:1",
                        "type": "secondary",
                        "has_building": False,
                    },
                ],
            },
            {
                "key": "att_reg_eboracum",
                "name": "York",
                "owner": "mk_fact_england",
                "x": 140,
                "y": 607,
                "public_order": -18,
                "under_siege": False,
                "garrison_unit_count": 8,
                "adjacent": ["att_reg_eildon"],
            },
            {
                "key": "att_reg_baghdad",
                "name": "Baghdad",
                "owner": "mk_fact_abbasids",
                "x": 700,
                "y": 200,
                "public_order": 50,
                "under_siege": False,
                "garrison_unit_count": 10,
                "adjacent": [],
            },
        ],
        "factions": [
            {
                "key": "mk_fact_scotland",
                "name": "Kingdom of Scotland",
                "treasury": 3500,
                "losing_money": False,
                "has_food_shortage": False,
                "at_war_with": ["mk_fact_england"],
                "allied_with": [],
                "trading_with": [],
                "attitudes": {"mk_fact_england": -80, "mk_fact_abbasids": 0},
                "regions": ["att_reg_eildon"],
                "characters": [
                    {
                        "cqi": 38,
                        "forename": "William",
                        "surname": "",
                        "x": 142,
                        "y": 617,
                        "region": "att_reg_eboracum",
                        "in_settlement": False,
                        "movement_percent": 0,
                        "force_cqi": 10,
                    },
                    {
                        "cqi": 39,
                        "forename": "Margaret",
                        "surname": "",
                        "x": 118,
                        "y": 632,
                        "region": "att_reg_eildon",
                        "in_settlement": False,
                        "movement_percent": 0,
                        "force_cqi": None,
                    },
                    {
                        "cqi": 41,
                        "forename": "Donald",
                        "surname": "",
                        "x": 140,
                        "y": 618,
                        "region": "att_reg_eboracum",
                        "in_settlement": False,
                        "movement_percent": 100,
                        "force_cqi": 11,
                    },
                ],
                "forces": [
                    {
                        "force_cqi": 10,
                        "general_cqi": 38,
                        "is_army": True,
                        "is_garrison": False,
                        "is_navy": False,
                        "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT",
                        "units": [{"key": "mk_sco_t1_pikemen", "strength_pct": 95.0}],
                    },
                    {
                        "force_cqi": 11,
                        "general_cqi": 41,
                        "is_army": True,
                        "is_garrison": False,
                        "is_navy": False,
                        "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_SET_CAMP",
                        "units": [{"key": "mk_sco_t1_pikemen", "strength_pct": 80.0}],
                    },
                    {
                        "force_cqi": 99,
                        "general_cqi": 469,
                        "is_army": False,
                        "is_garrison": True,
                        "is_navy": False,
                        "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT",
                        "units": [],
                    },
                ],
            },
            {
                "key": "mk_fact_england",
                "name": "Kingdom of England",
                "regions": ["att_reg_eboracum"],
                "characters": [
                    {
                        "cqi": 46,
                        "forename": "John",
                        "surname": "",
                        "x": 148,
                        "y": 588,
                        "region": "att_reg_eboracum",
                        "in_settlement": False,
                        "movement_percent": 0,
                        "force_cqi": 20,
                    }
                ],
                "forces": [
                    {
                        "force_cqi": 20,
                        "general_cqi": 46,
                        "is_army": True,
                        "is_garrison": False,
                        "is_navy": False,
                        "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT",
                        "units": [{"key": "mk_eng_knights", "strength_pct": 100.0}],
                    }
                ],
            },
            {
                "key": "mk_fact_abbasids",
                "name": "Abbasid Caliphate",
                "regions": ["att_reg_baghdad"],
                "characters": [],
                "forces": [],
            },
        ],
    }


class TestBriefing(unittest.TestCase):
    def test_sally_odds_use_visible_field_forces_and_conditional_static_garrison(self) -> None:
        state = _sample_state()
        scotland, england, _ = state["factions"]
        york = state["regions"][1]
        york.update(
            under_siege=True,
            garrison_army_cqi=21,
            slots=[{"building": {"key": "mk_bld_weskingdoms_castle_2"}}],
        )
        scotland["characters"][0].update(x=141, y=607, is_besieging=True)
        scotland["characters"][2].update(x=144, y=607)
        england["at_war_with"] = [scotland["key"]]
        england["characters"][0].update(x=140, y=607, in_settlement=True, is_general=True)
        england["forces"][0]["units"] = [
            {"key": "mk_sco_t1_pikemen", "strength_pct": 80.0} for _ in range(2)
        ]
        england["forces"].append({
            "force_cqi": 21,
            "is_garrison": True,
            "units": [{"key": "mk_sco_t1_pikemen", "strength_pct": 50.0} for _ in range(2)],
        })
        siege = {
            "has_siege": True,
            "can_assault": False,
            "turns_until_attrition": 0,
            "turns_until_surrender": 4,
        }
        expected = {
            "besieger_cqi": 38,
            "besieger_support_candidates": [41],
            "city_army_cqis": [46],
            "city_vs_besieger": 0.91,
            "city_vs_besieger_if_garrison_joins": 1.49,
        }

        attack = br.build_briefing(state, scotland["key"], siege_by_region={york["key"]: siege})
        defense = br.build_briefing(state, england["key"], siege_by_region={york["key"]: siege})
        self.assertEqual(attack["our_faction"]["armies"][0]["sally_odds"], expected)
        self.assertEqual(defense["our_faction"]["regions"][0]["sally_odds"], expected)
        prompt_data = json.loads(pl.build_turn_prompt("", {}, attack).split("=== TURN 4 BRIEFING ===\n")[1])
        self.assertEqual(prompt_data["our_faction"]["armies"][0]["sally_odds"], expected)
        compact = pl._compact_notable_factions_for_prompt(attack["notable_factions"])
        england_compact = next(f for f in compact["tactical"] if f["key"] == england["key"])
        self.assertEqual(england_compact["regs"][0]["siege"], {
            "can_assault": False,
            "turns_until_attrition": 0,
            "turns_until_surrender": 4,
        })

        england["forces"].pop()
        without_roster = br.build_briefing(state, scotland["key"])
        odds = without_roster["our_faction"]["armies"][0]["sally_odds"]
        self.assertEqual(odds["city_vs_besieger"], 0.91)
        self.assertNotIn("city_vs_besieger_if_garrison_joins", odds)

    def test_build_briefing_filters_armies_flips_mp_and_excludes_far_factions(self) -> None:
        brief = br.build_briefing(_sample_state(), "mk_fact_scotland")
        armies = {a["cqi"]: a for a in brief["our_faction"]["armies"]}
        self.assertEqual(set(armies.keys()), {38, 41})
        self.assertEqual(armies[38]["movement_remaining_pct"], 100)
        self.assertTrue(armies[38]["can_move"])
        self.assertEqual(armies[41]["movement_remaining_pct"], 0)
        self.assertFalse(armies[41]["can_move"])

        notable_keys = [f["key"] for f in brief["notable_factions"]]
        self.assertIn("mk_fact_england", notable_keys)
        self.assertNotIn("mk_fact_abbasids", notable_keys)

    def test_real_state_json_briefing_is_compact_if_present(self) -> None:
        real_state_path = REPO_ROOT / "state_reader" / "state.json"
        if not real_state_path.is_file():
            self.skipTest("state_reader/state.json not present")
        state = json.loads(real_state_path.read_text(encoding="utf-8"))
        fact_keys = {f.get("key") for f in state.get("factions") or [] if not f.get("is_dead")}
        if "mk_fact_scotland" in fact_keys:
            brief = br.build_briefing(state, "mk_fact_scotland")
            serialized = json.dumps(brief)
            self.assertLess(len(serialized), 35000)
            cqis = {a["cqi"] for a in brief["our_faction"]["armies"]}
            self.assertTrue(cqis.isdisjoint({468, 469}))
            if state.get("turn") == 1:
                self.assertEqual(cqis, {38, 41})
        else:
            target = state.get("player_faction")
            if target not in fact_keys:
                target = next((f.get("key") for f in state.get("factions") or [] if not f.get("is_dead")), None)
            self.assertTrue(target)
            brief = br.build_briefing(state, str(target))
            self.assertEqual(brief["our_faction"]["key"], target)
            strat_summary = pl.build_strategic_summary(mem.default_memory(str(target)), brief)
            self.assertNotIn('"slots"', json.dumps(strat_summary))


    def test_land_battle_candidates_include_free_garrison_and_exclude_hidden_armies(self) -> None:
        state = _sample_state()
        scotland, england = state["factions"][:2]
        york = state["regions"][1]
        england["characters"][0].update(x=142, y=612)
        state["db_units"]["garrison"] = {"recruitment_cost": 0, "num_men": 100}
        york.update(garrison_unit_count=1, garrison_army_cqi=21, garrison_navy_cqi=22)
        england["forces"].extend([
            {"force_cqi": 21, "units": [{"key": "garrison", "strength_pct": 75}]},
            {"force_cqi": 22, "is_garrison": True, "garrison_region": york["key"],
             "units": [{"key": "garrison", "strength_pct": 100}]},
            {**england["forces"][0], "force_cqi": 23, "general_cqi": 47},
        ])
        england["characters"].append({**england["characters"][0], "cqi": 47, "is_hidden": True, "x": 134, "y": 611})
        brief = br.build_briefing(state, scotland["key"])
        opponent = next(f for f in brief["notable_factions"] if f["key"] == england["key"])
        self.assertEqual([a["cqi"] for a in opponent["nearby_armies"]], [46])
        john = opponent["nearby_armies"][0]
        support = john["potential_reinforcements"]
        self.assertEqual(john["defender_units_if_candidates_join"], 2)
        self.assertEqual(support["defending_garrisons"][0], {
            "region_key": york["key"], "unit_count": 1, "avg_strength_pct": 75,
            "estimated_known_men": 75, "distance": 5.4,
        })
        self.assertNotIn("defending_garrisons", opponent["nearby_regions"][0].get("potential_reinforcements", {}))


class TestMemory(unittest.TestCase):
    def test_memory_load_update_cap_and_save(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "scot.json"
            m = mem.load_memory(path, "mk_fact_scotland")
            for turn in range(1, 10):
                m = mem.apply_memory_update(
                    m,
                    {"current_goal": "Take York", "turn_note": f"Turn {turn}: note {turn}"},
                    turn=turn,
                    max_history=4,
                )
            mem.save_memory(path, m)
            reloaded = mem.load_memory(path, "mk_fact_scotland")
            self.assertEqual(reloaded["last_turn"], 9)
            self.assertEqual(len(reloaded["recent_history"]), 4)
            self.assertEqual(reloaded["recent_history"][0], "Turn 6: note 6")


class TestPlannerAndExecutor(unittest.TestCase):
    def test_extract_json_object_strips_fences(self) -> None:
        raw = '```json\n{"thought_summary": "Attack", "orders": [], "memory_update": {}}\n```'
        parsed = pl.extract_json_object(raw)
        self.assertEqual(parsed["thought_summary"], "Attack")
        self.assertEqual(parsed["orders"], [])

    def test_validate_orders_and_build_batches(self) -> None:
        brief = br.build_briefing(_sample_state(), "mk_fact_scotland")
        orders = [
            {"type": "move_army", "cqi": 38, "x": 139, "y": 612, "reason": "advance"},
            {"type": "move_army", "cqi": 41, "x": 140, "y": 612, "reason": "cant move while camped"},
            {"type": "set_stance", "cqi": 41, "stance": "DEFAULT", "reason": "uncamp"},
            {"type": "move_army", "cqi": True, "x": 1, "y": 1},
            {"type": "attack_settlement", "cqi": 38, "target_region_key": "att_reg_eboracum"},
        ]
        valid, rejected = ex.validate_orders(orders, brief)
        # set_stance DEFAULT is processed first, so the camped army 41 can now move in the same step.
        self.assertEqual([o["type"] for o in valid], ["set_stance", "move_army", "move_army"])
        self.assertEqual(len(rejected), 2)

        batches = ex.build_state_writer_batches(valid, "mk_fact_scotland")
        phases = [b["turn_phase"] for b in batches]
        self.assertEqual(
            phases,
            ["immediate", "FactionTurnStart", "FactionBeginTurnPhaseNormal", "FactionTurnEnd"],
        )
        self.assertEqual(batches[0]["actions"][0]["stance_key"], "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT")
        self.assertEqual(batches[1]["actions"][0]["type"], "move_to")
        self.assertFalse(batches[1]["actions"][0]["queued"])
        self.assertEqual(
            sorted(a["character_cqi"] for a in batches[2]["actions"]),
            [38, 41],
        )

    def test_building_and_diplomacy_orders(self) -> None:
        state = _sample_state()
        state["regions"].append(
            {
                "key": "att_reg_segontium",
                "name": "Caernarfon",
                "owner": "mk_fact_wales",
                "x": 102,
                "y": 590,
                "public_order": 10,
                "under_siege": False,
                "garrison_unit_count": 5,
                "adjacent": [],
                "slots": [],
            }
        )
        state["factions"].append(
            {
                "key": "mk_fact_wales",
                "name": "Wales",
                "regions": ["att_reg_segontium"],
                "characters": [],
                "forces": [],
            }
        )
        brief = br.build_briefing(state, "mk_fact_scotland")
        orders = [
            {"type": "construct_building", "region_key": "att_reg_eildon", "slot_index": 0, "building_key": "mk_bld_weskingdoms_castle_2"},
            {"type": "construct_building", "region_key": "att_reg_eildon", "slot_index": 1, "building_key": "mk_bld_weskingdoms_industry_1"},
            {"type": "offer_peace", "target_faction_key": "mk_fact_england"},
            {"type": "declare_war", "target_faction_key": "mk_fact_wales"},
        ]
        valid, rejected = ex.validate_orders(orders, brief)
        # Treasury is 3500: castle_2 (2500) leaves 1000, so industry_1 (1200) is rejected.
        self.assertEqual(len(rejected), 1)
        self.assertEqual([o["type"] for o in valid], ["offer_peace", "declare_war", "construct_building"])
        batches = ex.build_state_writer_batches(valid, "mk_fact_scotland")
        imm_types = [a["type"] for a in batches[0]["actions"]]
        self.assertIn("faction_offers_peace_to_other_faction", imm_types)
        self.assertIn("force_declare_war", imm_types)
        self.assertIn("construct_building", imm_types)

    def test_attack_settlement_validation_and_batch(self) -> None:
        brief = br.build_briefing(_sample_state(), "mk_fact_scotland")
        valid, rejected = ex.validate_orders(
            [{"type": "attack_settlement", "cqi": 38, "target_region_key": "att_reg_eboracum"}],
            brief,
        )
        self.assertEqual(rejected, [])
        batches = ex.build_state_writer_batches(valid, "mk_fact_scotland")
        self.assertEqual(len(batches), 1)
        self.assertEqual(batches[0]["turn_phase"], "FactionBeginTurnPhaseNormal")
        self.assertTrue(batches[0]["actions"][0]["queued"])
        self.assertEqual(batches[0]["actions"][0]["target_region_key"], "att_reg_eboracum")

    def test_locked_slots_and_in_settlement_stance(self) -> None:
        state = _sample_state()
        brief = br.build_briefing(state, "mk_fact_scotland")
        # Test locked_slots hides failed empty slot until primary building upgrades
        brief_locked = br.build_briefing(
            state,
            "mk_fact_scotland",
            locked_slots={"att_reg_eildon:1": "mk_bld_weskingdoms_castle_1"},
        )
        eildon_opts = [
            o for o in brief_locked["our_faction"]["regions"][0]["build_options"] if o["kind"] == "new_building"
        ]
        self.assertEqual(eildon_opts, [])

        # Once primary building upgrades to castle_2, slot 1 is offered again
        state["regions"][0]["slots"][0]["building"]["key"] = "mk_bld_weskingdoms_castle_2"
        brief_upgraded = br.build_briefing(
            state,
            "mk_fact_scotland",
            locked_slots={"att_reg_eildon:1": "mk_bld_weskingdoms_castle_1"},
        )
        eildon_opts2 = [
            o for o in brief_upgraded["our_faction"]["regions"][0]["build_options"] if o["kind"] == "new_building"
        ]
        self.assertGreater(len(eildon_opts2), 0)

        # Test in_settlement blocks SET_CAMP, but allows MUSTER (settled province recruitment)
        brief["our_faction"]["armies"][0]["in_settlement"] = True
        v_camp, r_camp = ex.validate_orders([{"type": "set_stance", "cqi": 38, "stance": "SET_CAMP"}], brief)
        self.assertEqual(v_camp, [])
        self.assertEqual(len(r_camp), 1)
        v_muster, r_muster = ex.validate_orders([{"type": "set_stance", "cqi": 38, "stance": "MUSTER"}], brief)
        self.assertEqual(len(v_muster), 1)
        self.assertEqual(r_muster, [])

    def test_settled_recruit_unit_briefing_validation_and_batches(self) -> None:
        state = _sample_state()
        state["factions"][0]["characters"][0]["region"] = "att_reg_eildon"
        brief = br.build_briefing(
            state,
            "mk_fact_scotland",
            recruit_pools_by_cqi={
                38: [
                    {"key": "mk_sco_t1_highlanders", "cost": 490, "flags": 0},
                    {"key": "mk_sco_t1_pikemen", "cost": 500, "flags": 16384},
                    {"key": "mk_sco_t1_blocked_cap", "cost": 300, "flags": 16388},
                    {"key": "mk_sco_t3_expensive", "cost": 99999, "flags": 0},
                ]
            },
        )
        army38 = next(a for a in brief["our_faction"]["armies"] if a["cqi"] == 38)
        keys = [o["unit_key"] for o in army38["recruit_options"]]
        self.assertEqual(keys, ["mk_sco_t1_highlanders", "mk_sco_t1_pikemen"])
        self.assertFalse(army38["recruit_options"][0]["needs_muster"])
        self.assertTrue(army38["recruit_options"][1]["needs_muster"])

        # Three legal recruits fit in the batch. A fourth and a redundant hold do not.
        v_rec, r_rec = ex.validate_orders(
            [
                {"type": "recruit_unit", "cqi": 38, "unit_key": "mk_sco_t1_highlanders"},
                {"type": "recruit_unit", "cqi": 38, "unit_key": "mk_sco_t1_pikemen"},
                {"type": "recruit_unit", "cqi": 38, "unit_key": "mk_sco_t1_pikemen"},
                {"type": "recruit_unit", "cqi": 38, "unit_key": "mk_sco_t1_pikemen"},
                {"type": "hold", "cqi": 38},
                {"type": "recruit_unit", "cqi": 38, "unit_key": "not_in_pool"},
            ],
            brief,
        )
        self.assertEqual(
            [o["unit_key"] for o in v_rec],
            ["mk_sco_t1_highlanders", "mk_sco_t1_pikemen", "mk_sco_t1_pikemen"],
        )
        self.assertEqual(len(r_rec), 2)
        self.assertTrue(all("max 3 recruit orders" in r["reason"] for r in r_rec))
        self.assertTrue(all(o["needs_muster"] for o in v_rec))
        followup_orders = [{"type": "recruit_unit", "cqi": 38, "unit_key": "mk_sco_t1_pikemen"}] * 2
        followup_valid, followup_rejected = ex.validate_orders(followup_orders, brief, recruits_already_queued={38: 2})
        self.assertEqual(len(followup_valid), 1)
        self.assertEqual(len(followup_rejected), 1)

        # mid_turn=True emits Batch 1 with single MUSTER flip and Batch 2 with recruit_unit (force_muster_stance=False)
        batches = ex.build_state_writer_batches(v_rec, "mk_fact_scotland", mid_turn=True)
        self.assertEqual(len(batches), 2)
        self.assertEqual([a["type"] for a in batches[0]["actions"]], ["force_character_force_into_stance"])
        self.assertEqual(batches[0]["actions"][0]["stance_key"], "MILITARY_FORCE_ACTIVE_STANCE_TYPE_MUSTER")
        self.assertEqual([a["type"] for a in batches[1]["actions"]], ["recruit_unit"] * 3)
        self.assertFalse(batches[1]["actions"][0]["force_muster_stance"])

        # submit_batches sleeps stance_wait_s between Batch 1 and Batch 2
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            cmd_path = td_path / "command.json"
            res_path = td_path / "result.json"
            res_dir = td_path / "results"
            res_dir.mkdir()
            sleeps: list[float] = []

            def fake_write(cmd, _p):
                confirmations = [
                    {
                        "type": action["type"], "ok": True,
                        "after": {"character": {"cqi": action["character_cqi"], "stance": ex.STANCE_MAP["MUSTER"]}},
                    }
                    for action in cmd["actions"]
                ]
                res_dir.joinpath(f"{cmd['command_id']}.json").write_text(
                    json.dumps({"command_id": cmd["command_id"], "status": "executed", "actions": confirmations}),
                    encoding="utf-8",
                )

            with mock.patch.object(ex.sw_write, "write_command", side_effect=fake_write):
                acks = ex.submit_batches(
                    batches,
                    command_path=cmd_path,
                    result_path=res_path,
                    stance_wait_s=1.5,
                    sleep_fn=sleeps.append,
                )
            self.assertEqual(len(acks), 2)
            self.assertEqual(sleeps, [1.5])

    def test_recruitment_waits_for_confirmed_muster_and_preserves_mixed_batch_results(self) -> None:
        faction = "mk_fact_venice"
        orders = [
            {"type": "recruit_unit", "cqi": 687, "unit_key": "mk_ven_t1_spearmen", "needs_muster": True},
            {"type": "recruit_unit", "cqi": 118, "unit_key": "mk_ven_t1_crossbowmen", "needs_muster": True},
            {"type": "set_stance", "cqi": 687, "stance": "MUSTER", "stance_key": ex.STANCE_MAP["MUSTER"]},
        ]
        batches = ex.build_state_writer_batches(orders, faction, mid_turn=True)
        self.assertEqual([a["character_cqi"] for a in batches[0]["actions"]], [118, 687])
        writes = []

        def confirm(command_id, _path, **_kwargs):
            written = writes[-1]
            self.assertEqual(command_id, written["command_id"])
            confirmations = []
            for index, action in enumerate(written["actions"], 1):
                cqi, kind = action["character_cqi"], action["type"]
                # The stance command itself reports success before it has changed either army.
                stance = "MUSTER" if kind == "inspect" and cqi == 118 else "DEFAULT"
                confirmations.append({"index": index, "type": kind, "ok": True, "after": {
                    "character": {"cqi": cqi, "stance": ex.STANCE_MAP[stance]},
                }})
            return {"command_id": command_id, "status": "executed", "actions": confirmations}

        with (
            mock.patch.object(ex.sw_write, "write_command", side_effect=lambda cmd, _path: writes.append(cmd)),
            mock.patch.object(ex.sw_write, "wait_for_result", side_effect=confirm),
        ):
            _, recruitment = ex.submit_batches(batches, sleep_fn=lambda _seconds: None)

        self.assertEqual(writes[1]["actions"][0]["type"], "inspect")
        self.assertEqual([a["character_cqi"] for a in writes[-1]["actions"]], [118])
        self.assertEqual(recruitment["status"], "partial_error")
        self.assertEqual([(a["index"], a["ok"]) for a in recruitment["actions"]], [(1, False), (2, True)])
        self.assertIn("Muster stance unconfirmed", recruitment["actions"][0]["message"])
        self.assertIn("1 queued, 1 skipped, 0 rejected", rt._order_receipt_summary(
            rt._extract_immediate_results([recruitment]),
        ))

    def _submit_attack_after_stance_reset(self, stances: list[str]) -> tuple[list[dict[str, Any]], list[float], list[dict[str, Any]]]:
        """Submit reset + attack for army 20 and an unrelated attack; `stances` is what each inspect reads."""
        orders = [
            {"type": "set_stance", "cqi": 20, "stance": "DEFAULT", "stance_key": ex.STANCE_MAP["DEFAULT"]},
            {"type": "attack_army", "cqi": 20, "target_cqi": 398, "target_owner": "rom_fact_mordor"},
            {"type": "attack_army", "cqi": 412, "target_cqi": 9, "target_owner": "rom_fact_mordor"},
        ]
        batches = ex.build_state_writer_batches(orders, "rom_fact_gondor", mid_turn=True)
        writes: list[dict[str, Any]] = []
        sleeps: list[float] = []
        reads = iter(stances)

        def answer(command_id, _path, **_kwargs):
            stance = next(reads) if writes[-1]["actions"][0]["type"] == "inspect" else "MUSTER"
            return {"command_id": command_id, "status": "executed", "actions": [
                {"index": i, "type": a["type"], "ok": True,
                 "after": {"character": {"cqi": a["character_cqi"], "stance": ex.STANCE_MAP[stance]}}}
                for i, a in enumerate(writes[-1]["actions"], 1)
            ]}

        with (
            mock.patch.object(ex.sw_write, "write_command", side_effect=lambda cmd, _path: writes.append(cmd)),
            mock.patch.object(ex.sw_write, "wait_for_result", side_effect=answer),
        ):
            acks = ex.submit_batches(batches, sleep_fn=sleeps.append)
        self.assertEqual(combat.acknowledged_characters(batches, acks, "attack"), {20, 412})
        return writes, sleeps, batches

    def test_attack_waits_for_the_stance_reset_to_take_effect(self) -> None:
        writes, sleeps, _ = self._submit_attack_after_stance_reset(["MUSTER", "DEFAULT"])
        self.assertEqual(
            [[(a["type"], a["character_cqi"]) for a in w["actions"]] for w in writes],
            [[("force_character_force_into_stance", 20), ("attack", 412)], [("inspect", 20)], [("inspect", 20)], [("attack", 20)]],
        )
        self.assertEqual(sleeps, [ex.STANCE_RESET_POLL_S] * 2)

        # MUSTER can stay visible although the army is free: attack anyway after a short, bounded pause.
        writes, sleeps, _ = self._submit_attack_after_stance_reset(["MUSTER"] * 10)
        self.assertEqual(writes[-1]["actions"][0]["type"], "attack")
        self.assertLessEqual(sum(sleeps), 0.6)

    def test_attacks_without_a_stance_reset_are_not_delayed(self) -> None:
        orders = [{"type": "attack_army", "cqi": 412, "target_cqi": 9, "target_owner": "rom_fact_mordor"}]
        batch, = ex.build_state_writer_batches(orders, "rom_fact_gondor", mid_turn=True)
        self.assertNotIn("after_stance_reset", batch["actions"][0])

    def test_raise_army_recruit_units_waits_for_muster_before_recruiting(self) -> None:
        orders = [{
            "type": "raise_army", "region_key": "att_reg_thracia_constantinopolis",
            "candidate_cqi": 50, "recruit_units": ["att_rom_cohors", "att_rom_cohors"],
        }]
        batches = ex.build_state_writer_batches(orders, "att_fact_eastern_roman_empire", mid_turn=True)
        writes: list[dict[str, Any]] = []
        sleeps: list[float] = []

        def answer(command_id, _path, **_kwargs):
            acts = writes[-1]["actions"]
            if acts[0]["type"] == "raise_army":
                self.assertNotIn("recruit_units", acts[0])
                return {"command_id": command_id, "status": "executed", "actions": [
                    {"index": 1, "type": "raise_army", "ok": True, "return_value": {"force_cqi": 352, "character_cqi": 589}}
                ]}
            if acts[0]["type"] == "inspect":
                return {"command_id": command_id, "status": "executed", "actions": [
                    {"index": 1, "type": "inspect", "ok": True,
                     "after": {"character": {"cqi": 589, "stance": ex.STANCE_MAP["MUSTER"]}}}
                ]}
            return {"command_id": command_id, "status": "executed", "actions": [
                {"index": i, "type": a["type"], "ok": True, "message": "queued"}
                for i, a in enumerate(acts, 1)
            ]}

        with (
            mock.patch.object(ex.sw_write, "write_command", side_effect=lambda cmd, _path: writes.append(cmd)),
            mock.patch.object(ex.sw_write, "wait_for_result", side_effect=answer),
        ):
            acks = ex.submit_batches(batches, sleep_fn=sleeps.append)

        self.assertEqual(
            [[a["type"] for a in w["actions"]] for w in writes],
            [["raise_army"], ["force_character_force_into_stance"], ["inspect"], ["recruit_unit", "recruit_unit"]],
        )
        self.assertEqual(len(acks), 2)
        recruited = acks[0]["actions"][0]["return_value"]["recruited"]
        self.assertEqual(len(recruited), 2)
        self.assertTrue(all(r["ok"] for r in recruited))
        self.assertFalse(rt._raise_army_needs_followup(acks, orders))

    def test_multiple_attacks_are_split_into_separate_immediate_batches(self) -> None:
        orders = [
            {"type": "attack_army", "cqi": 879, "target_cqi": 961, "target_owner": "att_fact_antes"},
            {"type": "attack_settlement", "cqi": 1613, "target_region_key": "att_reg_tarraconensis_pompaelo", "target_owner": "att_fact_burgundii"},
            {"type": "attack_army", "cqi": 1593, "target_cqi": 1990, "target_owner": "att_fact_ebdani"},
        ]
        batches = ex.build_state_writer_batches(orders, "att_fact_western_roman_empire", mid_turn=True)
        self.assertEqual([[a["character_cqi"] for a in b["actions"]] for b in batches], [[879], [1613], [1593]])
        writes: list[dict[str, Any]] = []
        sleeps: list[float] = []

        def answer(command_id, _path, **_kwargs):
            return {"command_id": command_id, "status": "executed", "actions": [
                {"index": i, "type": a["type"], "ok": True} for i, a in enumerate(writes[-1]["actions"], 1)
            ]}

        with (
            mock.patch.object(ex.sw_write, "write_command", side_effect=lambda cmd, _path: writes.append(cmd)),
            mock.patch.object(ex.sw_write, "wait_for_result", side_effect=answer),
        ):
            acks = ex.submit_batches(batches, sleep_fn=sleeps.append)
        self.assertEqual(len(writes), 3)
        self.assertEqual(len(acks), 3)
        self.assertEqual(sleeps, [ex.ATTACK_BATCH_GAP_S, ex.ATTACK_BATCH_GAP_S])

    def test_court_followup_omits_draft_in_session_and_supports_keep_draft(self) -> None:
        draft = {
            "thought_summary": "Hold the line.",
            "orders": [{"type": "construct_building", "region_key": "att_reg_eildon", "slot_index": 0, "building_key": "b1"}],
            "memory_update": {"current_goal": "Fortify."},
        }
        exchanges = [{"court": "mk_fact_wales", "outgoing": ["Trade?"], "reply": "Agreed."}]
        with_draft = pl.build_court_followup_prompt(exchanges, draft, include_draft=True)
        without_draft = pl.build_court_followup_prompt(exchanges, draft, include_draft=False)
        self.assertIn("draft_orders", with_draft)
        self.assertNotIn("draft_orders", without_draft)
        self.assertIn("keep_draft", without_draft)
        parsed = pl.extract_json_object('{"keep_draft": true}')
        self.assertEqual(parsed, {"keep_draft": True, "orders": []})

    def test_memory_for_prompt_trims_routine_succeeded_order_echo_and_hex_pointers(self) -> None:
        raw_mem = {
            "last_order_results": [{
                "order_counts": {"recruit_unit": 3, "construct_building": 1, "propose_deal": 1},
                "succeeded": [
                    "construct_building: started building=att_bld_market_2 project=0x3FB37F48",
                    "recruit_unit: queued unit=att_rom_cohors mode=settled_land item=0x2E1D1E30",
                    "propose_deal: ai_evaluated outcome=1 accepted=true actions=peace",
                ],
                "failures": [{"type": "propose_deal", "message": "declined"}],
            }]
        }
        clean = mem.memory_for_prompt(raw_mem)
        res = clean["last_order_results"][0]
        self.assertEqual(res["order_counts"], raw_mem["last_order_results"][0]["order_counts"])
        self.assertEqual(res["failures"], [{"type": "propose_deal", "message": "declined"}])
        self.assertEqual(res["succeeded"], ["propose_deal: ai_evaluated outcome=1 accepted=true actions=peace"])
        # Original memory on disk is untouched
        self.assertEqual(len(raw_mem["last_order_results"][0]["succeeded"]), 3)

    def test_memory_for_prompt_hides_locked_slots_and_trims_older_history_boilerplate(self) -> None:
        raw_mem = {
            "locked_slots": {"att_reg_eildon:1": "mk_bld_bad"},
            "recent_history": [
                "Turn 1: Recruitment results — 5 queued. Construction results — 1 started. Dispatch acknowledgments for move_to. Check game state for outcomes. Model plan — Hold the Balkans.",
                "Turn 2: Recruitment results — 3 queued. Model plan — Reinforce Trimontium.",
            ],
        }
        clean = mem.memory_for_prompt(raw_mem)
        self.assertNotIn("locked_slots", clean)
        self.assertEqual(clean["recent_history"][0], "Turn 1: Model plan — Hold the Balkans.")
        self.assertEqual(clean["recent_history"][1], raw_mem["recent_history"][1])
        # Original memory on disk is untouched
        self.assertIn("att_reg_eildon:1", raw_mem["locked_slots"])

    def test_unlisted_rebel_ruins_and_cities_are_targetable_without_war_declaration(self) -> None:
        state = _sample_state()
        eildon = next(r for r in state["regions"] if r["key"] == "att_reg_eildon")
        ex_x, ex_y = int(eildon["x"]), int(eildon["y"])
        state["regions"].append({
            "key": "att_reg_ruin_test", "name": "Hadrumentum", "owner": "rebels",
            "x": ex_x + 5, "y": ex_y, "garrison_unit_count": 0, "slots": [], "adjacent": ["att_reg_eildon"],
        })
        state["regions"].append({
            "key": "att_reg_rebel_city", "name": "Lugdunum", "owner": "rebels",
            "x": ex_x + 8, "y": ex_y, "garrison_unit_count": 12, "slots": [], "adjacent": ["att_reg_eildon"],
        })
        brief = br.build_briefing(state, "mk_fact_scotland")
        rebels = next((f for f in brief["notable_factions"] if f["key"] == "rebels"), None)
        self.assertIsNotNone(rebels)
        by_key = {r["key"]: r for r in rebels["nearby_regions"]}
        self.assertTrue(by_key["att_reg_ruin_test"].get("is_ruin"))
        self.assertFalse(by_key["att_reg_rebel_city"].get("is_ruin"))
        self.assertTrue(pl.has_nearby_ruins(brief))
        cqi = brief["our_faction"]["armies"][0]["cqi"]
        valid, rejected = ex.validate_orders(
            [{"type": "attack_settlement", "cqi": cqi, "target_region_key": "att_reg_ruin_test"}],
            brief,
        )
        self.assertEqual((len(valid), rejected), (1, []))
        self.assertEqual(valid[0]["target_owner"], "rebels")

    def test_exported_rebels_faction_flags_rebel_army_present_and_marks_ruins(self) -> None:
        state = _sample_state()
        eildon = next(r for r in state["regions"] if r["key"] == "att_reg_eildon")
        ex_x, ex_y = int(eildon["x"]), int(eildon["y"])
        state["regions"].append({
            "key": "att_reg_ruin_exported", "name": "Hadrumentum", "owner": "rebels",
            "x": ex_x + 5, "y": ex_y, "garrison_unit_count": 0, "slots": [], "adjacent": ["att_reg_eildon"],
        })
        state["regions"].append({
            "key": "att_reg_rebel_city_exported", "name": "Lugdunum", "owner": "rebels",
            "x": ex_x + 8, "y": ex_y, "garrison_unit_count": 12, "slots": [], "adjacent": ["att_reg_eildon"],
        })
        state["factions"].append({
            "key": "rebels", "name": "Rebels", "is_human": False, "treasury": 0,
            "at_war": True, "at_war_with": [], "allied_with": [],
            "regions": ["att_reg_ruin_exported", "att_reg_rebel_city_exported"],
            "characters": [{
                "cqi": 9001, "forename": "Rebel", "surname": "Leader",
                "is_general": True, "is_admiral": False, "is_colonel": False,
                "in_settlement": False, "region": "att_reg_eildon", "x": ex_x + 1, "y": ex_y,
                "movement_percent": 0, "force_cqi": 9501,
            }],
            "forces": [{
                "force_cqi": 9501, "is_army": True, "is_navy": False, "is_garrison": False,
                "general_cqi": 9001, "upkeep": 800,
                "units": [{"key": "mk_unit_spears", "strength_pct": 100}] * 4,
            }],
        })
        brief = br.build_briefing(state, "mk_fact_scotland")
        own_eildon = next(r for r in brief["our_faction"]["regions"] if r["key"] == "att_reg_eildon")
        self.assertTrue(own_eildon.get("rebel_army_present"))
        self.assertTrue(own_eildon.get("threatened"))
        rebels = next(f for f in brief["notable_factions"] if f["key"] == "rebels")
        self.assertEqual(rebels["relation"], "at_war")
        self.assertEqual(len(rebels["nearby_armies"]), 1)
        self.assertEqual(rebels["nearby_armies"][0]["cqi"], 9001)
        self.assertTrue(rebels["nearby_armies"][0].get("raiding_home_soil"))
        by_key = {r["key"]: r for r in rebels["nearby_regions"]}
        self.assertTrue(by_key["att_reg_ruin_exported"].get("is_ruin"))
        self.assertFalse(by_key["att_reg_rebel_city_exported"].get("is_ruin"))

    def test_walled_settlement_siege_initiation_and_assault_gating(self) -> None:
        state = _sample_state()
        for reg in state["regions"]:
            if reg["key"] == "att_reg_eboracum":
                reg["slots"] = [{"slot_index": 0, "building": {"key": "mk_bld_weskingdoms_castle_2"}}]
        brief = br.build_briefing(state, "mk_fact_scotland")
        eng = next(f for f in brief["notable_factions"] if f["key"] == "mk_fact_england")
        eboracum = next(r for r in eng["nearby_regions"] if r["key"] == "att_reg_eboracum")
        self.assertTrue(eboracum["is_walled"])

        # Army 38 without siege artillery can initiate a siege on walled settlements (no longer rejected).
        v_init, r_init = ex.validate_orders(
            [{"type": "attack_settlement", "cqi": 38, "target_region_key": "att_reg_eboracum"}],
            brief,
        )
        self.assertEqual(r_init, [])
        self.assertEqual(len(v_init), 1)
        self.assertEqual(v_init[0]["siege_action"], "initiate")
        batches = ex.build_state_writer_batches(v_init, "mk_fact_scotland", mid_turn=True)
        self.assertEqual(len(batches), 2)
        self.assertEqual([a["type"] for a in batches[0]["actions"]], ["attack"])
        self.assertEqual(
            [a["type"] for a in batches[1]["actions"]],
            ["build_siege_equipment", "maintain_siege"],
        )

        # submit_batches waits siege_wait_s before issuing siege follow-up batch.
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            res_dir = td_path / "results"
            res_dir.mkdir()
            sleeps: list[float] = []

            def fake_write(cmd, _p):
                res_dir.joinpath(f"{cmd['command_id']}.json").write_text(
                    json.dumps({"command_id": cmd["command_id"], "status": "executed", "actions": [{"ok": True}]}),
                    encoding="utf-8",
                )

            with mock.patch.object(ex.sw_write, "write_command", side_effect=fake_write):
                acks = ex.submit_batches(
                    batches,
                    command_path=td_path / "command.json",
                    result_path=td_path / "result.json",
                    siege_wait_s=2.5,
                    sleep_fn=sleeps.append,
                )
            self.assertEqual(len(acks), 2)
            self.assertEqual(sleeps, [2.5])

        # With siege artillery present in role_summary, direct settlement assault is used without follow-up wait.
        brief_art = br.build_briefing(state, "mk_fact_scotland")
        brief_art["our_faction"]["armies"][0]["role_summary"]["artillery"] = 1
        v_art, r_art = ex.validate_orders(
            [{"type": "attack_settlement", "cqi": 38, "target_region_key": "att_reg_eboracum"}],
            brief_art,
        )
        self.assertEqual(len(v_art), 1)
        self.assertEqual(r_art, [])
        self.assertEqual(v_art[0]["siege_action"], "direct")
        b_art = ex.build_state_writer_batches(v_art, "mk_fact_scotland", mid_turn=True)
        self.assertEqual(len(b_art), 1)
        self.assertEqual([a["type"] for a in b_art[0]["actions"]], ["attack"])

        # Already besieging army with can_assault=false cannot assault, must use maintain_siege / build_siege_equipment.
        state_besieging = _sample_state()
        state_besieging["factions"][0]["characters"][0]["region"] = "att_reg_eboracum"
        state_besieging["factions"][0]["characters"][0]["is_besieging"] = True
        for reg in state_besieging["regions"]:
            if reg["key"] == "att_reg_eboracum":
                reg["under_siege"] = True
                reg["can_assault"] = False
                reg["slots"] = [{"slot_index": 0, "building": {"key": "mk_bld_weskingdoms_castle_2"}}]
        siege_probe = {
            "has_siege": True,
            "can_assault": False,
            "turns_besieged": 0,
            "turns_until_attrition": 3,
            "turns_until_surrender": 9,
            "remaining_build_points": 6,
            "completed": [],
            "queued": [{"key": "battering_ram_light", "progress": 0, "cost": 1}],
            "available": [{"key": "battering_ram_light", "cost": 1}, {"key": "siege_tower_8m_light", "cost": 3}],
        }
        brief_wait = br.build_briefing(
            state_besieging,
            "mk_fact_scotland",
            siege_by_cqi={38: siege_probe},
            siege_by_region={"att_reg_eboracum": siege_probe},
        )
        self.assertTrue(brief_wait["our_faction"]["armies"][0]["is_besieging"])
        self.assertFalse(brief_wait["our_faction"]["armies"][0]["siege"]["can_assault"])

        v_bad_atk, r_bad_atk = ex.validate_orders(
            [{"type": "attack_settlement", "cqi": 38, "target_region_key": "att_reg_eboracum"}],
            brief_wait,
        )
        self.assertEqual(v_bad_atk, [])
        self.assertIn("can_assault=false", r_bad_atk[0]["reason"])

        v_maint, r_maint = ex.validate_orders(
            [{"type": "maintain_siege", "cqi": 38, "equipment": ["siege_tower_8m_light"]}],
            brief_wait,
        )
        self.assertEqual(r_maint, [])
        b_maint = ex.build_state_writer_batches(v_maint, "mk_fact_scotland", mid_turn=True)
        self.assertEqual(
            [a["type"] for a in b_maint[0]["actions"]],
            ["build_siege_equipment", "maintain_siege"],
        )
        self.assertEqual(b_maint[0]["actions"][0]["item_key"], "siege_tower_8m_light")

        # Once equipment finishes (can_assault=true), attack_settlement translates to initiate_siege_assault.
        siege_ready = dict(siege_probe, can_assault=True, turns_besieged=1, completed=["battering_ram_light"], queued=[])
        brief_ready = br.build_briefing(
            state_besieging,
            "mk_fact_scotland",
            siege_by_cqi={38: siege_ready},
            siege_by_region={"att_reg_eboracum": siege_ready},
        )
        wait_ready, wait_rejected = ex.validate_orders(
            [{"type": "maintain_siege", "cqi": 38, "build_equipment": False}],
            brief_ready,
        )
        self.assertEqual(wait_rejected, [])
        wait_batches = ex.build_state_writer_batches(wait_ready, "mk_fact_scotland", mid_turn=True)
        self.assertEqual([a["type"] for a in wait_batches[0]["actions"]], ["maintain_siege"])

        v_assault, r_assault = ex.validate_orders(
            [{"type": "attack_settlement", "cqi": 38, "target_region_key": "att_reg_eboracum"}],
            brief_ready,
        )
        self.assertEqual(r_assault, [])
        self.assertEqual(v_assault[0]["siege_action"], "assault")
        b_assault = ex.build_state_writer_batches(v_assault, "mk_fact_scotland", mid_turn=True)
        self.assertEqual([a["type"] for a in b_assault[0]["actions"]], ["initiate_siege_assault"])

    def test_replacement_colonel_field_army_not_treated_as_static_garrison(self) -> None:
        state = _sample_state()
        scot = state["factions"][0]
        # Replace general 38 with a field replacement colonel + add a true 0-upkeep settled garrison colonel
        scot["characters"][0]["is_general"] = False
        scot["characters"][0]["is_colonel"] = True
        scot["forces"][0]["upkeep"] = 1800
        scot["characters"].append(
            {
                "cqi": 469,
                "forename": "Rory",
                "surname": "",
                "x": 118,
                "y": 632,
                "region": "att_reg_eildon",
                "in_settlement": True,
                "is_general": False,
                "is_colonel": True,
                "movement_percent": 0,
                "force_cqi": 99,
            }
        )
        scot["forces"][2]["upkeep"] = 0
        scot["forces"][2]["units"] = [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0}]
        brief = br.build_briefing(state, "mk_fact_scotland")
        armies_by_cqi = {a["cqi"]: a for a in brief["our_faction"]["armies"]}
        self.assertIn(38, armies_by_cqi)
        self.assertNotIn(469, armies_by_cqi)


class TestRunTurn(unittest.TestCase):
    def test_trade_probe_uses_actual_outgoing_terms_and_ignores_open_negotiations(self) -> None:
        from ai_agent.faction_ai.telemetry import TurnTiming

        own = {"key": "us", "regions": ["home"], "at_war_with": ["enemy"], "trading_with": ["already"]}
        state = {"turn": 5, "factions": [own] + [
            {"key": key, "regions": [key]} for key in ("ally", "blocked", "busy", "enemy", "already")
        ]}
        result = {
            "after": {"turn_number": 5, "active_faction": "us"},
            "actions": [
                {
                    "index": 1,
                    "ok": True,
                    "return_value": {
                        "non_aggression_pacts_with": [],
                        "trading_with": ["old_partner"],
                        "can_trade": ["ally", "ignored_horde"],
                    },
                }
            ],
        }
        timing = TurnTiming()
        with mock.patch.object(ex.sw_write, "write_command") as write, mock.patch.object(
            ex.sw_write, "wait_for_result", return_value=result,
        ) as wait:
            partners, status = rt._probe_trade_partners(state, own, timing, 2)
            self.assertEqual((partners, status), (["ally"], "checked"))
            command = write.call_args.args[0]
            self.assertEqual((command["turn_phase"], command["faction_key"]), ("immediate", "us"))
            self.assertEqual(len(command["actions"]), 1)
            self.assertEqual(command["actions"][0]["type"], "query_treaty")
            self.assertEqual(command["actions"][0]["target_faction_key"], "all")
            valid, rejected = ex.validate_orders([
                {"type": "propose_deal", "target_faction_key": key, "actions": ["trade_agreement"]}
                for key in ("ally", "blocked")
            ], {
                "our_faction": {"key": "us", "verified_trade_partners": partners},
                "notable_factions": [{"key": "ally"}, {"key": "blocked"}],
            })
            self.assertEqual([order["target_faction_key"] for order in valid], ["ally"])
            self.assertEqual(rejected[0]["order"]["target_faction_key"], "blocked")
            wait.return_value = {**result, "after": {"turn_number": 6, "active_faction": "us"}}
            self.assertEqual(rt._probe_trade_partners(state, own, timing, 2), ([], "unknown"))
            wait.side_effect = TimeoutError("last status: queued")
            self.assertEqual(rt._probe_trade_partners(state, own, timing, 2), ([], "unknown"))
            self.assertEqual(timing.spans[2]["command_id"], write.call_args.args[0]["command_id"])
            write.reset_mock()
            self.assertEqual(rt._probe_trade_partners({**state, "is_player_turn": True}, own, timing, None),
                             ([], "unknown"))
            write.assert_not_called()
        self.assertEqual(timing.spans[0]["phase"], "trade_eligibility_probe")
        self.assertEqual(timing.spans[0]["checked"], 3)
        self.assertEqual(timing.spans[0]["available"], 1)
        self.assertEqual(timing.spans[0]["unverified_factions"], [])
        self.assertEqual(timing.spans[0]["step"], 2)
        self.assertGreaterEqual(timing.spans[0]["duration_ms"], 0)
        self.assertEqual(timing.spans[1]["status"], "turn_context_changed")
        self.assertEqual(timing.spans[1]["observed_turn"], 6)
        self.assertEqual(timing.spans[2]["error"], "last status: queued")

    def test_bundled_query_treaty_can_trade_skips_extra_trade_probe(self) -> None:
        state = {
            "turn": 5,
            "is_player_turn": False,
            "regions": [{"key": "r_us"}, {"key": "r_ally"}, {"key": "r_war"}],
            "factions": [
                {"key": "us", "regions": ["r_us"], "at_war_with": ["war_enemy"], "trading_with": []},
                {"key": "ally", "regions": ["r_ally"]},
                {"key": "war_enemy", "regions": ["r_war"]},
                {"key": "horde", "regions": []},
            ],
        }
        prepared = {
            "treaty": {
                "non_aggression_pacts_with": ["ally"],
                "can_trade": ["ally", "war_enemy", "horde"],
            },
            "force_management": None,
            "recruit_by_cqi": {},
            "siege_by_cqi": {},
            "siege_by_region": {},
        }
        mem: dict[str, Any] = {}
        with tempfile.TemporaryDirectory() as td:
            sf = Path(td) / "state.json"
            sf.write_text(json.dumps(state), encoding="utf-8")
            with mock.patch.object(rt, "refresh_live_state"), \
                 mock.patch.object(rt, "_probe_trade_partners", side_effect=AssertionError("should not probe")) as ptp, \
                 mock.patch.object(rt, "load_or_probe_terrain_map", return_value=None), \
                 mock.patch.object(rt, "build_briefing", return_value={"our_faction": {"key": "us"}}):
                loaded_state, _, _ = rt._load_and_probe_briefing(
                    sf,
                    "us",
                    player_faction_key="player",
                    incoming_offers=[],
                    refresh_state=True,
                    prepared_briefing=prepared,
                    memory=mem,
                )
                ptp.assert_not_called()
        own = loaded_state["factions"][0]
        self.assertEqual(own["verified_trade_partners"], ["ally"])
        self.assertEqual(own["trade_eligibility_status"], "checked")
        self.assertEqual(mem["_trade_probe"]["partners"], ["ally"])

    def test_no_ai_preview_and_dry_run_turn(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            state_path = td_path / "state.json"
            mem_path = td_path / "mem.json"
            state_path.write_text(json.dumps(_sample_state()), encoding="utf-8")

            preview = rt.run_faction_turn(
                state_file=state_path,
                memory_file=mem_path,
                no_ai=True,
            )
            self.assertEqual(preview["status"], "no_ai_preview")
            self.assertFalse(mem_path.exists())

            ai_reply = json.dumps(
                {
                    "thought_summary": "Stage William near York",
                    "orders": [{"type": "move_army", "cqi": 38, "x": 139, "y": 612, "reason": "advance"}],
                    "memory_update": {"current_goal": "Take York", "turn_note": "Moved William south"},
                }
            )
            with mock.patch.object(pl, "send_codex_message", return_value=ai_reply):
                res = rt.run_faction_turn(
                    agent="codex",
                    state_file=state_path,
                    memory_file=mem_path,
                )
            self.assertEqual(res["status"], "dry_run_planned")
            self.assertEqual(len(res["valid_orders"]), 1)
            self.assertEqual(len(res["state_writer_batches"]), 3)
            self.assertFalse(mem_path.exists())
            self.assertFalse(mem_path.with_suffix(".movement.jsonl").exists())


    def test_last_planning_step_records_uncaptured_city_in_memory(self) -> None:
        initial = _sample_state()
        after = _sample_state()
        after["factions"][0]["characters"][0].update(x=140, y=611, movement_percent=100)
        snapshots = [(state, br.build_briefing(state, cfg.FACTION_KEY), True) for state in (initial, after)]
        plan = {"orders": [{"type": "attack_settlement", "cqi": 38, "target_region_key": "att_reg_eboracum"}]}
        ack = {"status": "executed", "actions": [{"type": "attack", "ok": True, "index": 1}]}
        audit = mock.Mock()

        def submit(batches, *, before_write, **kwargs):
            before_write(batches)
            return [ack]

        with tempfile.TemporaryDirectory() as tmp:
            memory_file = Path(tmp) / "memory.json"
            with (
                mock.patch.object(rt, "_load_and_probe_briefing", side_effect=snapshots),
                mock.patch.object(rt.TurnSession, "plan_prompt", return_value={"plan": plan}) as planner,
                mock.patch.object(rt, "submit_batches", side_effect=submit),
            ):
                out = rt.run_faction_turn(memory_file=memory_file, execute=True, refresh_state=True,
                                          mid_turn=True, max_steps=1, strategic_review=False, audit=audit)
            planner.assert_called_once()
            self.assertTrue(out["step_limit_reached"])
            self.assertIn("post_combat_or_siege", out["followup_triggers_at_limit"])
            fact, = mem.load_memory(memory_file, cfg.FACTION_KEY)["combat_history"]
            self.assertEqual(fact["owner_after"], "mk_fact_england")
            self.assertTrue(fact["moved_closer"])
            self.assertFalse(fact["captured"])
            self.assertEqual(fact["battle_result"], "unconfirmed")
            evidence = {call.args[0]: call.kwargs for call in audit.call_args_list}
            self.assertEqual(evidence["model_request"]["prompt"], planner.call_args.args[0])
            self.assertEqual(evidence["model_result"]["plan"], plan)
            self.assertIn("valid_orders", evidence["orders_validated"])
            self.assertEqual(evidence["writer_publish_attempt"]["commands"][0]["actions"][0]["type"], "attack")
            self.assertEqual(evidence["writer_receipts"]["receipts"], [ack])
            self.assertEqual(evidence["step_outcome"]["combat_updates"][0]["battle_result"], "unconfirmed")
            self.assertEqual(evidence["step_outcome"]["snapshot"]["forces"][0]["x"], 140)
            self.assertIn("post_combat_or_siege", evidence["step_outcome"]["followup_triggers"])

    def test_combat_result_matching_and_roll_back(self) -> None:
        initial, after = _sample_state(), _sample_state()
        after["factions"][0]["forces"][0]["units"][0]["strength_pct"] = 29.0
        after["recent_events"] = [
            {"turn": 4, "battle": {"sequence": 1, "attacker_cqi": 38, "defender_cqi": 46,
                                   "attacker_battle_result": "CLOSE_DEFEAT"}},
            {"turn": 4, "battle": {"sequence": 2, "attacker_cqi": 38, "defender_cqi": 47,
                                   "attacker_battle_result": "VICTORY"}},
        ]
        order = {"type": "attack_army", "cqi": 38, "target_cqi": 46}
        before_brief, after_brief = [br.build_briefing(state, cfg.FACTION_KEY) for state in (initial, after)]
        fact, = combat.observe_attacks([order], {38}, initial, after, before_brief, after_brief)
        self.assertEqual(fact["battle_result"], "defeat")
        self.assertEqual(fact["avg_strength_pct_before_after"], [95.0, 29.0])
        self.assertEqual(combat.observe_attacks([order], set(), initial, after, before_brief, after_brief), [])
        memory = mem.apply_memory_update(mem.default_memory(cfg.FACTION_KEY), None, turn=4, combat_updates=[fact])
        self.assertEqual(mem.memory_for_prompt(memory)["combat_history"], [fact])
        mem.sync_memory_for_turn(memory, 4)
        self.assertEqual(memory["combat_history"], [])


    @staticmethod
    def _field_attack_briefing(attacker: tuple[int, int], target: tuple[int, int] | None, target_units: int = 6) -> dict[str, Any]:
        """Turgon hunting Gorzag, with positions from the Gondor vs Mordor run."""
        spotted = [] if target is None else [
            {"cqi": 700, "name": "Gorzag", "x": target[0], "y": target[1], "unit_count": target_units, "avg_strength_pct": 90.0}
        ]
        return {
            "our_faction": {"key": "rom_fact_gondor", "armies": [
                {"cqi": 944, "name": "Turgon", "x": attacker[0], "y": attacker[1], "unit_count": 20, "avg_strength_pct": 100.0}
            ]},
            "notable_factions": [{"key": "rom_fact_mordor", "nearby_armies": spotted}],
        }

    def _observe_field_attack(self, before: dict[str, Any], after: dict[str, Any], turn: int = 70) -> dict[str, Any]:
        order = {"type": "attack_army", "cqi": 944, "target_cqi": 700}
        fact, = combat.observe_attacks([order], {944}, {"turn": turn}, {"turn": turn}, before, after)
        return fact

    def test_field_attack_tells_retreat_from_target_not_reached(self) -> None:
        before = self._field_attack_briefing((347, 263), (330, 264))
        base = {"turn": 70, "army_cqi": 944, "army": "Turgon", "target_cqi": 700, "target": "Gorzag"}

        fled = self._observe_field_attack(before, self._field_attack_briefing((331, 264), (312, 270)))
        self.assertEqual(fled, {
            **base, "battle_result": "target_retreated", "target_position": [312, 270],
            "own_armies_nearby": [{"cqi": 944, "name": "Turgon", "movement_remaining_pct": None, "can_move": None,
                                   "distance": 19.9, "in_support_range": False}],
        })
        self.assertIn("Gorzag retreated without a battle.", rt._order_receipt_summary([], [], [fled]))

        short = self._observe_field_attack(before, self._field_attack_briefing((339, 263), (330, 264)))
        self.assertEqual(short, {**base, "battle_result": "unconfirmed", "attacker_moved": 8.0, "distance_to_target": 9.1})

        # Out of sight or destroyed: say only what the briefing shows.
        hidden = self._observe_field_attack(before, self._field_attack_briefing((331, 264), None))
        self.assertEqual(hidden, {**base, "battle_result": "unconfirmed", "attacker_moved": 16.0})

        # A retreat never costs troops, so losses mean a battle whose result was not read.
        hurt = self._observe_field_attack(before, self._field_attack_briefing((331, 264), (312, 270), target_units=3))
        self.assertEqual(hurt["battle_result"], "unconfirmed")

    def test_supporters_of_a_retreated_target_can_be_used_again_the_same_turn(self) -> None:
        def briefing(attacker_x: int, target_x: int, attacker_mp: int) -> dict[str, Any]:
            state = _sample_state()
            state["turn"] = 70
            scot, england = [next(f for f in state["factions"] if f["key"] == key)
                             for key in ("mk_fact_scotland", "mk_fact_england")]
            scot["at_war_with"], england["at_war_with"] = ["mk_fact_england"], ["mk_fact_scotland"]
            built = br.build_briefing(state, cfg.FACTION_KEY)
            land = dict(built["our_faction"]["armies"][0], is_navy=False, is_at_sea=False, in_settlement=False,
                        stance="DEFAULT", y=100)
            built["our_faction"]["armies"] = [
                {**land, "cqi": 1, "name": "First", "x": attacker_x, "can_move": attacker_mp > 0, "movement_remaining_pct": attacker_mp},
                {**land, "cqi": 2, "name": "Support", "x": 112, "can_move": True, "movement_remaining_pct": 100},
                {**land, "cqi": 3, "name": "Second", "x": 125, "can_move": True, "movement_remaining_pct": 80},
                {**land, "cqi": 4, "name": "Far", "x": 400, "can_move": True, "movement_remaining_pct": 100},
            ]
            built["our_faction"]["at_war_with"] = ["mk_fact_england"]
            built["notable_factions"] = [{"key": "mk_fact_england", "relation": "at_war", "at_war": True, "nearby_armies": [
                {"cqi": 700, "name": "Prey", "x": target_x, "y": 100, "unit_count": 6, "avg_strength_pct": 90.0,
                 "assault_odds": {"best_cqi": 3, "solo_ratio": 2.0, "verdict": "FAVORABLE"}}]}]
            return built

        before, after = briefing(90, 110, 100), briefing(109, 116, 0)
        first = {"type": "attack_army", "cqi": 1, "target_cqi": 700, "support_cqis": [2]}
        valid, rejected = ex.validate_orders([first], before)
        self.assertEqual((len(valid), rejected), (1, []))
        fact, = combat.observe_attacks([first], {1}, {"turn": 70}, {"turn": 70}, before, after)
        self.assertEqual(fact["battle_result"], "target_retreated")
        self.assertEqual([(a["name"], a["distance"], a["can_move"], a["in_support_range"]) for a in fact["own_armies_nearby"]],
                         [("Support", 4.0, True, True), ("First", 7.0, False, False), ("Second", 9.0, True, False)])
        self.assertEqual(fact["assault_odds"]["best_cqi"], 3)

        # The same supporter backs a second attacker, or attacks itself.
        for second in ({**first, "cqi": 3}, {"type": "attack_army", "cqi": 2, "target_cqi": 700}):
            valid, rejected = ex.validate_orders([second], after)
            self.assertEqual((len(valid), rejected), (1, []))
        saved, = mem._merge_combat_history([], [fact])
        self.assertFalse({"own_armies_nearby", "assault_odds", "target_position"} & set(saved))

    def test_attacker_of_a_retreated_target_may_attack_again_in_a_later_step(self) -> None:
        def state(attacker_x: int, target_x: int) -> dict[str, Any]:
            s = _sample_state()
            s["is_player_turn"] = False
            scot, england = s["factions"][:2]
            england["at_war_with"] = ["mk_fact_scotland"]
            scot["characters"][0].update(x=attacker_x, y=617, movement_percent=0)
            england["characters"][0].update(x=target_x, y=617)
            return s

        first, later = state(142, 146), state(145, 152)
        attack = {"type": "attack_army", "cqi": 38, "target_cqi": 46}
        # Step 2 names a supporter that is out of range, so Step 3 has to send the corrected attack.
        replies = iter([{"orders": [attack]}, {"orders": [{**attack, "support_cqis": [999]}]}, {"orders": [attack]}, {"orders": []}])
        prompts: list[str] = []

        def answer(prompt, **_kwargs):
            prompts.append(prompt)
            return json.dumps(next(replies))

        def submit(batches, **_kwargs):
            return [{"command_id": b["command_id"], "status": "executed",
                     "actions": [{"type": a["type"], "ok": True, "message": "queued=false"} for a in b["actions"]]} for b in batches]

        def load(*_args, **_kwargs):
            current = later if prompts else first
            return current, br.build_briefing(current, cfg.FACTION_KEY), True

        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "state.json"
            state_file.write_text(json.dumps(first), encoding="utf-8")
            with (
                mock.patch.object(pl, "send_codex_message", side_effect=answer),
                mock.patch.object(rt, "submit_batches", side_effect=submit),
                mock.patch.object(rt, "_load_and_probe_briefing", side_effect=load),
                mock.patch.object(rt, "load_or_probe_terrain_map", return_value=None),
                mock.patch.object(ex.sw_write, "write_command", side_effect=RuntimeError("no game in tests")),
            ):
                out = rt.run_faction_turn(
                    agent="codex", state_file=state_file, memory_file=Path(tmp) / "memory.json", execute=True,
                    refresh_state=True, mid_turn=True, strategic_review=False, include_faction_lore=False,
                    faction_key=cfg.FACTION_KEY,
                )
        self.assertIn("TARGET RETREATED", prompts[1])
        self.assertEqual([o["type"] for o in out["valid_orders"]], ["attack_army", "attack_army"])

    def test_armies_near_a_retreated_target_match_land_or_sea_and_keep_movement_flags(self) -> None:
        def force(cqi: int, **flags: Any) -> dict[str, Any]:
            return {"cqi": cqi, "name": str(cqi), "x": cqi, "y": 0, "can_move": False, "movement_remaining_pct": 0, **flags}

        brief = {"our_faction": {"armies": [
            force(1, can_restore_move_via_default=True), force(2, is_navy=True), force(3, is_at_sea=True), force(4),
        ]}}
        land = combat._own_armies_near(brief, {"x": 0, "y": 0})
        self.assertEqual([a["cqi"] for a in land], [1, 4])
        self.assertTrue(land[0]["can_restore_move_via_default"])
        self.assertNotIn("can_restore_move_via_default", land[1])
        self.assertEqual([a["cqi"] for a in combat._own_armies_near(brief, {"x": 0, "y": 0, "is_navy": True})], [2, 3])

    def test_attack_that_never_started_reports_the_stance(self) -> None:
        before = self._field_attack_briefing((347, 263), (330, 264))
        after = self._field_attack_briefing((347, 263), (330, 264))
        after["our_faction"]["armies"][0]["stance"] = "MUSTER"
        fact = self._observe_field_attack(before, after)
        self.assertEqual((fact["attacker_moved"], fact["attacker_stance"]), (0.0, "MUSTER"))
        self.assertIn("ATTACK DID NOT START", pl.build_followup_prompt({"combat_updates": [fact]}, step=2, max_steps=3))
        after["our_faction"]["armies"][0]["stance"] = "DEFAULT"
        self.assertNotIn("attacker_stance", self._observe_field_attack(before, after))

    def test_repeated_field_attacks_count_attempts_until_a_battle(self) -> None:
        before = self._field_attack_briefing((347, 263), (330, 264))
        fled = self._observe_field_attack(before, self._field_attack_briefing((331, 264), (312, 270)))
        for field in combat.SAME_TURN_FIELDS:
            fled.pop(field, None)  # memory drops what is stale next turn
        history: list[dict[str, Any]] = []
        for turn in (70, 73, 76):
            history = mem._merge_combat_history(history, [{**fled, "turn": turn}])
        self.assertEqual(history, [{**fled, "turn": 76, "attempts_without_battle": 3}])

        fought = {**fled, "turn": 77, "battle_result": "victory"}
        history = mem._merge_combat_history(history, [fought, {**fled, "turn": 78}])
        self.assertEqual(history, [fought, {**fled, "turn": 78}])

    def test_delayed_capture_resolves_latest_target_without_inventing_battle(self) -> None:
        state = _sample_state()
        state["turn"] = 6
        owner = cfg.FACTION_KEY
        target = "att_reg_eboracum"
        next(r for r in state["regions"] if r["key"] == target)["owner"] = owner
        memory = mem.default_memory(owner)
        memory["_prev_snapshot"] = {"turn": 5, "regions": {"att_reg_eildon": "Eildon"}}
        attempt = {"turn": 4, "army_cqi": 38, "target_region": target, "owner_after": "mk_fact_england",
                   "owner_unchanged": True, "battle_result": "unconfirmed", "stalled_attempts": 2}
        field_attack = {"turn": 5, "army_cqi": 41, "target_cqi": 44, "battle_result": "unconfirmed"}
        memory["combat_history"] = [
            {**attempt, "turn": 3, "army_cqi": 39}, {**attempt, "army_cqi": 40}, attempt, field_attack,
        ]
        state["recent_events"] = [
            {"turn": 6, "battle": {"attacker_cqi": 41, "defender_cqi": 45, "attacker_battle_result": "VICTORY"}},
            {"turn": 6, "battle": {"attacker_cqi": 41, "defender_cqi": 44, "attacker_battle_result": "DEFEAT"}},
        ]

        combat.reconcile_delayed_attacks(memory, state, owner)
        expired, older, capture, field = memory["combat_history"]
        self.assertNotIn("captured", expired)
        self.assertNotIn("captured", older)
        self.assertTrue(capture["captured"])
        self.assertEqual((capture["turn"], capture["resolved_turn"]), (4, 6))
        self.assertEqual(capture["battle_result"], "unconfirmed")
        self.assertNotIn("stalled_attempts", capture)
        self.assertEqual(field["battle_result"], "defeat")
        self.assertTrue(attempt["owner_unchanged"])

    def test_movement_readback_counts_ap_and_checks_garrison_entry(self) -> None:
        from ai_agent.faction_ai.movement import move_readback, read_move_positions

        order = {"type": "move_army", "cqi": 1, "x": 56, "y": 314, "target_region_key": "bordeaux"}
        before = {"x": 52, "y": 314, "movement_remaining_pct": 80, "stance": "DEFAULT"}
        char = {"exists": True, "cqi": 1, "faction": "england", "x": 56, "y": 314, "movement_percent": 55}
        receipt = {"after": {"turn_number": 3, "active_faction": "england"},
                   "actions": [{"ok": True, "return_value": {"character": char}}]}
        with mock.patch.object(ex.sw_write, "write_command") as write, mock.patch.object(
            ex.sw_write, "wait_for_result", return_value=receipt,
        ) as wait:
            details = {}
            found, command_id = read_move_positions("england", 3, {1}, diagnostics=details)
            self.assertEqual(found, {1: char})
            self.assertEqual((details["status"], details["command_id"]), ("observed", command_id))
            self.assertEqual(write.call_args.args[0]["turn_phase"], "immediate")
            self.assertEqual(read_move_positions("england", 4, {1}), ({}, None))
            wait.return_value = {**receipt, "after": {**receipt["after"], "active_faction": "wales"}}
            self.assertEqual(read_move_positions("england", 3, {1}), ({}, None))
            wait.return_value = {**receipt, "after": {**receipt["after"], "pending_battle": {"is_active": True}}}
            self.assertEqual(read_move_positions("england", 3, {1}), ({}, None))
            wait.side_effect = TimeoutError("last status: queued")
            details = {}
            self.assertEqual(read_move_positions("england", 3, {1}, diagnostics=details), ({}, None))
            self.assertEqual((details["status"], details["command_id"]), ("timeout", wait.call_args.args[0]))
        outside = move_readback(order, before, {**char, "in_settlement": False}, dispatched=True, sent=[])
        inside = move_readback(order, before, {**char, "in_settlement": True}, dispatched=True, sent=[])
        self.assertEqual(outside["status"], "settlement_not_entered")
        self.assertEqual(inside["status"], "entered_settlement")
        self.assertEqual(outside["movement_left_pct"], 45)
        self.assertEqual(outside["movement_used_pct_points"], 35)
        mustered = move_readback(order, before, {
            **char, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_MUSTER", "movement_percent": 100,
        }, dispatched=True, sent=[])
        self.assertEqual(mustered["movement_left_pct"], 0)
        self.assertIsNone(mustered["movement_used_pct_points"])

    def test_own_city_shows_the_garrison_that_stays_when_the_army_leaves(self) -> None:
        state = _sample_state()
        scotland = state["factions"][0]
        city = next(r for r in state["regions"] if r["key"] == scotland["regions"][0])
        city["garrison_unit_count"] = 20  # the game reports the field army that stands inside
        scotland["characters"].append({"cqi": 900, "is_colonel": True, "in_settlement": True, "region": city["key"], "x": city["x"], "y": city["y"]})
        scotland["forces"].append({
            "force_cqi": 901, "general_cqi": 900, "is_garrison": True, "is_navy": False, "upkeep": 0,
            "garrison_region": city["key"], "units": [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0}] * 6,
        })
        shown = next(r for r in br.build_briefing(state, "mk_fact_scotland")["our_faction"]["regions"] if r["key"] == city["key"])
        self.assertEqual(shown["garrison_unit_count"], 6)

    def test_city_entry_uses_the_garrison_order_from_any_distance(self) -> None:
        from ai_agent.faction_ai.movement import move_readback, recovery_order

        brief = {"our_faction": {
            "key": "england", "regions": [{"key": "bordeaux", "x": 147, "y": 433}],
            "armies": [{"cqi": 1, "x": 146, "y": 431, "can_move": True, "stance": "DEFAULT"}],
        }}
        for request in ({"type": "enter_settlement", "target_region_key": "bordeaux"},
                        {"type": "move_army", "x": 147, "y": 433}):
            valid, rejected = ex.validate_orders([{"cqi": 1, **request}], brief)
            self.assertEqual(rejected, [])
            batches = ex.build_state_writer_batches(valid, "england", mid_turn=True)
            self.assertEqual(batches[0]["actions"][0]["type"], "join_garrison")
            self.assertEqual(batches[0]["actions"][0]["region_key"], "bordeaux")
        brief["our_faction"]["armies"][0].update(x=25, y=312)
        valid, _ = ex.validate_orders([{"type": "enter_settlement", "cqi": 1, "target_region_key": "bordeaux"}], brief)
        self.assertEqual(ex.build_state_writer_batches(valid, "england", mid_turn=True)[0]["actions"][0]["type"], "join_garrison")
        # Coordinates are used only if the game ignored the order, never for an army that is on its way.
        army = {**brief["our_faction"]["armies"][0], "movement_remaining_pct": 100}
        for position, expected in (((25, 312), "settlement_coordinates"), ((60, 340), None)):
            seen = move_readback(valid[0], army, {
                "x": position[0], "y": position[1], "movement_percent": 20, "stance": "DEFAULT", "in_settlement": False,
            }, dispatched=True, sent=[])
            retry = recovery_order(valid[0], army, seen, brief, None, avoid=set())
            self.assertEqual(retry and retry[1], expected)
            if retry:
                action = ex.build_state_writer_batches([retry[0]], "england", mid_turn=True)[0]["actions"][0]
                self.assertEqual((action["type"], action["x"], action["y"]), ("move_to", 147, 433))
        brief["our_faction"]["regions"][0]["under_siege"] = True
        valid, rejected = ex.validate_orders([{"type": "enter_settlement", "cqi": 1, "target_region_key": "bordeaux"}], brief)
        self.assertFalse(valid)
        self.assertIn("besieged", rejected[0]["reason"])

    def test_second_army_is_not_sent_into_a_city_that_holds_one(self) -> None:
        from ai_agent.faction_ai.movement import move_readback

        brief = {"our_faction": {
            "key": "england", "regions": [{"key": "bordeaux", "x": 147, "y": 433}],
            "armies": [{"cqi": 1, "x": 146, "y": 431, "can_move": True, "stance": "DEFAULT"},
                       {"cqi": 2, "x": 147, "y": 433, "can_move": True, "stance": "DEFAULT",
                        "in_settlement": True, "region_key": "bordeaux"}],
        }}
        enter = {"type": "enter_settlement", "cqi": 1, "target_region_key": "bordeaux"}
        valid, rejected = ex.validate_orders([enter], brief)
        self.assertEqual(valid, [])
        self.assertIn("army 2 is already inside", rejected[0]["reason"])
        # Allowed when the army inside leaves in the same plan.
        valid, rejected = ex.validate_orders([{"type": "move_army", "cqi": 2, "x": 150, "y": 440}, enter], brief)
        self.assertEqual((len(valid), rejected), (2, []))

        order = {"cqi": 1, "x": 147, "y": 433, "target_region_key": "bordeaux"}
        after = {"x": 146, "y": 432, "movement_percent": 20, "stance": "DEFAULT", "in_settlement": False, "unit_count": 1}
        seen = move_readback(order, {"x": 140, "y": 430, "unit_count": 9}, after, dispatched=True, sent=[])
        self.assertEqual((seen["status"], seen["units_before"], seen["units_left"]), ("merged_into_city_army", 9, 1))
        seen = move_readback(order, {"x": 140, "y": 430, "unit_count": 1}, after, dispatched=True, sent=[])
        self.assertEqual(seen["status"], "settlement_not_entered")

    def test_blocked_land_destination_is_replaced_before_dispatch(self) -> None:
        plain = tm.build_raw_tile(cgt=tm.CGT_GRASSLAND, land_passable=True)
        blocked = tm.build_raw_tile(cgt=tm.CGT_MOUNTAIN, land_passable=False)
        terrain = tm.TerrainMap(12, 12, array.array("H", [plain] * 144))
        terrain.tiles[8 * 12 + 8] = blocked
        briefing = {"our_faction": {"key": "scotland", "armies": [
            {"cqi": 1, "x": 4, "y": 4, "can_move": True, "stance": "DEFAULT"},
        ]}}
        valid, rejected = ex.validate_orders(
            [{"type": "move_army", "cqi": 1, "x": 8, "y": 8}], briefing, terrain_map=terrain,
        )
        self.assertEqual(rejected, [])
        self.assertEqual(valid[0]["requested_xy"], [8, 8])
        self.assertTrue(valid[0]["terrain_fallback"])
        self.assertTrue(terrain.is_land_passable(valid[0]["x"], valid[0]["y"]))

    def test_failed_move_retries_once_and_reports_outcome_to_same_turn_planner(self) -> None:
        movement_map = tm.TerrainMap(12, 12, array.array("H", [
            tm.build_raw_tile(cgt=tm.CGT_GRASSLAND, land_passable=True)
        ] * 144))
        army = {"cqi": 38, "x": 4, "y": 4, "stance": "DEFAULT", "can_move": True, "movement_remaining_pct": 100}
        brief = {"our_faction": {"key": "scotland", "armies": [army]}, "turn": 4}
        order = {"type": "move_army", "cqi": 38, "x": 8, "y": 8}
        char = {"cqi": 38, "x": 4, "y": 4, "movement_percent": 0, "stance": "DEFAULT"}

        for retry_succeeds in (True, False):
            with self.subTest(retry_succeeds=retry_succeeds), tempfile.TemporaryDirectory() as td:
                batches = ex.build_state_writer_batches([order], "scotland", mid_turn=True)
                ack = {"actions": [{"index": 1, "type": "move_to", "ok": True}]}
                acks = [ack]
                landed = {**char}
                def fake_submit(retry_batches, **kwargs):
                    alternate = retry_batches[0]["actions"][0]
                    self.assertNotEqual((alternate["x"], alternate["y"]), (8, 8))
                    if retry_succeeds:
                        landed.update(x=alternate["x"], y=alternate["y"], movement_percent=35)
                    return [ack]

                memory_path = Path(td) / "scotland.json"
                with mock.patch.object(rt, "read_move_positions", side_effect=[
                    ({38: char}, "inspect-initial"), ({38: landed}, "inspect-alternate"),
                ]), mock.patch.object(rt, "submit_batches", side_effect=fake_submit) as submit:
                    result, blocker = rt._read_and_recover_moves(
                        faction_key="scotland", turn=4, step=1, briefing=brief, orders=[order],
                        batches=batches, acks=acks, memory_path=memory_path, terrain_map=movement_map,
                        retries_used=set(), attempted_moves={(38, 8, 8)}, timing=rt.TurnTiming(),
                        before_order_write=None, after_execute_fn=None, check_cancel=None,
                    )
                submit.assert_called_once()
                self.assertIsNone(blocker)
                logged = json.loads(memory_path.with_suffix(".movement.jsonl").read_text(encoding="utf-8"))
                self.assertEqual(logged["retry_readback_receipt_id"], "inspect-alternate")
                self.assertEqual(result[0]["first_attempt"]["status"], "blocked")
                self.assertEqual(result[0]["movement_left_pct"], 65 if retry_succeeds else 100)
                self.assertEqual(result[0]["movement_used_pct_points"], 35 if retry_succeeds else 0)
                triggers, delta = rt._assess_step_and_build_delta(
                    prev_briefing=brief, next_briefing=brief, step_valid=[order], step_rejected=[],
                    step_acks=acks, step_imm=[], succeeded_builds=[], failed_builds=[], failed_repairs=[],
                    deal_outcomes=[], retry_failed_builds=False, live_refreshed=False, movement_outcomes=result,
                )
                if retry_succeeds:
                    self.assertEqual(result[0]["status"], "arrived_nearby")
                    self.assertNotIn("stuck_move", triggers)
                else:
                    self.assertIn("stuck_move", triggers)
                    prompt = pl.build_followup_prompt(delta, step=2, max_steps=3)
                    self.assertIn('"retry_method":"nearby_land_tile"', prompt)
                    self.assertIn('"movement_left_pct":100', prompt)

    def test_out_of_movement_short_of_city_is_not_a_stuck_move(self) -> None:
        army = {"cqi": 38, "x": 4, "y": 4, "stance": "DEFAULT", "can_move": False, "movement_remaining_pct": 0}
        brief = {"our_faction": {"key": "scotland", "armies": [army]}, "turn": 4}
        order = {"type": "move_army", "cqi": 38, "x": 8, "y": 8, "target_region_key": "city"}
        for left, stuck in ((0, False), (30, True), (None, True)):
            with self.subTest(movement_left_pct=left):
                outcome = {"cqi": 38, "status": "settlement_not_entered", "movement_left_pct": left,
                           "requested_xy": (8, 8), "dispatched_xy": [], "to_xy": (4, 4)}
                triggers, delta = rt._assess_step_and_build_delta(
                    prev_briefing=brief, next_briefing=brief, step_valid=[order], step_rejected=[],
                    step_acks=[], step_imm=[], succeeded_builds=[], failed_builds=[], failed_repairs=[],
                    deal_outcomes=[], retry_failed_builds=False, live_refreshed=False, movement_outcomes=[outcome],
                )
                self.assertEqual("stuck_move" in triggers, stuck)
                flagged = any(a.get("move_blocked") for a in delta.get("changed_armies", []))
                self.assertEqual(flagged, stuck)

    def test_feedback_separates_rejection_dispatch_and_verified_effect(self) -> None:
        acks = [{"status": "partial_error", "actions": [
            {"type": "move_to", "ok": True},
            {"type": "force_declare_war", "ok": True, "after": {"faction": {"at_war_with_target": False}}},
            {"type": "instantly_dismantle_building", "ok": False, "message": "has_building=true"},
        ]}]
        results = rt._extract_immediate_results(acks)
        note = rt._order_receipt_summary(results, [{"order": {"type": "recruit_unit"}}])
        self.assertIn("Validation blocked 1 (recruit_unit)", note)
        self.assertIn("Writer reported failure for instantly_dismantle_building", note)
        self.assertIn("Dispatch acknowledgments for move_to, force_declare_war", note)
        compact, = mem._compact_order_results([{"immediate_results": results}])
        self.assertNotIn("succeeded", compact)
        self.assertEqual(len(compact["dispatched"]), 2)
        self.assertEqual(len(compact["failures"]), 1)


class TestMidTurnAndWatchTurns(unittest.TestCase):
    def test_mid_turn_batches_schedule_immediate_without_cai_locks(self) -> None:
        state = _sample_state()
        # Add an enemy army near Scotland so attack_army can also be tested.
        brief = br.build_briefing(state, "mk_fact_scotland")
        orders = [
            {"type": "move_army", "cqi": 38, "x": 139, "y": 612, "reason": "advance"},
            {"type": "set_stance", "cqi": 41, "stance": "DEFAULT", "reason": "uncamp"},
        ]
        valid, rejected = ex.validate_orders(orders, brief)
        self.assertEqual(rejected, [])
        batches = ex.build_state_writer_batches(valid, "mk_fact_scotland", mid_turn=True)
        self.assertEqual(len(batches), 1)
        self.assertEqual(batches[0]["turn_phase"], "immediate")
        act_types = [a["type"] for a in batches[0]["actions"]]
        self.assertEqual(act_types, ["force_character_force_into_stance", "move_to"])
        move_act = next(a for a in batches[0]["actions"] if a["type"] == "move_to")
        self.assertFalse(move_act["queued"])
        self.assertFalse(move_act["enable_faction_movement"])

        # attack_settlement + hold in mid_turn mode
        valid2, rej2 = ex.validate_orders(
            [
                {"type": "attack_settlement", "cqi": 38, "target_region_key": "att_reg_eboracum"},
                {"type": "hold", "cqi": 41},
            ],
            brief,
        )
        self.assertEqual(rej2, [])
        batches2 = ex.build_state_writer_batches(valid2, "mk_fact_scotland", mid_turn=True)
        self.assertEqual(len(batches2), 1)
        self.assertEqual(batches2[0]["turn_phase"], "immediate")
        self.assertEqual(len(batches2[0]["actions"]), 1)
        self.assertEqual(batches2[0]["actions"][0]["type"], "attack")
        self.assertTrue(batches2[0]["actions"][0]["queued"])
        self.assertFalse(batches2[0]["actions"][0]["enable_faction_movement"])

        # attack_army in mid_turn mode
        valid3, rej3 = ex.validate_orders(
            [{"type": "attack_army", "cqi": 38, "target_cqi": 46}],
            brief,
        )
        self.assertEqual(rej3, [])
        batches3 = ex.build_state_writer_batches(valid3, "mk_fact_scotland", mid_turn=True)
        self.assertEqual(len(batches3), 1)
        self.assertEqual(batches3[0]["turn_phase"], "immediate")
        self.assertEqual(batches3[0]["actions"][0]["target_character_cqi"], 46)
        self.assertFalse(batches3[0]["actions"][0]["queued"])
        self.assertFalse(batches3[0]["actions"][0]["enable_faction_movement"])

    def test_watch_turns_dry_run_never_touches_game_or_ai(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cmd_path = Path(td) / "command.json"
            out = wt.watch_turns(
                agent="agy",
                model="gemini-3.8-flash-low",
                thinking="low",
                dry_run=True,
                once=True,
                command_path=cmd_path,
                is_running_fn=lambda: False,
            )
            self.assertEqual(out["status"], "dry_run")
            self.assertEqual(out["max_turns"], 1)
            self.assertEqual(out["planned_hold_command"]["turn_phase"], "FactionTurnStart")
            self.assertFalse(cmd_path.exists())

    def test_watch_turns_multi_turn_rearms_and_executes_mid_turn(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            state_path = td_path / "state.json"
            mem_path = td_path / "mem.json"
            cmd_path = td_path / "command.json"
            res_path = td_path / "result.json"

            state_data = _sample_state()
            state_path.write_text(json.dumps(state_data), encoding="utf-8")

            armed_calls: list[dict] = []
            released_calls: list[dict] = []
            turn_counter = {"n": 4}

            def fake_probe(_timeout):
                return (
                    {
                        "turn_number": turn_counter["n"],
                        "is_player_turn": not armed_calls,
                        "active_phase": "unknown",
                        "active_faction": "mk_fact_scotland" if armed_calls else None,
                        "blocking_ui": [],
                        "pending_battle": {"is_active": False},
                    },
                    {},
                )

            def fake_arm(faction_key, *, min_turn=None, **_kwargs):
                cmd = wt.build_hold_command(faction_key, min_turn=min_turn, command_id=f"hold-{len(armed_calls)+1}")
                armed_calls.append(cmd)
                return cmd, {"command_id": cmd["command_id"], "status": "queued"}

            def fake_wait_hold(cmd_id, **_kwargs):
                cur_t = turn_counter["n"]
                return {
                    "status": "held",
                    "hold_result": {
                        "command_id": cmd_id,
                        "status": "executed",
                        "after": {"turn_number": cur_t, "active_faction": "mk_fact_scotland"},
                    },
                }

            def fake_wait_phase(faction_key, **_kwargs):
                return {
                    "status": "ready",
                    "snapshot": {
                        "turn_number": turn_counter["n"],
                        "is_player_turn": False,
                        "active_faction": faction_key,
                        "active_phase": "FactionAboutToEndTurn",
                        "blocking_ui": [],
                        "pending_battle": {"is_active": False},
                    },
                }

            def fake_refresh():
                s = dict(state_data)
                s["turn"] = turn_counter["n"]
                state_path.write_text(json.dumps(s), encoding="utf-8")

            def fake_submit(batches, **_kwargs):
                return [{"command_id": b["command_id"], "status": "executed", "actions": []} for b in batches]

            def fake_release(faction_key, **kwargs):
                released_calls.append({"faction_key": faction_key, **kwargs})
                turn_counter["n"] += 1
                return {"status": "executed"}

            ai_reply = json.dumps(
                {
                    "thought_summary": "Move William west",
                    "orders": [{"type": "move_army", "cqi": 38, "x": 138, "y": 617, "reason": "advance"}],
                    "memory_update": {"current_goal": "Advance", "turn_note": "Moved William"},
                }
            )
            with (
                mock.patch.object(cfg, "STRATEGIC_PLAN_INTERVAL", 0),
                mock.patch.object(cfg, "STRATEGIC_PLAN_ASYNC", False),
                mock.patch.object(rt, "refresh_live_state", side_effect=fake_refresh),
                mock.patch.object(rt, "submit_batches", side_effect=fake_submit),
                mock.patch.object(pl, "send_agy_message", return_value=ai_reply),
            ):
                out = wt.watch_turns(
                    agent="agy",
                    model="gemini-3.8-flash-low",
                    thinking="low",
                    state_file=state_path,
                    memory_file=mem_path,
                    max_turns=2,
                    command_path=cmd_path,
                    result_path=res_path,
                    is_running_fn=lambda: True,
                    probe_fn=fake_probe,
                    lock_diplomacy_fn=lambda fk, **_kw: {"status": "executed", "actions": [{"message": f"{fk} locked"}]},
                    arm_fn=fake_arm,
                    wait_hold_fn=fake_wait_hold,
                    wait_phase_fn=fake_wait_phase,
                    release_fn=fake_release,
                    sleep_fn=lambda _s: None,
                )

            self.assertEqual(out["status"], "completed")
            self.assertEqual(out["turns_handled"], 2)
            self.assertEqual([c["min_turn"] for c in armed_calls], [4, 5])
            self.assertEqual([t["turn"] for t in out["turns"]], [4, 5])
            self.assertEqual(len(released_calls), 2)
            self.assertTrue(all(r["force_end_turn"] and r["unlock_faction"] and r["unpause_end_turn"] for r in released_calls))
            self.assertTrue(mem_path.is_file())
            saved_mem = mem.load_memory(mem_path, "mk_fact_scotland")
            self.assertEqual(saved_mem["last_turn"], 5)

    def test_watch_turns_unpauses_on_ai_error_and_ctrl_c(self) -> None:
        # Case 1: AI raises invalid JSON / timeout while turn is held -> must unlock + unpause + force_end_turn.
        released_on_err: list[dict] = []
        out_err = wt.watch_turns(
            agent="agy",
            is_running_fn=lambda: True,
            probe_fn=lambda _t: ({"turn_number": 4, "is_player_turn": True, "blocking_ui": [], "pending_battle": {"is_active": False}}, {}),
            lock_diplomacy_fn=lambda *_a, **_kw: {"status": "executed", "actions": [{"message": "locked"}]},
            arm_fn=lambda fk, **kw: (wt.build_hold_command(fk, min_turn=kw.get("min_turn"), command_id="hold-err"), {"status": "queued"}),
            wait_hold_fn=lambda cid, **_kw: {"status": "held", "hold_result": {"command_id": cid, "status": "executed", "after": {"turn_number": 4}}},
            wait_phase_fn=lambda fk, **_kw: {"status": "ready", "snapshot": {"turn_number": 4, "active_faction": fk, "active_phase": "FactionAboutToEndTurn"}},
            run_turn_fn=mock.MagicMock(side_effect=ValueError("AI returned invalid JSON")),
            release_fn=lambda fk, **kw: released_on_err.append({"faction_key": fk, **kw}) or {"status": "executed"},
            sleep_fn=lambda _s: None,
        )
        self.assertEqual(out_err["status"], "error")
        self.assertEqual(len(released_on_err), 1)
        self.assertTrue(released_on_err[0]["unlock_faction"])
        self.assertTrue(released_on_err[0]["unpause_end_turn"])
        self.assertTrue(released_on_err[0]["force_end_turn"])

        # Case 2: Ctrl+C while armed BEFORE Scotland's turn -> must clear_pending without force_end_turn.
        released_on_ctrlc: list[dict] = []
        with tempfile.TemporaryDirectory() as td:
            res_path = Path(td) / "result.json"
            out_ctrlc = wt.watch_turns(
                agent="agy",
                result_path=res_path,
                is_running_fn=lambda: True,
                probe_fn=lambda _t: ({"turn_number": 4, "is_player_turn": True, "blocking_ui": [], "pending_battle": {"is_active": False}}, {}),
                lock_diplomacy_fn=lambda *_a, **_kw: {"status": "executed", "actions": [{"message": "locked"}]},
                arm_fn=lambda fk, **kw: (wt.build_hold_command(fk, min_turn=kw.get("min_turn"), command_id="hold-ctrlc"), {"status": "queued"}),
                wait_hold_fn=mock.MagicMock(side_effect=KeyboardInterrupt()),
                release_fn=lambda fk, **kw: released_on_ctrlc.append({"faction_key": fk, **kw}) or {"status": "executed"},
                sleep_fn=lambda _s: None,
            )
        self.assertEqual(out_ctrlc["status"], "interrupted_by_user")
        self.assertEqual(len(released_on_ctrlc), 1)
        self.assertEqual(released_on_ctrlc[0]["clear_command_id"], "hold-ctrlc")
        self.assertFalse(released_on_ctrlc[0]["force_end_turn"])
        self.assertTrue(released_on_ctrlc[0]["unlock_faction"])
        self.assertTrue(released_on_ctrlc[0]["unpause_end_turn"])

    def test_watch_turns_stops_cleanly_on_game_exit_and_popup(self) -> None:
        # Case 1: Attila exits while waiting
        running = {"flag": True}
        def fake_arm(fk, **kw):
            running["flag"] = False
            return wt.build_hold_command(fk, min_turn=kw.get("min_turn"), command_id="hold-exit"), {"status": "queued"}

        out_exit = wt.watch_turns(
            agent="agy",
            is_running_fn=lambda: running["flag"],
            probe_fn=lambda _t: ({"turn_number": 4, "is_player_turn": True}, {}),
            lock_diplomacy_fn=lambda *_a, **_kw: {"status": "executed", "actions": [{"message": "locked"}]},
            arm_fn=fake_arm,
            release_fn=lambda *_a, **_kw: {"status": "game_exited"},
            sleep_fn=lambda _s: None,
        )
        self.assertEqual(out_exit["status"], "game_exited")

        # Case 2: Blocking popup appears after executing orders (e.g. popup_pre_battle)
        released_popup: list[dict] = []
        probe_calls = {"i": 0}
        def fake_probe_popup(_t):
            probe_calls["i"] += 1
            if probe_calls["i"] == 1:
                return ({"turn_number": 4, "is_player_turn": True, "blocking_ui": [], "pending_battle": {"is_active": False}}, {})
            return ({"turn_number": 4, "is_player_turn": False, "blocking_ui": [{"id": "popup_pre_battle"}], "pending_battle": {"is_active": True}}, {})

        out_popup = wt.watch_turns(
            agent="agy",
            is_running_fn=lambda: True,
            probe_fn=fake_probe_popup,
            lock_diplomacy_fn=lambda *_a, **_kw: {"status": "executed", "actions": [{"message": "locked"}]},
            arm_fn=lambda fk, **kw: (wt.build_hold_command(fk, min_turn=kw.get("min_turn"), command_id="hold-pop"), {"status": "queued"}),
            wait_hold_fn=lambda cid, **_kw: {"status": "held", "hold_result": {"command_id": cid, "status": "executed", "after": {"turn_number": 4}}},
            wait_phase_fn=lambda fk, **_kw: {"status": "ready", "snapshot": {"turn_number": 4, "active_faction": fk, "active_phase": "FactionAboutToEndTurn"}},
            run_turn_fn=lambda **_kw: {"turn": 4, "thought_summary": "Attack York", "valid_orders": [{"type": "attack_settlement", "cqi": 41, "target_region_key": "att_reg_eboracum"}], "rejected_orders": [], "state_writer_acks": [], "memory_saved": True},
            release_fn=lambda fk, **kw: released_popup.append({"faction_key": fk, **kw}) or {"status": "executed"},
            sleep_fn=lambda _s: None,
        )
        self.assertEqual(out_popup["status"], "stopped_on_popup")
        self.assertEqual(out_popup["reason"], "pending_battle_active")
        self.assertEqual(out_popup["turns_handled"], 1)
        self.assertEqual(len(released_popup), 1)
        self.assertTrue(released_popup[0]["force_end_turn"])

    def test_same_turn_build_retry_on_locked_empty_slot(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            state_path = td_path / "state.json"
            mem_path = td_path / "mem.json"
            state = _sample_state()
            state["regions"][0]["slots"].append({
                "name": "att_reg_eildon:2", "type": "secondary", "has_building": False,
            })
            state_path.write_text(json.dumps(state), encoding="utf-8")

            # Pass 1 picks empty slot 1 (which engine rejects as growth-locked).
            # Pass 2 retry must see slot 1 removed and pick castle_2 upgrade at slot 0.
            ai_replies = iter([
                json.dumps({
                    "thought_summary": "Queued industry in slot 1",
                    "orders": [{"type": "construct_building", "region_key": "att_reg_eildon", "slot_index": 1, "building_key": "mk_bld_weskingdoms_industry_1", "reason": "economy"}],
                    "memory_update": {"current_goal": "Grow economy", "turn_note": "Queued industry"},
                }),
                json.dumps({
                    "thought_summary": "Fallback to castle upgrade",
                    "orders": [{"type": "construct_building", "region_key": "att_reg_eildon", "slot_index": 0, "building_key": "mk_bld_weskingdoms_castle_2", "reason": "slot 1 locked"}],
                    "memory_update": {"current_goal": "Grow economy", "turn_note": "Queued both projects"},
                }),
            ])
            seen_prompts: list[str] = []

            def fake_codex(prompt, **_kwargs):
                seen_prompts.append(prompt)
                return next(ai_replies)

            submitted_batches: list[list[dict]] = []

            def fake_submit(batches, **_kwargs):
                submitted_batches.append(batches)
                act = batches[0]["actions"][0]
                if act["slot_index"] == 1:
                    return [{
                        "command_id": batches[0]["command_id"],
                        "status": "error",
                        "actions": [{
                            "type": "construct_building",
                            "ok": False,
                            "message": "engine rejected construction",
                            "after": {"slot": {"region_key": "att_reg_eildon", "slot_index": 1, "slot_name": "att_reg_eildon:1", "has_building": False}},
                        }],
                    }]
                return [{
                    "command_id": batches[0]["command_id"],
                    "status": "executed",
                    "actions": [{
                        "type": "construct_building",
                        "ok": True,
                        "message": "started building=mk_bld_weskingdoms_castle_2",
                        "after": {"slot": {"region_key": "att_reg_eildon", "slot_index": 0, "slot_name": "att_reg_eildon:0", "has_building": True}},
                    }],
                }]

            with (
                mock.patch.object(pl, "send_codex_message", side_effect=fake_codex),
                mock.patch.object(rt, "submit_batches", side_effect=fake_submit),
                mock.patch.object(rt, "_probe_live_recruit_pools", return_value={}),
                mock.patch.object(rt, "_probe_live_sieges", return_value=({}, {})),
                mock.patch.object(rt, "_probe_force_management", return_value=None),
                mock.patch.object(ex.sw_write, "write_command", side_effect=RuntimeError("offline test")),
            ):
                out = rt.run_faction_turn(
                    agent="codex",
                    state_file=state_path,
                    memory_file=mem_path,
                    execute=True,
                    mid_turn=True,
                    strategic_review=False,
                )

            self.assertTrue(out["build_retry_attempted"])
            self.assertEqual(len(seen_prompts), 2)
            self.assertIn("SAME-TURN BUILD RETRY", seen_prompts[1])
            self.assertNotIn('"kind":"new_building"', seen_prompts[1])
            self.assertEqual(len(submitted_batches), 2)
            self.assertEqual(len(out["valid_orders"]), 2)
            self.assertEqual(out["valid_orders"][1]["building_key"], "mk_bld_weskingdoms_castle_2")
            receipt = "Construction results — 1 started, 1 rejected by Attila (affected slots: att_reg_eildon:1)."
            self.assertEqual(out["thought_summary"], f"{receipt} Model plan — Queued industry in slot 1")
            saved_mem = mem.load_memory(mem_path, "mk_fact_scotland")
            self.assertTrue(saved_mem["recent_history"][-1].endswith(f"{receipt} Unverified planner note — Queued industry Later: Queued both projects"))
            self.assertEqual(saved_mem["locked_slots"].get("att_reg_eildon:1"), "mk_bld_weskingdoms_castle_1")

    def _run_two_step_build_turn(self, *, live_refresh: bool) -> tuple[dict, list[str]]:
        """Step 1 builds the castle and sends one bad order; Step 2 orders one legal and one guessed building."""
        state = _sample_state()
        state["is_player_turn"] = False
        state["factions"][0]["treasury"] = 9000
        state["db_buildings"].update({
            "mk_bld_weskingdoms_farm_1": {"chain": "mk_bch_weskingdoms_farm", "level": 1, "create_cost": 900, "create_time": 1},
            "mk_bld_weskingdoms_market_2": {"chain": "mk_bch_weskingdoms_market", "level": 2, "create_cost": 1400, "create_time": 2},
        })
        region = state["regions"][0]
        region["slots"] = [
            region["slots"][0],
            {"name": "att_reg_eildon:1", "type": "secondary", "has_building": True,
             "building": {"key": "mk_bld_weskingdoms_farm_1", "chain": "mk_bch_weskingdoms_farm", "health_pct": 100}},
            {"name": "att_reg_eildon:2", "type": "secondary", "has_building": False},
        ]
        # The engine allows converting the farm to a market, but nothing in the empty slot.
        prepared = {"buildable_by_slot": {
            "att_reg_eildon:0": ["mk_bld_weskingdoms_castle_2"],
            "att_reg_eildon:1": ["mk_bld_weskingdoms_market_2"],
            "att_reg_eildon:2": {},
        }}

        def build(slot: int, key: str) -> dict:
            return {"type": "construct_building", "region_key": "att_reg_eildon", "slot_index": slot, "building_key": key}

        replies = iter([
            {"orders": [build(0, "mk_bld_weskingdoms_castle_2"), build(1, "mk_bld_not_real")]},
            {"orders": [build(1, "mk_bld_weskingdoms_market_2"), build(2, "mk_bld_weskingdoms_industry_1")]},
            {"orders": []},
        ])
        prompts: list[str] = []

        def fake_codex(prompt, **_kwargs):
            prompts.append(prompt)
            return json.dumps(next(replies))

        def fake_submit(batches, **_kwargs):
            return [{
                "command_id": batch["command_id"], "status": "executed",
                "actions": [{
                    "type": act["type"], "ok": True, "message": "started",
                    "after": {"slot": {"region_key": act.get("region_key"), "slot_index": act.get("slot_index"),
                                       "slot_name": act.get("slot_name"), "has_building": True}},
                } for act in batch["actions"]],
            } for batch in batches]

        original_load = rt._load_and_probe_briefing

        def reload_from_disk(*args, **kwargs):
            _, briefing, _ = original_load(*args, **{**kwargs, "refresh_state": False})
            return state, briefing, True

        with tempfile.TemporaryDirectory() as td:
            state_path = Path(td) / "state.json"
            state_path.write_text(json.dumps(state), encoding="utf-8")
            with (
                mock.patch.object(pl, "send_codex_message", side_effect=fake_codex),
                mock.patch.object(rt, "submit_batches", side_effect=fake_submit),
                mock.patch.object(rt, "_load_and_probe_briefing", side_effect=reload_from_disk) as loaded,
                mock.patch.object(rt, "load_or_probe_terrain_map", return_value=None),
                mock.patch.object(ex.sw_write, "write_command", side_effect=RuntimeError("offline test")),
            ):
                out = rt.run_faction_turn(
                    agent="codex", state_file=state_path, memory_file=Path(td) / "mem.json", execute=True,
                    refresh_state=live_refresh, mid_turn=True, strategic_review=False, include_faction_lore=False,
                    prepared_briefing=prepared,
                )
            self.assertEqual(loaded.call_count > 1, live_refresh)
        return out, prompts

    def test_followup_steps_keep_engine_verified_buildings(self) -> None:
        for live_refresh in (False, True):
            with self.subTest(live_refresh=live_refresh):
                out, prompts = self._run_two_step_build_turn(live_refresh=live_refresh)
                built = [o["building_key"] for o in out["valid_orders"] if o["type"] == "construct_building"]
                self.assertEqual(built, ["mk_bld_weskingdoms_castle_2", "mk_bld_weskingdoms_market_2"])
                refused = [r["order"].get("building_key") for r in out["rejected_orders"]]
                self.assertEqual(refused, ["mk_bld_not_real", "mk_bld_weskingdoms_industry_1"])
                # The options sent to the model hold the legal conversion and no guessed building.
                self.assertIn("mk_bld_weskingdoms_market_2", prompts[1])
                self.assertNotIn("mk_bld_weskingdoms_industry_1", prompts[1])

    def test_followup_buildables_drop_only_regions_with_a_dismantled_slot(self) -> None:
        prepared = {
            "buildable_by_slot": {"reg_a:0": ["city_2"], "reg_a:1": ["farm_2"], "reg_b:0": ["city_3"], "reg_b:1": {}},
            "unbuilt_locked_slots": {"reg_a:2": True, "reg_b:2": True},
            "finance": {"income": 1},
        }
        self.assertEqual(rt._followup_buildables(None), {})
        self.assertEqual(rt._followup_buildables({"finance": {"income": 1}}), {})
        self.assertEqual(rt._followup_buildables(prepared), {
            "buildable_by_slot": prepared["buildable_by_slot"],
            "unbuilt_locked_slots": prepared["unbuilt_locked_slots"],
        })
        self.assertEqual(rt._followup_buildables(prepared, [("reg_a", 1)]), {
            "buildable_by_slot": {"reg_b:0": ["city_3"], "reg_b:1": {}},
            "unbuilt_locked_slots": {"reg_b:2": True},
        })

    def test_watch_turns_locks_diplomacy_and_monitors_cai_spending(self) -> None:
        lock_calls: list[str] = []
        out = wt.watch_turns(
            agent="agy",
            once=True,
            is_running_fn=lambda: True,
            probe_fn=lambda _t: ({"turn_number": 4, "is_player_turn": True, "blocking_ui": [], "pending_battle": {"is_active": False}}, {}),
            lock_diplomacy_fn=lambda fk, **_kw: lock_calls.append(fk) or {"status": "executed", "actions": [{"message": "ok"}]},
            arm_fn=lambda fk, **kw: (wt.build_hold_command(fk, min_turn=kw.get("min_turn"), command_id="hold-1"), {"status": "queued"}),
            wait_hold_fn=lambda cid, **_kw: {
                "status": "held",
                "hold_result": {"command_id": cid, "status": "executed", "after": {"turn_number": 4, "faction": {"treasury": 7361}}},
            },
            wait_phase_fn=lambda fk, **_kw: {"status": "ready", "snapshot": {"turn_number": 4, "active_faction": fk, "active_phase": "FactionAboutToEndTurn"}},
            run_turn_fn=lambda **_kw: {"turn": 4, "treasury_before": 6161, "thought_summary": "Hold", "valid_orders": [], "rejected_orders": [], "state_writer_acks": [], "memory_saved": True},
            release_fn=lambda *_a, **_kw: {"status": "executed"},
            sleep_fn=lambda _s: None,
        )
        self.assertEqual(lock_calls, ["mk_fact_scotland"])
        self.assertEqual(out["turns"][0]["native_cai_treasury"], {"turn_start": 7361, "after_cai": 6161, "spent": 1200, "delta": -1200})


class TestDiplomacyExtensions(unittest.TestCase):
    def test_peaceful_observer_cannot_be_attacked(self) -> None:
        observer = "att_fact_axum"
        brief = {
            "our_faction": {"key": "att_fact_himyar", "armies": [{"cqi": 176, "can_move": True}]},
            "notable_factions": [{
                "key": observer, "nearby_regions": [{"key": "adulis", "owner": observer}],
                "nearby_armies": [{"cqi": 163}],
            }],
        }
        declaration = {"type": "declare_war", "target_faction_key": observer}
        with mock.patch.object(cfg, "PEACEFUL_OBSERVER_FACTION", observer):
            valid, rejected = ex.validate_orders([declaration], brief)
            self.assertEqual(valid, [])
            self.assertIn("campaign rules", rejected[0]["reason"])
            brief["our_faction"]["at_war_with"] = [observer]
            for attack in (
                {"type": "attack_settlement", "cqi": 176, "target_region_key": "adulis"},
                {"type": "attack_army", "cqi": 176, "target_cqi": 163},
            ):
                valid, rejected = ex.validate_orders([attack], brief)
                self.assertEqual(valid, [])
                self.assertIn("campaign rules", rejected[0]["reason"])
        brief["our_faction"]["at_war_with"] = []
        self.assertEqual(ex.validate_orders([declaration], brief)[0][0]["type"], "declare_war")

    def test_briefing_exports_treaties_and_incoming_offers(self) -> None:
        st = _sample_state()
        # Give France (far from Scotland so only relevant via treaty/offer!) a NAP with Scotland.
        st["factions"][0]["non_aggression_pacts_with"] = ["mk_fact_france"]
        st["factions"][0]["defensive_allies_with"] = ["mk_fact_england"]
        st["factions"].append({
            "key": "mk_fact_france",
            "name": "Kingdom of France",
            "regions": [],
            "characters": [],
            "forces": [],
        })
        offers = [{"proposer": "mk_fact_france", "recipient": "mk_fact_scotland", "actions": "trade_agreement"}]
        b = br.build_briefing(st, "mk_fact_scotland", incoming_offers=offers)
        self.assertEqual(b["our_faction"]["non_aggression_pacts_with"], ["mk_fact_france"])
        self.assertEqual(b["our_faction"]["defensive_allies_with"], ["mk_fact_england"])
        self.assertEqual(b["incoming_offers"], offers)
        by_key = {f["key"]: f for f in b["notable_factions"]}
        self.assertIn("mk_fact_france", by_key)
        self.assertEqual(by_key["mk_fact_france"]["relation"], "non_aggression")
        self.assertEqual(by_key["mk_fact_france"]["treaties_with_us"], ["non_aggression_pact"])
        self.assertIn("defensive_alliance", by_key["mk_fact_england"]["treaties_with_us"])

    def test_same_turn_break_treaty_declare_war_and_attack_validates_in_order(self) -> None:
        st = _sample_state()
        st["factions"].append({
            "key": "mk_fact_france",
            "name": "Kingdom of France",
            "regions": ["att_reg_brit_york_neutral"],
            "characters": [],
            "forces": [],
        })
        st["regions"].append({
            "key": "att_reg_brit_york_neutral",
            "name": "Calais",
            "owner": "mk_fact_france",
            "x": 145,
            "y": 605,
            "slots": [],
            "adjacent": ["att_reg_caledonia_eboracum"],
        })
        st["factions"][0]["non_aggression_pacts_with"] = ["mk_fact_france"]
        b = br.build_briefing(st, "mk_fact_scotland")
        orders = [
            {"type": "attack_settlement", "cqi": 38, "target_region_key": "att_reg_brit_york_neutral"},
            {"type": "declare_war", "target_faction_key": "mk_fact_france"},
            {"type": "break_treaty", "target_faction_key": "mk_fact_france", "treaty": "non_aggression_pact"},
        ]
        valid, rejected = ex.validate_orders(orders, b)
        self.assertEqual(rejected, [])
        self.assertEqual([o["type"] for o in valid], ["break_treaty", "declare_war", "attack_settlement"])

    def test_validate_and_translate_propose_deal_and_break_treaty(self) -> None:
        st = _sample_state()
        st["factions"].append({
            "key": "mk_fact_france",
            "name": "Kingdom of France",
            "regions": [],
            "characters": [],
            "forces": [],
        })
        st["factions"][0]["non_aggression_pacts_with"] = ["mk_fact_france"]
        st["factions"][0]["verified_trade_partners"] = ["mk_fact_france"]
        b = br.build_briefing(st, "mk_fact_scotland")
        # Treasury is 3500; France is neutral with NAP; England is at war.
        orders = [
            {"type": "propose_deal", "target_faction_key": "mk_fact_france", "actions": ["trade", "defensive_alliance"], "offer_gold": 500, "reason": "ally france"},
            {"type": "propose_deal", "target_faction_key": "mk_fact_abbasids", "actions": ["nap"], "offer_gold": 4000, "reason": "too expensive"},
            {"type": "propose_deal", "target_faction_key": "mk_fact_england", "actions": ["nap"], "reason": "at war without peace"},
            {"type": "propose_deal", "target_faction_key": "mk_fact_england", "actions": ["peace", "nap"], "demand_gold": 300, "reason": "peace with nap"},
            {"type": "break_treaty", "target_faction_key": "mk_fact_france", "treaty": "non_aggression_pact", "reason": "dup target"},
        ]
        valid, rejected = ex.validate_orders(orders, b)
        # First France deal succeeds (500g <= 3500, leaving 3000); second Abbasid rejected (4000 > 3000);
        # England NAP without peace rejected; England peace+NAP accepted; second France rejected (dup target).
        self.assertEqual(len(valid), 2)
        self.assertEqual(len(rejected), 3)
        self.assertEqual(valid[0]["actions"], ["trade_agreement", "defensive_alliance"])
        self.assertEqual(valid[0]["offer_gold"], 500)
        self.assertEqual(valid[1]["actions"], ["peace", "non_aggression_pact"])
        self.assertEqual(valid[1]["demand_gold"], 300)

        batches = ex.build_state_writer_batches(valid, "mk_fact_scotland", mid_turn=True)
        # Multiple propose_deal orders are serialized into separate immediate batches (AI targets before human).
        self.assertEqual(len(batches), 2)
        self.assertEqual(batches[0]["actions"][0]["type"], "propose_deal")
        self.assertEqual(batches[0]["actions"][0]["target_faction_key"], "mk_fact_france")
        self.assertEqual(batches[0]["actions"][0]["actions"], "trade_agreement,defensive_alliance")
        self.assertEqual(batches[0]["actions"][0]["offer_gold"], 500)
        self.assertEqual(batches[1]["actions"][0]["target_faction_key"], "mk_fact_england")
        self.assertEqual(batches[1]["actions"][0]["demand_gold"], 300)

        # Verify submit_batches staggers consecutive deals and retries active-world-negotiation locks
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            cmd_path = td_path / "command.json"
            res_path = td_path / "result.json"
            seen_targets: list[tuple[str, str]] = []
            sleeps: list[float] = []
            call_num = 0

            def fake_write_deal(cmd, path):
                nonlocal call_num
                call_num += 1
                tgt = cmd["actions"][0]["target_faction_key"]
                seen_targets.append((cmd["command_id"], tgt))
                if tgt == "mk_fact_england" and call_num == 2:
                    msg = "another negotiation is already active in world"
                    ok = False
                else:
                    msg = "ai_evaluated outcome=1 accepted=true"
                    ok = True
                res_path.write_text(
                    json.dumps(
                        {
                            "command_id": cmd["command_id"],
                            "status": "executed" if ok else "error",
                            "actions": [{"type": "propose_deal", "ok": ok, "message": msg}],
                        }
                    ),
                    encoding="utf-8",
                )

            with mock.patch.object(ex.sw_write, "write_command", side_effect=fake_write_deal):
                deal_acks = ex.submit_batches(
                    batches,
                    command_path=cmd_path,
                    result_path=res_path,
                    deal_wait_s=0.6,
                    sleep_fn=sleeps.append,
                )
            self.assertEqual([t for _, t in seen_targets], ["mk_fact_france", "mk_fact_england", "mk_fact_england"])
            self.assertEqual(sleeps, [0.6, 0.8])
            self.assertTrue(deal_acks[1]["actions"][0]["ok"])

        # Break treaty batch check independently
        bv, brj = ex.validate_orders(
            [{"type": "break_treaty", "target_faction_key": "mk_fact_france", "treaty": "non_aggression_pact"}],
            b,
        )
        self.assertEqual(len(bv), 1)
        self.assertEqual(len(brj), 0)
        bb = ex.build_state_writer_batches(bv, "mk_fact_scotland", mid_turn=True)
        self.assertEqual(bb[0]["actions"][0]["type"], "force_break_non_aggression_pact")

        # Already-active treaties in treaties_with_us / trading_with should be stripped or rejected (#11)
        rv_dup, rr_dup = ex.validate_orders(
            [
                {"type": "propose_deal", "target_faction_key": "mk_fact_france", "actions": ["non_aggression_pact"]},
                {"type": "propose_deal", "target_faction_key": "mk_fact_england", "actions": ["peace", "defensive_alliance"]},
            ],
            b,
        )
        # Set france deal to include NAP + trade so NAP is stripped while trade remains; solo NAP rejected:
        rv_strip, rr_strip = ex.validate_orders(
            [{"type": "propose_deal", "target_faction_key": "mk_fact_france", "actions": ["non_aggression_pact", "trade_agreement"]}],
            b,
        )
        self.assertEqual(len(rv_dup), 1)
        self.assertEqual(len(rr_dup), 1)
        self.assertIn("already active", rr_dup[0]["reason"])
        self.assertEqual(len(rv_strip), 1)
        self.assertEqual(len(rr_strip), 0)
        self.assertEqual(rv_strip[0]["actions"], ["trade_agreement"])

    def test_lock_faction_diplomacy_and_human_rpc_handler(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            cmd_path = td_path / "command.json"
            res_path = td_path / "result.json"
            state_path = td_path / "state.json"
            mem_path = td_path / "mem.json"
            prompt_path = td_path / "prompt.txt"
            state_path.write_text(json.dumps(_sample_state()), encoding="utf-8")
            prompt_path.write_text("You lead Scotland.", encoding="utf-8")

            # Verify lock_faction_diplomacy allows accept=True and installs hook in one batch
            seen_cmds: list[dict] = []
            def fake_write(cmd, path):
                seen_cmds.append(cmd)
                (td_path / "result.json").write_text(
                    json.dumps({"command_id": cmd["command_id"], "status": "executed", "actions": [{"ok": True, "message": "ok"}]}),
                    encoding="utf-8",
                )
            with mock.patch.object(wt.sw_write, "write_command", side_effect=fake_write):
                wt.lock_faction_diplomacy("mk_fact_scotland", command_path=cmd_path, result_path=res_path)
            self.assertEqual(seen_cmds[0]["actions"][0]["type"], "force_diplomacy")
            self.assertFalse(seen_cmds[0]["actions"][0]["can_offer"])
            self.assertTrue(seen_cmds[0]["actions"][0]["can_accept"])
            self.assertEqual(seen_cmds[0]["actions"][1]["type"], "enable_diplomacy_hook")

            # Verify handle_pending_diplomacy_request calls LLM & writes diplomacy_response.json
            req_path = td_path / "diplomacy_request.json"
            req_path.write_text(json.dumps({
                "request_id": "dip-99-1",
                "proposer": "mk_fact_england",
                "recipient": "mk_fact_scotland",
                "actions": "peace,trade_agreement",
            }), encoding="utf-8")

            with mock.patch.object(pl, "send_codex_message", return_value=json.dumps({
                "accept": True,
                "reason": "Acceptable peace and trade terms.",
                "memory_note": "Signed peace with England",
            })):
                out = wt.handle_pending_diplomacy_request(
                    agent="codex",
                    faction_key="mk_fact_scotland",
                    player_faction_key="mk_fact_england",
                    prompt_file=prompt_path,
                    memory_file=mem_path,
                    state_file=state_path,
                    rpc_dir=td_path,
                )
            self.assertIsNotNone(out)
            self.assertTrue(out["accept"])
            resp = json.loads((td_path / "diplomacy_response.json").read_text(encoding="utf-8"))
            self.assertEqual(resp["request_id"], "dip-99-1")
            self.assertTrue(resp["accept"])

    def test_watch_turns_forwards_popped_incoming_offers(self) -> None:
        forwarded: list[dict] = []
        offers = [{"proposer": "mk_fact_france", "recipient": "mk_fact_scotland", "actions": "non_aggression_pact"}]
        wt.watch_turns(
            agent="agy",
            once=True,
            is_running_fn=lambda: True,
            probe_fn=lambda _t: ({"turn_number": 4, "is_player_turn": True, "blocking_ui": [], "pending_battle": {"is_active": False}}, {}),
            lock_diplomacy_fn=lambda *_a, **_kw: {"status": "executed", "actions": [{"message": "ok"}]},
            arm_fn=lambda fk, **kw: (wt.build_hold_command(fk, min_turn=kw.get("min_turn"), command_id="hold-inc"), {"status": "queued"}),
            wait_hold_fn=lambda cid, **_kw: {"status": "held", "hold_result": {"command_id": cid, "status": "executed", "after": {"turn_number": 4}}},
            wait_phase_fn=lambda fk, **_kw: {"status": "ready", "snapshot": {"turn_number": 4, "active_faction": fk, "active_phase": "FactionAboutToEndTurn"}},
            pop_offers_fn=lambda *_a, **_kw: offers,
            run_turn_fn=lambda **kw: forwarded.append(kw) or {"turn": 4, "thought_summary": "Handle offers", "valid_orders": [], "rejected_orders": [], "state_writer_acks": [], "memory_saved": True},
            release_fn=lambda *_a, **_kw: {"status": "executed"},
            sleep_fn=lambda _s: None,
        )
        self.assertEqual(len(forwarded), 1)
        self.assertEqual(forwarded[0].get("incoming_offers"), offers)

    def test_watch_turns_auto_battle_clears_post_order_assault_popup(self) -> None:
        probe_snaps = [
            ({"turn_number": 5, "is_player_turn": True, "blocking_ui": [], "pending_battle": {"is_active": False}}, {}),
            ({"turn_number": 5, "is_player_turn": False, "blocking_ui": [{"id": "popup_pre_battle"}], "pending_battle": {"is_active": True}}, {}),
            ({"turn_number": 5, "is_player_turn": False, "blocking_ui": [], "pending_battle": {"is_active": False}}, {}),
        ]
        battle_calls: list[str] = []
        with mock.patch.object(
            wt.et_mod,
            "respond_battle_popup",
            side_effect=lambda choice="autoresolve", **_kw: battle_calls.append(choice) or {"status": "executed"},
        ):
            out = wt.watch_turns(
                agent="agy",
                once=True,
                auto_battle="autoresolve",
                is_running_fn=lambda: True,
                probe_fn=lambda _t: probe_snaps.pop(0),
                lock_diplomacy_fn=lambda *_a, **_kw: {"status": "executed", "actions": [{"message": "ok"}]},
                arm_fn=lambda fk, **kw: (wt.build_hold_command(fk, min_turn=kw.get("min_turn"), command_id="hold-siege"), {"status": "queued"}),
                wait_hold_fn=lambda cid, **_kw: {"status": "held", "hold_result": {"command_id": cid, "status": "executed", "after": {"turn_number": 5}}},
                wait_phase_fn=lambda fk, **_kw: {"status": "ready", "snapshot": {"turn_number": 5, "active_faction": fk, "active_phase": "FactionAboutToEndTurn"}},
                pop_offers_fn=lambda *_a, **_kw: [],
                run_turn_fn=lambda **_kw: {"turn": 5, "thought_summary": "Assault York", "valid_orders": [{"type": "attack_settlement"}], "rejected_orders": [], "state_writer_acks": [], "memory_saved": True},
                release_fn=lambda *_a, **_kw: {"status": "executed"},
                sleep_fn=lambda _s: None,
            )
        self.assertEqual(out["status"], "completed")
        self.assertEqual(battle_calls, ["autoresolve"])
        self.assertIsNone(out["turns"][0]["popup_after_orders"])

    def test_watch_turns_wait_hold_clears_intermediate_ai_popups(self) -> None:
        battle_calls: list[str] = []
        diplo_calls: list[str] = []
        probe_queue = [
            {"turn_number": 4, "is_player_turn": True, "blocking_ui": [], "pending_battle": {"is_active": False}},
            {"turn_number": 5, "is_player_turn": False, "blocking_ui": [{"id": "ally_attacked"}], "pending_battle": {"is_active": False}},
            {"turn_number": 5, "is_player_turn": False, "blocking_ui": [{"id": "popup_pre_battle"}], "pending_battle": {"is_active": True}},
            {"turn_number": 5, "is_player_turn": False, "blocking_ui": [], "pending_battle": {"is_active": False}},
            {"turn_number": 5, "is_player_turn": False, "blocking_ui": [], "pending_battle": {"is_active": False}},
        ]
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            cmd_path = td_path / "command.json"
            res_path = td_path / "result.json"

            def fake_probe(_t: float) -> tuple[dict[str, object], dict[str, object]]:
                if len(probe_queue) > 1:
                    return probe_queue.pop(0), {}
                return probe_queue[0], {}

            def fake_respond_battle(choice: str = "autoresolve", **_kw: object) -> dict[str, object]:
                battle_calls.append(choice)
                # Simulate Wales's battle completing and Scotland's hold now triggering
                hold_cid = state["armed_cid"]
                res_path.write_text(
                    json.dumps(
                        {
                            "command_id": hold_cid,
                            "status": "executed",
                            "after": {"turn_number": 5, "faction": {"treasury": 7000}},
                        }
                    ),
                    encoding="utf-8",
                )
                return {"status": "executed"}

            state = {"armed_cid": ""}

            def fake_arm(fk: str, **kw: object) -> tuple[dict[str, object], dict[str, object]]:
                cmd = wt.build_hold_command(fk, min_turn=kw.get("min_turn"), command_id="hold-ai-mid")
                state["armed_cid"] = cmd["command_id"]
                return cmd, {"status": "queued"}

            with mock.patch.object(wt.et_mod, "respond_battle_popup", side_effect=fake_respond_battle):
                out = wt.watch_turns(
                    agent="agy",
                    once=True,
                    auto_diplomacy="decline",
                    auto_battle="autoresolve",
                    poll_interval_s=0.0,
                    command_path=cmd_path,
                    result_path=res_path,
                    is_running_fn=lambda: True,
                    probe_fn=fake_probe,
                    lock_diplomacy_fn=lambda *_a, **_kw: {"status": "executed", "actions": [{"message": "ok"}]},
                    arm_fn=fake_arm,
                    respond_diplomacy_fn=lambda choice="decline", **_kw: diplo_calls.append(choice) or {"status": "executed"},
                    wait_phase_fn=lambda fk, **_kw: {"status": "ready", "snapshot": {"turn_number": 5, "active_faction": fk, "active_phase": "FactionAboutToEndTurn"}},
                    pop_offers_fn=lambda *_a, **_kw: [],
                    run_turn_fn=lambda **_kw: {"turn": 5, "thought_summary": "Strike field army", "valid_orders": [], "rejected_orders": [], "state_writer_acks": [], "memory_saved": True},
                    release_fn=lambda *_a, **_kw: {"status": "executed"},
                    sleep_fn=lambda _s: None,
                )
        self.assertEqual(out["status"], "completed")
        self.assertEqual(diplo_calls, ["decline"])
        self.assertEqual(battle_calls, ["autoresolve"])


class TestNavalAndForceManagement(unittest.TestCase):
    def test_naval_sea_briefing_and_executor_gating(self) -> None:
        state = _sample_state()
        # Put army 41 out at sea (embarked land army) and give Scotland a docked navy 49 + coastal port target.
        for ch in state["factions"][0]["characters"]:
            if ch["cqi"] == 41:
                ch["region"] = None
                ch["in_settlement"] = False
                ch["turns_at_sea"] = 1
                ch["movement_percent"] = 0
        state["factions"][0]["characters"].append(
            {
                "cqi": 49, "forename": "Hamish", "surname": "Admiral",
                "is_general": False, "is_admiral": True, "is_colonel": False,
                "x": 118, "y": 632, "region": "att_reg_eildon",
                "in_settlement": False, "in_port": True, "is_besieging": False, "is_blockading": False,
                "movement_percent": 0,
            }
        )
        state["factions"][0]["forces"].append(
            {
                "force_cqi": 19, "general_cqi": 49, "is_army": False, "is_navy": True, "is_garrison": False,
                "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "upkeep": 200,
                "units": [{"index": 0, "cqi": 490, "key": "mk_sco_ship", "class": "nav_gal", "strength_pct": 100.0, "force_commander_cqi": 49}],
            }
        )
        state["regions"].append(
            {
                "key": "att_reg_eblana", "name": "Dublin", "owner": "mk_fact_england",
                "x": 106, "y": 608, "public_order": 0, "under_siege": False, "garrison_navy_cqi": 990,
                "slots": [{"type": "primary", "has_building": True, "building": {"key": "mk_bld_city_walled_1", "chain": "c"}}, {"type": "port", "has_building": True, "building": {"key": "port_1", "chain": "p"}}],
                "adjacent": [],
            }
        )
        state["factions"][1]["regions"].append("att_reg_eblana")
        state["factions"][1]["forces"].append(
            {
                "force_cqi": 990,
                "is_navy": True,
                "is_garrison": True,
                "units": [{"key": "mk_eng_ship", "class": "nav_gal", "strength_pct": 50.0}],
            }
        )
        pools = {41: [{"key": "mk_sco_t1_highlanders", "cost": 400, "flags": 0}], 49: [{"key": "mk_sco_ship", "cost": 500, "flags": 0}]}
        brief = br.build_briefing(state, "mk_fact_scotland", recruit_pools_by_cqi=pools)
        armies = {a["cqi"]: a for a in brief["our_faction"]["armies"]}
        self.assertTrue(armies[41]["is_at_sea"])
        self.assertEqual(armies[41]["recruit_options"], [])
        self.assertTrue(armies[49]["is_navy"])
        self.assertTrue(armies[49]["in_port"])
        self.assertEqual(armies[49]["recruit_options"][0]["unit_key"], "mk_sco_ship")
        eng = next(f for f in brief["notable_factions"] if f["key"] == "mk_fact_england")
        eblana = next(r for r in eng["nearby_regions"] if r["key"] == "att_reg_eblana")
        self.assertTrue(eblana["has_port"])
        self.assertTrue(eblana["has_naval_garrison"])
        self.assertEqual(
            eblana["naval_assault_odds"],
            {"best_cqi": 49, "defender": "naval_garrison", "defender_power": 200, "solo_ratio": 2.0},
        )
        self.assertNotEqual(eblana["assault_odds"]["best_cqi"], 49)
        self.assertIn("cqi49:2.0x vs naval_garrison", json.dumps(pl._compact_notable_factions_for_prompt([eng])))
        york = next(r for r in eng["nearby_regions"] if r["key"] == "att_reg_eboracum")
        self.assertNotIn("naval_assault_odds", york)

        # The fleet can attack the port. The land army can attack either settlement.
        orders = [
            {"type": "set_stance", "cqi": 41, "stance": "SET_CAMP"},
            {"type": "attack_army", "cqi": 49, "target_cqi": 46},
            {"type": "attack_settlement", "cqi": 49, "target_region_key": "att_reg_eboracum"},
            {"type": "attack_settlement", "cqi": 49, "target_region_key": "att_reg_eblana"},
        ]
        valid, rejected = ex.validate_orders(orders, brief)
        self.assertEqual(len(rejected), 3)
        self.assertTrue(any("without a port" in item["reason"] for item in rejected))
        self.assertEqual(len(valid), 1)
        self.assertEqual(valid[0]["siege_action"], "initiate_naval")
        self.assertTrue(valid[0]["prefer_naval_garrison"])
        batches = ex.build_state_writer_batches(valid, "mk_fact_scotland", mid_turn=True)
        self.assertTrue(batches[0]["actions"][0]["prefer_naval_garrison"])
        for region_key in ("att_reg_eblana", "att_reg_eboracum"):
            land_valid, land_rejected = ex.validate_orders(
                [{"type": "attack_settlement", "cqi": 38, "target_region_key": region_key}], brief,
            )
            self.assertFalse(land_rejected)
            self.assertFalse(land_valid[0]["prefer_naval_garrison"])
        state["factions"][1]["forces"].pop()
        no_roster = br.build_briefing(state, "mk_fact_scotland")
        eng = next(f for f in no_roster["notable_factions"] if f["key"] == "mk_fact_england")
        eblana = next(r for r in eng["nearby_regions"] if r["key"] == "att_reg_eblana")
        self.assertNotIn("solo_ratio", eblana["naval_assault_odds"])

    def test_force_and_roster_management_validation_and_batches(self) -> None:
        state = _sample_state()
        for f in state["factions"][0]["forces"]:
            f["units"] = [
                {"index": 0, "cqi": f["force_cqi"] * 100 + 0, "key": "mk_sco_t1_king", "class": "com", "strength_pct": 100.0, "force_commander_cqi": f["general_cqi"], "unit_commander_cqi": f["general_cqi"]},
                {"index": 1, "cqi": f["force_cqi"] * 100 + 1, "key": "mk_sco_t1_highlanders", "class": "inf_mel", "strength_pct": 40.0, "force_commander_cqi": f["general_cqi"]},
                {"index": 2, "cqi": f["force_cqi"] * 100 + 2, "key": "mk_sco_t1_highlanders", "class": "inf_mel", "strength_pct": 45.0, "force_commander_cqi": f["general_cqi"]},
                {"index": 3, "cqi": f["force_cqi"] * 100 + 3, "key": "mk_sco_t1_pikemen", "class": "inf_pik", "strength_pct": 80.0, "force_commander_cqi": f["general_cqi"]},
            ]
        # Place army 41 adjacent to army 38 for transfer test
        by_cqi = {ch["cqi"]: ch for ch in state["factions"][0]["characters"] if "cqi" in ch}
        if 38 in by_cqi and 41 in by_cqi:
            by_cqi[41]["x"], by_cqi[41]["y"] = int(by_cqi[38]["x"]) + 1, int(by_cqi[38]["y"])
        fm = {
            "army_count": 2, "army_cap": 4, "can_raise_army": True, "treasury": 5000,
            "candidates": [{"index": 0, "character_cqi": 0, "cost": 500, "flags": 0, "affordable": True}],
        }
        brief = br.build_briefing(state, "mk_fact_scotland", force_management=fm)
        self.assertEqual(brief["our_faction"]["force_management"]["army_cap"], 4)
        self.assertTrue(brief["our_faction"]["armies"][0]["units"][0]["cmd"])

        orders = [
            {"type": "raise_army", "region_key": "att_reg_eildon"},
            {"type": "appoint_general", "cqi": 38, "candidate_index": 0},
            {"type": "disband_unit", "cqi": 41, "unit_indices": [0]},  # invalid: commander
            {"type": "transfer_units", "cqi": 41, "target_cqi": 38, "unit_indices": [1]},
        ]
        valid, rejected = ex.validate_orders(orders, brief)
        self.assertEqual(len(rejected), 1)
        self.assertIn("commander", rejected[0]["reason"])
        self.assertEqual([o["type"] for o in valid], ["raise_army", "appoint_general", "transfer_units"])

        batches = ex.build_state_writer_batches(valid, "mk_fact_scotland", mid_turn=True)
        self.assertEqual(len(batches), 1)
        self.assertEqual([a["type"] for a in batches[0]["actions"]], ["raise_army", "appoint_general", "transfer_units"])
        self.assertEqual(batches[0]["actions"][0]["candidate_index"], 0)
        self.assertEqual(batches[0]["actions"][2]["target_character_cqi"], 38)

        valid_m, rej_m = ex.validate_orders(
            [{"type": "merge_units", "cqi": 41, "unit_indices": [1, 2]}],
            brief,
        )
        self.assertEqual(rej_m, [])
        self.assertEqual(ex.build_state_writer_batches(valid_m, "mk_fact_scotland", mid_turn=True)[0]["actions"][0]["type"], "merge_units")

    def test_briefing_trimming_config_history_and_debug_reasons(self) -> None:
        self.assertEqual(cfg.MAX_HISTORY, 10)
        self.assertFalse(cfg.DEBUG_ORDER_REASONS)
        self.assertTrue(cfg.default_prompt_path().is_file())

        st = _sample_state()
        st["db_units"] = {
            "mk_sco_t1_king": {"recruitment_cost": 1400, "num_men": 80},
            "mk_sco_t2_pikemen": {"recruitment_cost": 600, "num_men": 160},
            "mk_eng_t1_king": {"recruitment_cost": 1400, "num_men": 80},
            "mk_eng_t1_billmen": {"recruitment_cost": 300, "num_men": 160},
        }
        st["factions"][0]["forces"][0]["units"] = [
            {"key": "mk_sco_t1_king", "category": "cavalry", "class": "com", "strength_pct": 100.0},
            {"key": "mk_sco_t2_pikemen", "category": "inf_melee", "class": "inf_pik", "strength_pct": 50.0},
        ]
        st["factions"][1]["trading_with"] = ["mk_fact_france", "mk_fact_scotland"]
        st["factions"][1]["forces"][0]["units"] = [
            {"key": "mk_eng_t1_king", "category": "cavalry", "class": "com", "strength_pct": 100.0},
            {"key": "mk_eng_t1_billmen", "category": "inf_melee", "class": "inf_mel", "strength_pct": 100.0},
        ]
        st["recent_events"] = [
            {"event": "GovernorshipTaxRateChanged", "faction": "mk_fact_scotland", "turn": 4},
            {"event": "ResearchStarted", "faction": "mk_fact_england", "turn": 4},
            {"event": "BuildingCompleted", "faction": "mk_fact_abbasids", "turn": 4},
            {"event": "FactionLeaderDeclaresWar", "faction": "mk_fact_abbasids", "other_faction": "mk_fact_sas", "turn": 4},
            {"event": "FactionLeaderDeclaresWar", "faction": "mk_fact_england", "other_faction": "mk_fact_scotland", "turn": 4},
        ]
        brief = br.build_briefing(st, "mk_fact_scotland")
        # Built slots kept, empty slots omitted; healthy slots omit health_pct
        eildon = brief["our_faction"]["regions"][0]
        self.assertEqual(len(eildon["slots"]), 1)
        self.assertTrue(eildon["slots"][0]["has_building"])
        self.assertNotIn("health_pct", eildon["slots"][0])
        self.assertNotIn("note", eildon["build_options"][0])

        # Army quality metrics (tier_summary, army_value, avg_unit_cost, men) present on own & nearby armies
        army38 = next(a for a in brief["our_faction"]["armies"] if a["cqi"] == 38)
        self.assertEqual(army38["tier_summary"], {"t1": 1, "t2": 1})
        self.assertEqual(army38["army_value"], 1700)
        self.assertEqual(army38["avg_unit_cost"], 1000)
        self.assertEqual(army38["men"], 160)
        self.assertNotIn("composition", army38)
        for falsy_key in ("is_navy", "is_at_sea", "in_port", "is_blockading", "is_besieging", "besieging_region_key"):
            self.assertNotIn(falsy_key, army38)
        eng = next(f for f in brief["notable_factions"] if f["key"] == "mk_fact_england")
        self.assertNotIn("trading_with", eng)
        self.assertEqual(eng["nearby_armies"][0]["tier_summary"], {"t1": 2})
        self.assertEqual(eng["nearby_armies"][0]["army_value"], 1700)
        self.assertEqual(eng["nearby_armies"][0]["avg_unit_cost"], 850)
        self.assertEqual(eng["nearby_armies"][0]["men"], 240)
        for r in eng["nearby_regions"]:
            self.assertNotIn("public_order", r)

        # Wider diplomatic ring: power_rank, can_trade, religion diff, no nearby_regions/nearby_armies beyond 65.0
        st_wide = _sample_state()
        st_wide["regions"][0]["slots"].append({"type": "port", "has_building": True, "building": {"key": "port_1", "chain": "p"}})
        st_wide["regions"].append({"key": "att_reg_paris", "name": "Paris", "owner": "mk_fact_france", "x": 118, "y": 510, "public_order": 0, "under_siege": False, "garrison_unit_count": 8, "adjacent": [], "slots": [{"type": "port", "has_building": True, "building": {"key": "port_1", "chain": "p"}}]})
        st_wide["factions"][0]["state_religion"] = "catholic"
        st_wide["factions"][0]["attitudes"]["mk_fact_france"] = 12
        st_wide["factions"][0]["trade_eligibility_status"] = "unknown"
        st_wide["factions"].append({"key": "mk_fact_france", "name": "Kingdom of France", "state_religion": "orthodox", "regions": ["att_reg_paris"], "characters": [], "forces": [], "allied_with": ["mk_fact_wales"], "at_war_with": []})
        b_wide = br.build_briefing(st_wide, "mk_fact_scotland")
        self.assertIn("power_rank", b_wide["our_faction"])
        fr = next(f for f in b_wide["notable_factions"] if f["key"] == "mk_fact_france")
        self.assertEqual(fr["attitude"], 12)
        self.assertEqual(fr["total_regions"], 1)
        self.assertNotIn("can_trade", fr)
        self.assertEqual(b_wide["our_faction"]["verified_trade_partners"], [])
        self.assertEqual(b_wide["our_faction"]["trade_eligibility_status"], "unknown")
        trade_order = {"type": "propose_deal", "target_faction_key": "mk_fact_france",
                       "actions": ["trade_agreement"]}
        valid, rejected = ex.validate_orders([trade_order], b_wide)
        self.assertEqual(valid, [])
        self.assertIn("can_trade=false", rejected[0]["reason"])
        st_wide["factions"][0]["verified_trade_partners"] = ["mk_fact_france"]
        verified = br.build_briefing(st_wide, "mk_fact_scotland")
        fr = next(f for f in verified["notable_factions"] if f["key"] == "mk_fact_france")
        self.assertTrue(fr["can_trade"])
        self.assertEqual(verified["our_faction"]["verified_trade_partners"], ["mk_fact_france"])
        valid, rejected = ex.validate_orders([trade_order], verified)
        self.assertEqual(rejected, [])
        self.assertEqual(valid[0]["actions"], ["trade_agreement"])
        self.assertEqual(fr["religion"], "orthodox")
        self.assertNotIn("nearby_regions", fr)
        self.assertNotIn("nearby_armies", fr)

        # Noise events and distant faction events filtered out
        self.assertEqual(len(brief.get("recent_events") or []), 1)
        self.assertEqual(brief["recent_events"][0]["faction"], "mk_fact_england")

        # Memory defaults to config.MAX_HISTORY (10)
        m = mem.default_memory("mk_fact_scotland")
        for t in range(1, 20):
            m = mem.apply_memory_update(m, {"turn_note": f"step {t}"}, turn=t)
        self.assertEqual(len(m["recent_history"]), 10)
        self.assertEqual(m["recent_history"][0], "Turn 10: step 10")
        # The launcher's per-profile memory limits override config at runtime (late-bound default)
        with mock.patch.object(cfg, "MAX_HISTORY", 3):
            m3 = mem.apply_memory_update(m, {"turn_note": "step 20"}, turn=20)
        self.assertEqual(len(m3["recent_history"]), 3)

        # Prompt omits "reason" by default and includes it when debug_reasons=True
        p_compact = pl.build_turn_prompt("Be bold.", m, brief, debug_reasons=False)
        p_debug = pl.build_turn_prompt("Be bold.", m, brief, debug_reasons=True)
        self.assertNotIn('"reason":"why"', p_compact)
        self.assertIn('"reason": "why"', p_debug)

    def test_long_term_memory_milestones_declined_deals_and_lessons(self) -> None:
        st1 = _sample_state()
        st1["factions"][0]["forces"][0]["units"] = [
            {"key": "mk_sco_t1_pikemen", "strength_pct": 100.0},
            {"key": "mk_sco_t1_pikemen", "strength_pct": 100.0},
            {"key": "mk_sco_t1_pikemen", "strength_pct": 100.0},
        ]
        b1 = br.build_briefing(st1, "mk_fact_scotland")
        m = mem.default_memory("mk_fact_scotland")
        m = mem.record_turn_observations(m, b1, turn=4)
        self.assertEqual(m["milestones"], [])
        self.assertIn("_prev_snapshot", m)
        self.assertNotIn("_prev_snapshot", mem.memory_for_prompt(m))

        # Simulate a declined NAP offer on Turn 4 and a subsequent battered army + city capture on Turn 5
        m = mem.apply_memory_update(
            m,
            {
                "current_goal": "Take York",
                "turn_note": "Offered NAP to England",
                "add_lesson": "Do not attack walled York without siege gear.",
            },
            turn=4,
            deal_outcomes=[
                {
                    "target": "mk_fact_england",
                    "actions": ["non_aggression_pact"],
                    "offer_gold": 1500,
                    "accepted": False,
                    "rejected_by_target": True,
                }
            ],
            snapshot=mem.snapshot_from_briefing(b1),
        )
        self.assertEqual(
            m["declined_deals"]["mk_fact_england:non_aggression_pact"],
            {"last_turn": 4, "max_gold": 1500, "fails": 1},
        )
        self.assertEqual(m["lessons"], ["Do not attack walled York without siege gear."])

        # Turn 5: Scotland captures York, loses William's army (force_cqi 10 vanished), signs NAP
        st2 = _sample_state()
        st2["turn"] = 5
        st2["regions"][1]["owner"] = "mk_fact_scotland"
        st2["factions"][0]["regions"].append("att_reg_eboracum")
        st2["factions"][0]["non_aggression_pacts_with"] = ["mk_fact_england"]
        st2["factions"][0]["forces"] = [f for f in st2["factions"][0]["forces"] if f["force_cqi"] != 10]
        b2 = br.build_briefing(st2, "mk_fact_scotland")
        m = mem.record_turn_observations(m, b2, turn=5, max_milestones=3)
        joined = " | ".join(m["milestones"])
        self.assertIn("T5: Captured York", joined)
        self.assertIn("T5: Lost William", joined)
        self.assertIn("T5: Signed non_aggression_pact with Kingdom of England", joined)
        self.assertNotIn("mk_fact_england:non_aggression_pact", m["declined_deals"])

        # Milestone compression folds oldest entries when exceeding max_milestones
        for k in range(6, 10):
            mem._append_milestone(m["milestones"], f"T{k}: Event {k}", max_milestones=3)
        self.assertEqual(len(m["milestones"]), 3)
        self.assertTrue(m["milestones"][0].startswith("Earlier: "))

        # Exceeding the 240-char "Earlier:" cap drops the oldest folded entries, never newer ones
        long_ms: list[str] = []
        for t in range(1, 15):
            mem._append_milestone(
                long_ms,
                f"T{t}: Captured major fortified provincial settlement number {t}",
                max_milestones=3,
            )
        self.assertEqual(len(long_ms), 3)
        self.assertLessEqual(len(long_ms[0]), 240)
        self.assertTrue(long_ms[0].startswith("Earlier: "))
        self.assertNotIn("T1:", long_ms[0])
        self.assertIn("T12:", long_ms[0])
        self.assertIn("T13:", " | ".join(long_ms))
        self.assertIn("T14:", " | ".join(long_ms))

        # End-to-end run_faction_turn persists declined_deals & lessons cleanly
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            sp = td_path / "state.json"
            mp = td_path / "mem.json"
            sp.write_text(json.dumps(_sample_state()), encoding="utf-8")
            fake_plan = json.dumps({
                "thought_summary": "Propose deal to England",
                "orders": [{"type": "propose_deal", "target_faction_key": "mk_fact_england", "actions": ["peace"], "offer_gold": 800}],
                "memory_update": {
                    "current_goal": "Secure peace",
                    "plan_notes": "Hold borders",
                    "turn_note": "Offered peace with 800g",
                    "lessons": ["Keep reserve gold for peace deals."],
                },
            })
            fake_ack = [{
                "command_id": "cmd-deal-1",
                "status": "error",
                "actions": [{
                    "type": "propose_deal",
                    "ok": False,
                    "message": "ai_evaluated outcome=2 accepted=false actions=peace",
                    "return_value": {"target_faction_key": "mk_fact_england", "actions": "peace", "offer_gold": 800, "accepted": False},
                }],
            }]
            with (
                mock.patch.object(pl, "send_codex_message", return_value=fake_plan),
                mock.patch.object(rt, "submit_batches", return_value=fake_ack),
                mock.patch.object(rt, "_probe_live_recruit_pools", return_value={}),
                mock.patch.object(rt, "_probe_live_sieges", return_value=({}, {})),
                mock.patch.object(rt, "_probe_force_management", return_value=None),
                mock.patch.object(ex.sw_write, "write_command", side_effect=RuntimeError("offline test")),
            ):
                rt.run_faction_turn(agent="codex", state_file=sp, memory_file=mp, execute=True, mid_turn=True, strategic_review=False)
            saved = mem.load_memory(mp, "mk_fact_scotland")
            self.assertEqual(saved["lessons"], ["Keep reserve gold for peace deals."])
            self.assertEqual(saved["declined_deals"]["mk_fact_england:peace"]["max_gold"], 800)
            self.assertIn("_prev_snapshot", saved)

    def test_repair_building_only_exposed_when_damaged_and_validates(self) -> None:
        st = _sample_state()
        b_clean = br.build_briefing(st, "mk_fact_scotland")
        self.assertFalse(pl.has_damaged_buildings(b_clean))
        eildon_clean = b_clean["our_faction"]["regions"][0]
        self.assertNotIn("repair_options", eildon_clean)
        self.assertNotIn("health_pct", eildon_clean["slots"][0])
        clean_prompt = pl.build_turn_prompt("Commander", mem.default_memory("mk_fact_scotland"), b_clean)
        self.assertNotIn("repair_building", clean_prompt)

        # Mark primary slot damaged (55%) -> repair_options + prompt example/rule appear cleanly.
        st["regions"][0]["slots"][0]["building"]["health_pct"] = 55
        b_dmg = br.build_briefing(st, "mk_fact_scotland")
        self.assertTrue(pl.has_damaged_buildings(b_dmg))
        eildon_dmg = b_dmg["our_faction"]["regions"][0]
        self.assertEqual(eildon_dmg["slots"][0]["health_pct"], 55)
        self.assertEqual(
            eildon_dmg["repair_options"],
            [{"slot_index": 0, "building_key": "mk_bld_weskingdoms_castle_1", "health_pct": 55, "estimated_cost": 675}],
        )
        dmg_prompt = pl.build_turn_prompt("Commander", mem.default_memory("mk_fact_scotland"), b_dmg)
        self.assertIn("repair_building", dmg_prompt)
        self.assertIn("repair_options", dmg_prompt)

        valid, rejected = ex.validate_orders(
            [{"type": "repair_building", "region_key": "att_reg_eildon", "slot_index": 0}],
            b_dmg,
        )
        self.assertEqual(len(valid), 1)
        self.assertEqual(rejected, [])
        batches = ex.build_state_writer_batches(valid, "mk_fact_scotland", mid_turn=True)
        self.assertEqual(batches[0]["actions"][0]["type"], "repair_building")

        # Repairs also reserve funds for later construction orders.
        b_dmg["our_faction"]["treasury"] = 1000
        eildon_dmg["build_options"].append({"slot_index": 1, "building_key": "workshop", "cost": 500})
        valid, rejected = ex.validate_orders(
            [
                {"type": "repair_building", "region_key": "att_reg_eildon", "slot_index": 0},
                {"type": "construct_building", "region_key": "att_reg_eildon", "slot_index": 1, "building_key": "workshop"},
            ],
            b_dmg,
        )
        self.assertEqual([order["type"] for order in valid], ["repair_building"])
        self.assertIn("insufficient treasury (325 < 500)", rejected[0]["reason"])

        # Reject healthy slots and settlements under siege
        _, rej_healthy = ex.validate_orders(
            [{"type": "repair_building", "region_key": "att_reg_eildon", "slot_index": 0}],
            b_clean,
        )
        self.assertIn("not damaged", rej_healthy[0]["reason"])
        b_dmg["our_faction"]["regions"][0]["under_siege"] = True
        _, rej_siege = ex.validate_orders(
            [{"type": "repair_building", "region_key": "att_reg_eildon", "slot_index": 0}],
            b_dmg,
        )
        self.assertIn("under siege", rej_siege[0]["reason"])

    def test_bounded_intraturn_loop_deal_counteroffer_and_raise_recruit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            sp = td_path / "state.json"
            mp = td_path / "mem.json"
            st1 = _sample_state()
            st1["regions"][0]["x"] = 125
            st1["regions"][0]["y"] = 630
            sp.write_text(json.dumps(st1), encoding="utf-8")

            seen_prompts: list[str] = []
            step_calls = {"i": 0}

            def fake_codex(prompt, **_kwargs):
                seen_prompts.append(prompt)
                step_calls["i"] += 1
                if step_calls["i"] == 1:
                    return json.dumps({
                        "thought_summary": "Step 1: offer peace 500g and raise army",
                        "orders": [
                            {"type": "propose_deal", "target_faction_key": "mk_fact_england", "actions": ["peace"], "offer_gold": 500},
                            {"type": "raise_army", "region_key": "att_reg_eildon"},
                        ],
                        "memory_update": {"current_goal": "Peace & rebuild", "turn_note": "Tried 500g peace + raised army"},
                    })
                return json.dumps({
                    "thought_summary": "Step 2: raise gold counter-offer and recruit into new army",
                    "orders": [
                        {"type": "propose_deal", "target_faction_key": "mk_fact_england", "actions": ["peace"], "offer_gold": 1200},
                        {"type": "recruit_unit", "cqi": 99, "unit_key": "mk_sco_t1_highlanders"},
                    ],
                    "memory_update": {"current_goal": "Peace & rebuild", "turn_note": "Signed 1200g peace + recruited"},
                })

            refresh_count = {"n": 0}

            def fake_refresh():
                refresh_count["n"] += 1
                if refresh_count["n"] == 2:
                    st2 = json.loads(sp.read_text(encoding="utf-8"))
                    st2["factions"][0]["treasury"] = 3000
                    st2["factions"][0]["characters"].append({
                        "cqi": 99, "name": "Duncan", "x": 125, "y": 630,
                        "movement_percent": 100, "in_settlement": True,
                        "is_general": True, "region": "att_reg_eildon",
                    })
                    st2["factions"][0]["forces"].append({
                        "force_cqi": 99, "general_cqi": 99, "region": "att_reg_eildon",
                        "is_army": True, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT",
                        "units": [{"key": "mk_sco_t1_general_bodyguard", "strength_pct": 100.0}],
                    })
                    sp.write_text(json.dumps(st2), encoding="utf-8")

            def fake_pools(_st, _fk):
                if refresh_count["n"] >= 2:
                    return {99: [{"key": "mk_sco_t1_highlanders", "cost": 450, "flags": 0}]}
                return {}

            def fake_submit(batches, **_kwargs):
                acks = []
                for b in batches:
                    acts_out = []
                    for a in b["actions"]:
                        t = a["type"]
                        if t == "propose_deal":
                            if int(a.get("offer_gold") or 0) < 1000:
                                acts_out.append({
                                    "type": "propose_deal",
                                    "ok": False,
                                    "message": "ai_evaluated outcome=2 accepted=false actions=peace",
                                    "return_value": {"target_faction_key": "mk_fact_england", "actions": "peace", "offer_gold": 500, "accepted": False},
                                })
                            else:
                                acts_out.append({
                                    "type": "propose_deal",
                                    "ok": True,
                                    "message": "ai_evaluated outcome=1 accepted=true actions=peace",
                                    "return_value": {"target_faction_key": "mk_fact_england", "actions": "peace", "offer_gold": 1200, "accepted": True},
                                })
                        elif t == "raise_army":
                            acts_out.append({"type": "raise_army", "ok": True, "message": "raised cqi=99"})
                        else:
                            acts_out.append({"type": t, "ok": True, "message": "ok"})
                    acks.append({"command_id": b["command_id"], "status": "executed", "actions": acts_out})
                return acks

            with (
                mock.patch.object(pl, "send_codex_message", side_effect=fake_codex),
                mock.patch.object(rt, "refresh_live_state", side_effect=fake_refresh),
                mock.patch.object(rt, "submit_batches", side_effect=fake_submit),
                mock.patch.object(rt, "_probe_live_recruit_pools", side_effect=fake_pools),
                mock.patch.object(rt, "_probe_live_sieges", return_value=({}, {})),
                mock.patch.object(
                    rt,
                    "_probe_force_management",
                    return_value={
                        "army_count": 2,
                        "army_cap": 4,
                        "can_raise_army": True,
                        "candidates": [{"index": 0, "character_cqi": 70, "cost": 300, "flags": 0}],
                    },
                ),
                mock.patch.object(ex.sw_write, "write_command"),
                mock.patch.object(ex.sw_write, "wait_for_result", return_value={"status": "executed", "actions": [{"ok": True, "return_value": {}}]}),
            ):
                out = rt.run_faction_turn(
                    agent="codex",
                    state_file=sp,
                    memory_file=mp,
                    refresh_state=True,
                    execute=True,
                    mid_turn=True,
                    strategic_review=False,
                )

            self.assertEqual(out["steps_executed"], 2)
            self.assertIn("deal_followup", out["followup_triggers"])
            self.assertIn("army_raised", out["followup_triggers"])
            self.assertIn("Never put `force_cqi` in the `cqi` field", seen_prompts[1])
            self.assertIn("SAME-TURN FOLLOW-UP STEP 2/3", seen_prompts[1])
            self.assertIn('"cqi":99', seen_prompts[1])
            # Step 2 counter-offer accepted peace, clearing England peace declined_deals!
            self.assertNotIn("mk_fact_england:peace", out["updated_memory"]["declined_deals"])
            self.assertEqual(len(out["valid_orders"]), 4)

    def test_bounded_intraturn_loop_stuck_move_new_visible_and_step_cap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            sp = td_path / "state.json"
            mp = td_path / "mem.json"
            st1 = _sample_state()
            sp.write_text(json.dumps(st1), encoding="utf-8")

            seen_prompts: list[str] = []
            step_calls = {"i": 0}

            def fake_codex(prompt, **_kwargs):
                seen_prompts.append(prompt)
                step_calls["i"] += 1
                if step_calls["i"] == 1:
                    return json.dumps({
                        "thought_summary": "March William east",
                        "orders": [{"type": "move_army", "cqi": 38, "x": 140.4, "y": 625}],
                    })
                # Step 2 and Step 3 keep attempting reroutes so max_steps=3 cap is verified!
                return json.dumps({
                    "thought_summary": f"Reroute {step_calls['i']}",
                    "orders": [
                        {"type": "move_army", "cqi": 38, "x": 140, "y": 625},
                        {"type": "move_army", "cqi": 38, "x": 140 + step_calls["i"], "y": 620},
                    ],
                })

            refresh_calls = {"n": 0}

            def fake_refresh():
                refresh_calls["n"] += 1
                if refresh_calls["n"] == 2:
                    # William stayed stuck at (118, 632) and uncovered a second English stack!
                    st2 = json.loads(sp.read_text(encoding="utf-8"))
                    st2["factions"][1]["characters"].append({
                        "cqi": 88, "name": "Roger", "x": 135, "y": 618,
                    })
                    st2["factions"][1]["forces"].append({
                        "force_cqi": 88, "general_cqi": 88, "region": "att_reg_eboracum",
                        "is_army": True, "units": [{"key": "mk_eng_t2_men_at_arms", "strength_pct": 100.0}],
                    })
                    sp.write_text(json.dumps(st2), encoding="utf-8")

            def fake_submit(batches, **_kwargs):
                return [{
                    "command_id": b["command_id"],
                    "status": "executed",
                    "actions": [{"type": a["type"], "ok": True, "message": "ok"} for a in b["actions"]],
                } for b in batches]

            with (
                mock.patch.object(pl, "send_codex_message", side_effect=fake_codex),
                mock.patch.object(rt, "refresh_live_state", side_effect=fake_refresh),
                mock.patch.object(rt, "submit_batches", side_effect=fake_submit),
                mock.patch.object(rt, "_probe_live_recruit_pools", return_value={}),
                mock.patch.object(rt, "_probe_live_sieges", return_value=({}, {})),
                mock.patch.object(rt, "_probe_force_management", return_value=None),
                mock.patch.object(ex.sw_write, "write_command"),
                mock.patch.object(ex.sw_write, "wait_for_result", return_value={"status": "executed", "actions": [{"ok": True, "return_value": {}}]}),
            ):
                out = rt.run_faction_turn(
                    agent="codex",
                    state_file=sp,
                    memory_file=mp,
                    refresh_state=True,
                    execute=True,
                    mid_turn=True,
                    max_steps=3,
                    strategic_review=False,
                )

            self.assertEqual(out["steps_executed"], 3)
            self.assertIn("stuck_move", out["followup_triggers"])
            self.assertIn("new_visible", out["followup_triggers"])
            self.assertIn('"move_blocked":true', seen_prompts[1])
            self.assertIn('"cqi":88', seen_prompts[1])
            moves = [
                json.loads(line)
                for line in mp.with_suffix(".movement.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual([event["step"] for event in moves], [1, 2, 3])
            self.assertEqual(moves[0]["requested_moves"], [{"cqi": 38, "xy": [140.4, 625]}])
            writer_batches = {batch["command_id"]: batch["actions"] for batch in out["state_writer_batches"]}
            self.assertTrue(moves[0]["prepared_move_commands"])
            for command in moves[0]["prepared_move_commands"]:
                action = writer_batches[command["command_id"]][command["action_index"] - 1]
                self.assertEqual(command["xy"], [action["x"], action["y"]])
                self.assertEqual(command["queued"], action["queued"])
            self.assertEqual(moves[1]["rejected_moves"][0]["xy"], [140, 625])
            self.assertIn("already attempted", moves[1]["rejected_moves"][0]["reason"])


class TestTerrainMapAndSpatialAwareness(unittest.TestCase):
    def _make_sample_tmap(self, width: int = 80, height: int = 50) -> tm.TerrainMap:
        import array

        plain = tm.build_raw_tile(cgt=tm.CGT_GRASSLAND, land_passable=True, pf_class=0)
        tiles = array.array("H", [plain] * (width * height))
        for y in range(height):
            for x in range(width):
                idx = y * width + x
                if x < 6:
                    tiles[idx] = tm.build_raw_tile(cgt=tm.CGT_SEA_COAST, land_passable=False, is_sea=True, pf_class=1)
                elif x == 40:
                    if y == 25:
                        tiles[idx] = tm.build_raw_tile(cgt=tm.CGT_GRASSLAND, land_passable=True, is_landbridge=True, pf_class=0)
                    else:
                        tiles[idx] = tm.build_raw_tile(cgt=tm.CGT_GRASSLAND, land_passable=False, pf_class=6)
                elif 18 <= x <= 21 and 20 <= y <= 24:
                    tiles[idx] = tm.build_raw_tile(cgt=tm.CGT_DENSE_FOREST, land_passable=True, pf_class=0)
                elif 30 <= x <= 33 and 30 <= y <= 33:
                    tiles[idx] = tm.build_raw_tile(cgt=tm.CGT_MOUNTAIN, land_passable=False, pf_class=2)
        # Verify dynamically occupied settlement tile (pf_class=4) stays land-passable.
        tiles[25 * width + 15] = tm.build_raw_tile(cgt=tm.CGT_GRASSLAND, land_passable=True, pf_class=4)
        return tm.TerrainMap(width=width, height=height, tiles=tiles, pf_width=width, pf_height=height, gt_count=16, bridge_count=1, flags=3)

    def test_twterr01_roundtrip_and_tile_classification(self) -> None:
        tmap = self._make_sample_tmap()
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "sub" / "grid.twmap"
            tm.save_terrain_bin(p, tmap)
            loaded = tm.load_terrain_bin(p)
            self.assertEqual((loaded.width, loaded.height), (80, 50))
            self.assertEqual(loaded.flags, 3)
            self.assertEqual(loaded.classify(2, 25), "~")
            self.assertEqual(loaded.classify(40, 10), "~")
            self.assertEqual(loaded.classify(40, 25), "B")
            self.assertEqual(loaded.classify(19, 22), "F")
            self.assertEqual(loaded.classify(31, 31), "#")
            self.assertEqual(loaded.classify(15, 25), ".")
            self.assertTrue(loaded.is_land_passable(15, 25))

    def test_cache_signature_and_load_or_probe(self) -> None:
        tmap = self._make_sample_tmap(48, 32)
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            mods_a = td_path / "mods_a.txt"
            mods_b = td_path / "mods_b.txt"
            mods_a.write_text('mod "1212scripts.pack";\n', encoding="utf-8")
            mods_b.write_text('mod "other_mod.pack";\n', encoding="utf-8")
            st = {"campaign_name": "main_attila"}
            pa = tm.cache_path_for_state(st, cache_dir=td_path, used_mods_path=mods_a)
            pb = tm.cache_path_for_state(st, cache_dir=td_path, used_mods_path=mods_b)
            self.assertNotEqual(pa, pb)

            probes = {"n": 0}

            def fake_probe(out_path: str) -> dict:
                probes["n"] += 1
                tm.save_terrain_bin(Path(out_path), tmap)
                return {"actions": [{"ok": True}]}

            first = tm.load_or_probe_terrain_map(st, cache_dir=td_path, used_mods_path=mods_a, probe_fn=fake_probe)
            second = tm.load_or_probe_terrain_map(st, cache_dir=td_path, used_mods_path=mods_a, probe_fn=fake_probe)
            self.assertIsNotNone(first)
            self.assertIsNotNone(second)
            self.assertEqual(probes["n"], 1)

    def test_briefing_and_planner_conditional_terrain_map_injection(self) -> None:
        st = _sample_state()
        tmap = self._make_sample_tmap()
        # Move sample entities into valid coordinates within 80x50 grid
        st["regions"][0]["x"], st["regions"][0]["y"] = 15, 25
        st["regions"][1]["x"], st["regions"][1]["y"] = 60, 25
        st["factions"][0]["characters"][0]["x"], st["factions"][0]["characters"][0]["y"] = 22, 25
        st["factions"][1]["characters"][0]["x"], st["factions"][1]["characters"][0]["y"] = 58, 25

        brief_no_map = br.build_briefing(st, "mk_fact_england")
        self.assertNotIn("ascii_map", brief_no_map)
        prompt_no_map = pl.build_turn_prompt("Be brief.", {}, brief_no_map)
        self.assertNotIn("CAMPAIGN TERRAIN & TACTICAL MAP", prompt_no_map)
        self.assertNotIn("B=bridge", prompt_no_map)

        brief_with_map = br.build_briefing(st, "mk_fact_england", terrain_map=tmap)
        self.assertIn("ascii_map", brief_with_map)
        ascii_sec = brief_with_map["ascii_map"]
        self.assertIn("STRATEGIC THEATER", ascii_sec)
        self.assertIn("TACTICAL PATCH", ascii_sec)
        self.assertIn("B", ascii_sec)
        self.assertIn("F", ascii_sec)
        self.assertIn("#", ascii_sec)
        self.assertIn("25 |", ascii_sec)

        prompt_with_map = pl.build_turn_prompt("Be brief.", {}, brief_with_map)
        self.assertIn("=== CAMPAIGN TERRAIN & TACTICAL MAP ===", prompt_with_map)
        self.assertIn("TACTICAL PATCH", prompt_with_map)
        self.assertNotIn('"ascii_map"', prompt_with_map)
        self.assertIn("Terrain & ASCII map", prompt_with_map)

    def test_stuck_move_followup_injects_reroute_patch(self) -> None:
        tmap = self._make_sample_tmap()
        brief = {
            "turn": 4,
            "our_faction": {
                "key": "mk_fact_england",
                "treasury": 5000,
                "regions": [{"key": "r1", "name": "London", "x": 15, "y": 25}],
                "armies": [{"cqi": 46, "general": "John", "x": 22, "y": 25, "can_move": True, "in_settlement": False}],
            },
            "notable_factions": [],
            "ascii_map": tm.render_briefing_maps(tmap, {"our_faction": {"regions": [{"x": 15, "y": 25}], "armies": [{"cqi": 46, "general": "John", "x": 22, "y": 25}]}, "notable_factions": []}, "mk_fact_england"),
        }
        reroute = tm.render_stuck_move_patch(tmap, brief, "mk_fact_england", {46})
        self.assertIn("REROUTE PATCH (S/cqi=46)", reroute)
        self.assertIn("Legend:", reroute)
        followup = pl.build_followup_prompt(
            {
                "triggers": ["stuck_move"],
                "treasury": 5000,
                "order_results": [{"order_type": "move_army", "ok": False, "outcome": "move_blocked", "cqi": 46}],
                "ascii_map": reroute,
            },
            step=2,
            max_steps=3,
        )
        self.assertIn("=== REROUTE LOCAL TERRAIN MAP ===", followup)
        self.assertIn("REROUTE PATCH (S/cqi=46)", followup)
        self.assertNotIn('"ascii_map"', followup)

    def test_clean_theater_map_and_smart_merged_tactical_patch(self) -> None:
        # Build a 220x120 map with desert attrition, mountains, forest, and sea channel
        tiles = tm.array.array("H", [tm.build_raw_tile(cgt=tm.CGT_DESERT, land_passable=True)] * (220 * 120))
        for y in range(40, 48):
            for x in range(0, 220):
                tiles[y * 220 + x] = tm.build_raw_tile(cgt=tm.CGT_SEA_COAST, land_passable=False, is_sea=True)
        tiles[44 * 220 + 60] = tm.build_raw_tile(cgt=tm.CGT_PLAINS, land_passable=True, is_landbridge=True)
        tiles[70 * 220 + 55] = tm.build_raw_tile(cgt=tm.CGT_MOUNTAIN, land_passable=False)
        tiles[68 * 220 + 56] = tm.build_raw_tile(cgt=tm.CGT_DENSE_FOREST, land_passable=True)
        tmap = tm.TerrainMap(width=220, height=120, tiles=tiles)

        brief = {
            "turn": 7,
            "season": 1,
            "our_faction": {
                "key": "mk_fact_almohads",
                "at_war_with": ["mk_fact_portugal"],
                "regions": [
                    {"key": "reg_cordoba", "name": "Cordoba", "x": 60, "y": 66},
                    {"key": "reg_marrakesh", "name": "Marrakesh", "x": 35, "y": 20},
                ],
                "armies": [
                    # Exhausted army garrisoned on exact Cordoba tile -> skipped as standalone patch, but Cordoba stays in Theater cities!
                    {"cqi": 101, "name": "Ilyas", "x": 60, "y": 66, "stance": "DEFAULT", "can_move": False, "in_settlement": True, "unit_count": 17},
                    # Two nearby field armies -> merged into a single larger tactical patch that also frames enemy at (78, 80)
                    {"cqi": 102, "name": "Fahd", "x": 62, "y": 68, "stance": "DEFAULT", "can_move": True, "in_settlement": False, "unit_count": 12},
                    {"cqi": 103, "name": "Khidr", "x": 54, "y": 72, "stance": "DEFAULT", "can_move": True, "in_settlement": False, "unit_count": 20},
                    # Distant calm garrison >38 tiles from enemy -> skipped for tactical patch
                    {"cqi": 104, "name": "Tariq", "x": 35, "y": 20, "stance": "DEFAULT", "can_move": True, "in_settlement": True, "unit_count": 6},
                ],
            },
            "notable_factions": [
                {
                    "key": "mk_fact_portugal",
                    "relation": "at_war",
                    "nearby_regions": [{"key": "reg_lisbon", "name": "Lisbon", "x": 78, "y": 80}],
                    "nearby_armies": [{"cqi": 201, "name": "Afonso", "x": 76, "y": 78, "unit_count": 18}],
                },
                {
                    "key": "mk_fact_sicily",
                    "relation": "neutral",
                    # Distant >85-tile outlier should not stretch STRATEGIC THEATER bbox
                    "nearby_regions": [{"key": "reg_syracuse", "name": "Syracuse", "x": 210, "y": 95}],
                    "nearby_armies": [],
                },
            ],
        }
        rendered = tm.render_briefing_maps(tmap, brief, "mk_fact_almohads")
        blocks = rendered.split("\n\n")
        overview_sec = blocks[0]
        self.assertIn("STRATEGIC THEATER [sea='~', land='.'", overview_sec)
        # Outlier Syracuse (x=210) excluded from theater bbox
        self.assertNotIn("Syracuse", overview_sec)
        # Overview grid rows contain only clean '.', '~', 'B', and entity markers (never '!', '#', 'F')
        for line in overview_sec.splitlines():
            if "|" in line and len(line.split("|", 2)) >= 2:
                grid_row = line.split("|", 2)[1]
                self.assertNotIn("!", grid_row)
                self.assertNotIn("#", grid_row)
                self.assertNotIn("F", grid_row)
        # Co-located Cordoba and Marrakesh appear in Theater cities despite armies standing on exact same tiles!
        self.assertIn("Theater armies:", overview_sec)
        self.assertIn("Theater cities:", overview_sec)
        self.assertIn("H=Cordoba(reg_cordoba)@(60,66)", overview_sec)
        self.assertIn("H=Marrakesh(reg_marrakesh)@(35,20)", overview_sec)
        self.assertIn("cqi:102,12u", overview_sec)

        # Only 1 merged TACTICAL PATCH emitted (Fahd + Khidr), skipping exhausted Ilyas and calm Marrakesh garrison Tariq
        tactical_blocks = [b for b in blocks if b.startswith("TACTICAL PATCH")]
        self.assertEqual(len(tactical_blocks), 1)
        self.assertIn("2=Fahd", tactical_blocks[0])
        self.assertIn("3=Khidr", tactical_blocks[0])
        self.assertNotIn("Tariq", tactical_blocks[0])
        # Target enemy Lisbon@(78,80) and Afonso@(76,78) framed inside the unified 1:1 tactical patch!
        self.assertIn("X=Lisbon(reg_lisbon)@(78,80)", tactical_blocks[0])
        self.assertIn("E=Afonso(cqi:201,18u)@(76,78)", tactical_blocks[0])
        # 1:1 tactical patch still preserves '!', '#', and 'F' terrain cues
        self.assertIn("!", tactical_blocks[0])
        self.assertIn("#", tactical_blocks[0])
        self.assertIn("F", tactical_blocks[0])


class TestSmartCampaignFeatures(unittest.TestCase):
    def test_stance_reset_followup_requires_observed_mobility(self) -> None:
        old_army = {"cqi": 38, "stance": "SET_CAMP", "can_move": False}
        ready_army = {"cqi": 38, "stance": "DEFAULT", "can_move": True}
        old = {"our_faction": {"armies": [old_army]}}
        new = {"our_faction": {"armies": [ready_army]}}
        step = {
            "prev_briefing": old,
            "step_valid": [{"type": "set_stance", "cqi": 38, "stance": "DEFAULT"}],
            "step_rejected": [], "step_acks": [], "step_imm": [], "succeeded_builds": [],
            "failed_builds": [], "failed_repairs": [], "deal_outcomes": [],
            "retry_failed_builds": True, "live_refreshed": True,
        }
        self.assertEqual(rt._assess_step_and_build_delta(next_briefing=old, **step), ([], {}))
        triggers, delta = rt._assess_step_and_build_delta(next_briefing=new, **step)
        self.assertEqual(triggers, ["movement_restored"])
        self.assertEqual(delta["changed_armies"], [ready_army])

    def test_payment_terms_require_a_nonzero_amount(self) -> None:
        state = _sample_state()
        state["factions"][0]["at_war_with"] = []
        brief = br.build_briefing(state, "mk_fact_scotland")
        order = {"type": "propose_deal", "target_faction_key": "mk_fact_england",
                 "actions": ["non_aggression_pact", "payments"]}
        valid, rejected = ex.validate_orders([order], brief)
        self.assertEqual(valid, [])
        self.assertIn("requires a positive", rejected[0]["reason"])
        valid, rejected = ex.validate_orders([{**order, "offer_gold": 200}], brief)
        self.assertEqual(rejected, [])
        self.assertEqual(valid[0]["offer_gold"], 200)

    def _clear_popups(self, snapshot: dict, probe_snaps: list[dict]) -> tuple[str | None, mock.Mock, int]:
        seq = iter(probe_snaps)
        probes = {"n": 0}

        def probe(_t: float):
            probes["n"] += 1
            return next(seq, probe_snaps[-1]), {}

        with mock.patch.object(wt.et_mod, "respond_battle_popup") as respond:
            _, blocker = wt._clear_configured_popups(
                snapshot,
                auto_diplomacy=None,
                auto_battle="autoresolve",
                probe_fn=probe,
                respond_diplomacy_fn=mock.Mock(),
                command_path=Path("unused-command"),
                result_path=Path("unused-result"),
                poll_interval_s=0.0,
                sleep_fn=lambda _seconds: None,
            )
        return blocker, respond, probes["n"]

    def test_pending_ai_battle_without_visible_panel_is_not_clicked_and_does_not_block(self) -> None:
        # An LLM faction attacking another AI's force: Attila reports a pending battle but shows no panel.
        # The watcher must neither stop for the rest of the campaign nor sleep while polling native turns.
        panel_less = {"pending_battle": {"is_active": True}, "blocking_ui": []}
        blocker, respond, probes = self._clear_popups(panel_less, [panel_less])
        self.assertIsNone(blocker)
        respond.assert_not_called()
        self.assertEqual(probes, 0)

    def test_pending_battle_with_panel_is_still_answered(self) -> None:
        with_panel = {"pending_battle": {"is_active": True}, "blocking_ui": [{"id": "popup_pre_battle"}]}
        done = {"pending_battle": {"is_active": False}, "blocking_ui": []}
        blocker, respond, _ = self._clear_popups(with_panel, [done])
        self.assertIsNone(blocker)
        respond.assert_called_once()

    def test_interactive_wait_does_not_hang_on_panel_less_ai_battle(self) -> None:
        panel_less = {"pending_battle": {"is_active": True}, "blocking_ui": []}
        probes = {"n": 0}

        def probe(_t: float):
            probes["n"] += 1
            return panel_less, {}

        cleared, _snap, err = wt._wait_for_interactive_popup_clear(
            panel_less, faction_key="mk_fact_france", probe_fn=probe, command_path=Path("c"), result_path=Path("r"),
            poll_interval_s=1.5, check_running=False, is_running_fn=lambda: True, sleep_fn=lambda _s: None,
        )
        self.assertTrue(cleared)
        self.assertIsNone(err)
        self.assertLessEqual(probes["n"], int(wt.PANEL_LESS_BATTLE_INTERACTIVE_WAIT_S / 1.5) + 1)

    def test_two_controlled_factions_rearm_and_release_in_engine_order(self) -> None:
        scotland = "mk_fact_scotland"
        wales = "mk_fact_wales"
        armed = []
        selected = iter((wales, scotland))
        release = mock.Mock(return_value={"status": "executed"})

        def arm(key, *, min_turn, **_kwargs):
            command = {"command_id": f"{key}-{min_turn}"}
            armed.append((key, min_turn))
            return command, {}

        def wait_any(pending, **_kwargs):
            key = next(selected)
            self.assertEqual(pending[key], f"{key}-4")
            return {"status": "held", "faction_key": key, "hold_result": {"after": {"turn_number": 4}}}

        def run(*, faction_key, memory_file, prompt_file, **_kwargs):
            self.assertEqual(memory_file.name, f"{faction_key}.json")
            self.assertEqual(prompt_file.stem, "wales" if faction_key == wales else "scotland")
            if faction_key == wales:
                raise TimeoutError("simulated Wales model failure")
            return {"turn": 4}

        with (
            tempfile.TemporaryDirectory() as folder,
            mock.patch.object(wt.sw_write, "write_command") as write,
            mock.patch.object(wt.sw_write, "wait_for_result", return_value={"status": "executed"}),
        ):
            path = Path(folder)
            out = wt.watch_turns(
                max_turns=2,
                continue_on_error=True,
                lock_native_diplomacy=False,
                check_running=False,
                memory_file=path / f"{scotland}.json",
                additional_factions={wales: (wt.config.default_prompt_path(wales), path / f"{wales}.json")},
                probe_fn=lambda _sec: ({"turn_number": 4, "is_player_turn": True}, {}),
                arm_fn=arm,
                wait_any_hold_fn=wait_any,
                wait_phase_fn=lambda *_a, **_kw: {"status": "ready"},
                run_turn_fn=run,
                release_fn=release,
            )

        self.assertEqual(armed, [(scotland, 4), (wales, 4), (wales, 5)])
        self.assertEqual([t["faction_key"] for t in out["turns"]], [wales, scotland])
        self.assertEqual(out["turns"][0]["status"], "error")
        self.assertEqual(out["status"], "completed")
        self.assertEqual([call.args[0] for call in release.call_args_list], [wales, scotland])
        self.assertTrue(all(call.kwargs["force_end_turn"] for call in release.call_args_list))
        self.assertEqual(write.call_args.args[0]["actions"], [
            {"type": "clear_pending", "target_command_id": f"{wales}-5"},
        ])
        self.assertEqual(write.call_args.args[0]["turn_phase"], "immediate")

    def test_campaign_chat_routes_only_to_the_addressed_faction(self) -> None:
        from ai_agent.faction_ai import diplomatic_chat

        with tempfile.TemporaryDirectory() as folder:
            chat = Path(folder)
            diplomatic_chat.send(chat, "england", "wales", "Shall we trade?")
            diplomatic_chat.send(chat, "scotland", "england", "Withdraw your army.", turn=4)
            welsh_inbox = diplomatic_chat.messages(chat, "wales")
            self.assertEqual([m["text"] for _, m in welsh_inbox], ["Shall we trade?"])
            self.assertEqual(diplomatic_chat.messages(chat, "scotland"), [])
            diplomatic_chat.mark_read(chat, welsh_inbox)
            self.assertEqual(diplomatic_chat.messages(chat, "wales"), [])
            self.assertEqual(len(diplomatic_chat.messages(chat, "wales", include_read=True)), 1)
            self.assertEqual(len(diplomatic_chat.messages(chat, "england")), 1)

    def test_either_court_can_negotiate_past_planning_limit_before_orders(self) -> None:
        from ai_agent.faction_ai import diplomatic_chat

        scotland = cfg.FACTION_KEY
        wales = "mk_fact_wales"
        settings = {
            scotland: cfg.AISettings("agy", "scotland-test-model", "low"),
            wales: cfg.AISettings("codex", "wales-test-model", "medium"),
        }
        state = _sample_state()
        welsh = state["factions"][2]
        welsh.update(key=wales, characters=[{
            **state["factions"][0]["characters"][0], "cqi": 84, "force_cqi": 80,
        }], forces=[{
            **state["factions"][0]["forces"][0], "force_cqi": 80, "general_cqi": 84,
        }])
        state["regions"][2]["owner"] = wales

        for actor, peer, cqi in ((scotland, wales, 38), (wales, scotland, 84)):
            with self.subTest(actor=actor), tempfile.TemporaryDirectory() as folder:
                path = Path(folder)
                state_file = path / "state.json"
                state_file.write_text(json.dumps(state), encoding="utf-8")
                actor_memory = path / "actor.json"
                peer_memory = path / "peer.json"
                chat = path / "mailbox"
                mem.save_memory(actor_memory, {**mem.default_memory(actor), "current_goal": "private actor goal"})
                mem.save_memory(peer_memory, {
                    **mem.default_memory(peer), "current_goal": "private peer goal", "last_turn": 4,
                })
                diplomatic_chat.send(chat, actor, "third_court", "private third-party message", turn=4, live=True)
                draft = {"type": "move_army", "cqi": cqi, "x": 139, "y": 616}
                calls = {"plan": 0, "reply": 0}

                def answer(agent, prompt, **kwargs):
                    submit.assert_not_called()
                    answering = "=== LIVE DIPLOMATIC TALK WITH" in prompt
                    expected = settings[peer if answering else actor]
                    self.assertEqual(agent, expected.agent)
                    self.assertEqual(kwargs["model"], expected.model)
                    effort = "thinking" if agent == "agy" else "reasoning_effort"
                    self.assertEqual(kwargs[effort], expected.thinking)
                    if answering:
                        calls["reply"] += 1
                        self.assertIn("private peer goal", prompt)
                        self.assertNotIn("private actor goal", prompt)
                        self.assertNotIn("private third-party message", prompt)
                        n = calls["reply"]
                        self.assertIn(f"Proposal {n}:", prompt)
                        return json.dumps({"reply": f"Counteroffer {n}"})
                    calls["plan"] += 1
                    n = calls["plan"]
                    self.assertNotIn("private peer goal", prompt)
                    if n > 1:
                        self.assertIn(f"Counteroffer {n - 1}", prompt)
                    if n == 6:
                        return json.dumps({"orders": [{**draft, "x": 143}]})
                    return json.dumps({
                        "orders": [draft],
                        "diplomatic_messages": [{"recipient": peer, "text": f"Proposal {n}: " + "terms " * 90}],
                    })

                with (
                    mock.patch.dict(cfg.FACTION_AI, settings, clear=True),
                    mock.patch.object(pl, "send_agy_message", side_effect=lambda *a, **kw: answer("agy", *a, **kw)),
                    mock.patch.object(pl, "send_codex_message", side_effect=lambda *a, **kw: answer("codex", *a, **kw)),
                    mock.patch.object(rt, "submit_batches", return_value=[]) as submit,
                ):
                    result = rt.run_faction_turn(
                        agent="agy", faction_key=actor, state_file=state_file, execute=True, mid_turn=True,
                        memory_file=actor_memory, prompt_file=cfg.default_prompt_path(actor), chat_dir=chat,
                        chat_profiles={peer: (cfg.default_prompt_path(peer), peer_memory)}, max_steps=1,
                        strategic_review=False,
                    )

                self.assertEqual(calls, {"plan": 6, "reply": 5})
                self.assertEqual(result["steps_executed"], 1)
                self.assertEqual(result["agent"], settings[actor].agent)
                submit.assert_called_once()
                self.assertEqual([order["x"] for order in result["valid_orders"]], [143])
                self.assertEqual(len(result["diplomatic_messages"]), 10)
                peer_history = diplomatic_chat.court_history(chat, peer, 4)
                self.assertEqual(len(peer_history), 10)
                self.assertGreater(len(peer_history[0]["text"]), 400)
                self.assertEqual(peer_history[-1]["text"], "Counteroffer 5")

    def test_watcher_routes_three_factions_to_their_configured_or_default_ai(self) -> None:
        scotland, wales, third = cfg.FACTION_KEY, "mk_fact_wales", "mk_fact_france"
        primary = cfg.AISettings("codex", "scotland-test", "medium")
        secondary = cfg.AISettings("agy", "wales-test", "low")
        defaults = cfg.AISettings("codex", "fallback-test", "high")
        expected = {scotland: primary, wales: secondary, third: defaults}
        selected = iter((wales, third, scotland))

        def arm(key, **_):
            return {"command_id": f"{key}-4"}, {}

        def wait_any(pending, *, tick_fn, **_):
            tick_fn()
            key = next(selected)
            self.assertEqual(pending[key], f"{key}-4")
            return {"status": "held", "faction_key": key, "hold_result": {"after": {"turn_number": 4}}}

        def run(*, faction_key, agent, model, thinking, chat_ai_settings, **_):
            self.assertEqual(cfg.AISettings(agent, model, thinking), expected[faction_key])
            self.assertEqual(chat_ai_settings, expected)
            return {"turn": 4}

        with (
            tempfile.TemporaryDirectory() as folder,
            mock.patch.dict(cfg.FACTION_AI, {scotland: primary, wales: secondary}, clear=True),
            mock.patch.object(wt, "handle_pending_diplomacy_request") as human_offer,
            mock.patch.object(wt.sw_write, "write_command"),
            mock.patch.object(wt.sw_write, "wait_for_result", return_value={"status": "executed"}),
        ):
            path = Path(folder)
            common = {
                "agent": defaults.agent, "model": defaults.model, "thinking": defaults.thinking,
                "memory_file": path / f"{scotland}.json",
                "additional_factions": {
                    wales: (cfg.default_prompt_path(wales), path / f"{wales}.json"),
                    third: (cfg.default_prompt_path(), path / f"{third}.json"),
                },
                "chat_dir": path / "chat",
                "check_running": False,
            }
            preview = wt.watch_turns(**common, dry_run=True)
            self.assertEqual(preview["agent"], primary.agent)
            self.assertEqual(preview["factions"][wales]["model"], secondary.model)
            self.assertEqual(preview["factions"][third]["model"], defaults.model)
            out = wt.watch_turns(
                **common, max_turns=3, lock_native_diplomacy=False,
                probe_fn=lambda _sec: ({"turn_number": 4, "is_player_turn": True}, {}),
                arm_fn=arm, wait_any_hold_fn=wait_any,
                wait_phase_fn=lambda *_a, **_kw: {"status": "ready"},
                run_turn_fn=run, release_fn=lambda *_a, **_kw: {"status": "executed"},
            )
            self.assertTrue(human_offer.called)
            self.assertEqual(human_offer.call_args.kwargs["model"], primary.model)

        self.assertEqual(out["status"], "completed")
        self.assertEqual([turn["faction_key"] for turn in out["turns"]], [wales, third, scotland])
        self.assertEqual([turn["agent"] for turn in out["turns"]], ["agy", "codex", "codex"])

    def test_interactive_hold_wrapper_polls_popup_and_resumes(self) -> None:
        player = {"turn_number": 5, "is_player_turn": True}
        ai_turn = {"turn_number": 5, "is_player_turn": False}
        popup = {**ai_turn, "blocking_ui": [{"id": "diplomacy_dropdown"}]}
        probe = mock.Mock(side_effect=[(player, {}), (popup, {}), (popup, {}), (ai_turn, {}), (ai_turn, {})])
        release = mock.Mock(return_value={"status": "executed"})
        auto_reply = mock.Mock()
        clock = 0.0

        def wrapped_hold(command_id: str, *, tick_fn, **_kwargs) -> dict:
            nonlocal clock
            for clock in (0.0, 2.0, 4.0):
                tick_fn()
            return {"status": "held", "hold_result": {"command_id": command_id, "after": player}}

        with (
            mock.patch.object(wt.time, "monotonic", side_effect=lambda: clock),
            mock.patch.object(wt, "handle_pending_diplomacy_request"),
            mock.patch.object(wt, "_log") as logger,
        ):
            out = wt.watch_turns(
                once=True,
                interactive=True,
                lock_native_diplomacy=False,
                check_running=False,
                probe_fn=probe,
                arm_fn=lambda *_a, **_kw: ({"command_id": "hold-popup"}, {}),
                wait_hold_fn=wrapped_hold,
                wait_phase_fn=lambda *_a, **_kw: {"status": "ready", "snapshot": ai_turn},
                run_turn_fn=lambda **_kw: {"turn": 5},
                release_fn=release,
                respond_diplomacy_fn=auto_reply,
            )
        logs = [call.args[0] for call in logger.call_args_list]
        self.assertEqual(sum("Interactive mode: waiting on popup" in line for line in logs), 1)
        self.assertTrue(any("popup cleared; resuming wait" in line for line in logs))
        self.assertEqual(out["status"], "completed")
        auto_reply.assert_not_called()
        release.assert_called_once()

    def test_timed_out_hold_cancels_the_pending_command(self) -> None:
        release = mock.Mock(return_value={"status": "executed"})
        out = wt.watch_turns(
            once=True,
            check_running=False,
            lock_native_diplomacy=False,
            probe_fn=lambda _timeout: ({"is_player_turn": True}, {}),
            arm_fn=lambda *_a, **_kw: ({"command_id": "hold-timeout-test"}, {}),
            wait_hold_fn=lambda *_a, **_kw: {"status": "timeout", "reason": "hold deadline expired"},
            release_fn=release,
        )
        self.assertEqual(out["status"], "error")
        self.assertEqual(out["reason"], "hold deadline expired")
        self.assertEqual(release.call_args.kwargs["clear_command_id"], "hold-timeout-test")
        self.assertFalse(release.call_args.kwargs["force_end_turn"])

    def test_turn_preparation_that_arrives_after_the_probe_is_kept(self) -> None:
        # A slow native turn: Attila answers the probe first and only then runs the prep command.
        faction, prepared = "att_fact_eastern_roman_empire", {"buildable_by_slot": {"r:1": ["b"]}}
        snap = {"is_player_turn": False, "active_faction": faction, "active_phase": "FactionAboutToEndTurn"}

        def wait(arrives_after: int | None, result: dict) -> tuple[dict, int]:
            sleeps = {"n": 0}
            with tempfile.TemporaryDirectory() as tmp:
                result_path = Path(tmp) / "result.json"
                (Path(tmp) / "results").mkdir()

                def sleep(_seconds: float) -> None:
                    sleeps["n"] += 1
                    if sleeps["n"] == arrives_after:
                        (Path(tmp) / "results" / "watch_prep-1.json").write_text(
                            json.dumps({"command_id": "watch_prep-1", **result}), encoding="utf-8"
                        )

                out = wt.wait_for_faction_about_to_end_turn(
                    faction, check_running=False, probe_fn=lambda _t: (snap, {}), sleep_fn=sleep,
                    result_path=result_path, command_path=Path(tmp) / "command.json", prep_command_id="watch_prep-1",
                )
            self.assertEqual(out["status"], "ready")
            return out, sleeps["n"]

        out, sleeps = wait(20, {"status": "executed", "prepared": prepared})
        self.assertEqual((out.get("prepared"), sleeps), (prepared, 20))
        out, sleeps = wait(5, {"status": "error"})  # a failed preparation ends the wait at once
        self.assertEqual(("prepared" in out, sleeps), (False, 5))
        out, sleeps = wait(None, {})  # and a missing one never holds the game for more than two seconds
        self.assertNotIn("prepared", out)
        self.assertLessEqual(sleeps * 0.04, wt.PREP_RESULT_GRACE_S)

    def test_interactive_popup_wait_resumes_when_cleared(self) -> None:
        # Both mid-phase blocking popup and post-order battle popup wait cleanly when interactive=True (#22).
        probe_snaps = [
            ({"turn_number": 5, "is_player_turn": True, "blocking_ui": [], "pending_battle": {"is_active": False}}, {}),
            # During wait_for_faction_about_to_end_turn: popup appears twice, then clears into FactionAboutToEndTurn.
            ({"turn_number": 5, "is_player_turn": False, "active_faction": "mk_fact_scotland", "blocking_ui": [{"id": "diplomacy_dropdown"}], "pending_battle": {"is_active": False}}, {}),
            ({"turn_number": 5, "is_player_turn": False, "active_faction": "mk_fact_scotland", "blocking_ui": [{"id": "diplomacy_dropdown"}], "pending_battle": {"is_active": False}}, {}),
            ({"turn_number": 5, "is_player_turn": False, "active_faction": "mk_fact_scotland", "active_phase": "FactionAboutToEndTurn", "blocking_ui": [], "pending_battle": {"is_active": False}}, {}),
            # Post-order popup clears after human player resolves battle:
            ({"turn_number": 5, "is_player_turn": False, "blocking_ui": [{"id": "popup_pre_battle"}], "pending_battle": {"is_active": True}}, {}),
            ({"turn_number": 5, "is_player_turn": False, "blocking_ui": [], "pending_battle": {"is_active": False}}, {}),
        ]
        rpc_polls = {"n": 0}

        def fake_probe(_t: float) -> tuple[dict, dict]:
            return probe_snaps.pop(0) if len(probe_snaps) > 1 else probe_snaps[0]

        with mock.patch.object(wt, "handle_pending_diplomacy_request", side_effect=lambda **_kw: rpc_polls.__setitem__("n", rpc_polls["n"] + 1)):
            out = wt.watch_turns(
                agent="agy",
                once=True,
                interactive=True,
                poll_interval_s=0.0,
                post_execute_wait_s=0.0,
                is_running_fn=lambda: True,
                probe_fn=fake_probe,
                lock_diplomacy_fn=lambda *_a, **_kw: {"status": "executed", "actions": [{"message": "ok"}]},
                arm_fn=lambda fk, **kw: (wt.build_hold_command(fk, min_turn=kw.get("min_turn"), command_id="hold-int"), {"status": "queued"}),
                wait_hold_fn=lambda cid, **_kw: {"status": "held", "hold_result": {"command_id": cid, "status": "executed", "after": {"turn_number": 5}}},
                pop_offers_fn=lambda *_a, **_kw: [],
                run_turn_fn=lambda **_kw: {"turn": 5, "thought_summary": "Attack", "valid_orders": [{"type": "attack_army"}], "rejected_orders": [], "state_writer_acks": [], "memory_saved": True},
                release_fn=lambda *_a, **_kw: {"status": "executed"},
                sleep_fn=lambda _s: None,
            )
        self.assertEqual(out["status"], "completed")
        self.assertIsNone(out["turns"][0]["popup_after_orders"])
        self.assertGreaterEqual(rpc_polls["n"], 2)

    def test_stances_march_ambush_raiding_and_enemy_zoc(self) -> None:
        state = _sample_state()
        # Move Scotland army 38 right next to English army 46 (within ZoC <= 4.0) and give England a non-adjacent spot check.
        state["factions"][0]["characters"][0]["x"] = 145
        state["factions"][0]["characters"][0]["y"] = 589
        # Army 41 in enemy region (att_reg_eboracum), DEFAULT stance -> allowed to AMBUSH or RAIDING or MARCH.
        state["factions"][0]["characters"][1]  # cqi 39 (non-force)
        state["factions"][0]["forces"][1]["stance"] = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT"
        state["factions"][0]["characters"][2]["movement_percent"] = 0

        # Add a third Scottish army inside own settlement to verify settlement gating
        state["factions"][0]["characters"].append({
            "cqi": 42, "forename": "Alasdair", "surname": "", "x": 118, "y": 632,
            "region": "att_reg_eildon", "in_settlement": True, "movement_percent": 0, "force_cqi": 12,
        })
        state["factions"][0]["forces"].append({
            "force_cqi": 12, "general_cqi": 42, "is_army": True, "is_garrison": False, "is_navy": False,
            "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_MARCH",
            "units": [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0}],
        })
        brief = br.build_briefing(state, "mk_fact_scotland")
        armies = {a["cqi"]: a for a in brief["our_faction"]["armies"]}
        self.assertNotIn("enemy_zoc_nearby", armies[38])
        self.assertTrue(armies[42]["can_move"])
        self.assertTrue(armies[42]["cannot_attack_in_march"])

        # Visual ZoC clutter ('z') is omitted on tactical ASCII patch
        tmap = TestTerrainMapAndSpatialAwareness()._make_sample_tmap()
        zoc_brief = {
            "our_faction": {"regions": [{"key": "h", "name": "H", "x": 15, "y": 25}], "armies": [{"cqi": 38, "general": "Wm", "x": 20, "y": 25}]},
            "notable_factions": [{"key": "mk_fact_england", "at_war": True, "nearby_armies": [{"cqi": 46, "general": "John", "x": 25, "y": 25}]}],
        }
        rendered = tm.render_briefing_maps(tmap, zoc_brief, "mk_fact_scotland")
        self.assertNotIn("z=enemy ZoC", rendered)

        orders = [
            {"type": "set_stance", "cqi": 38, "stance": "AMBUSH"},
            {"type": "set_stance", "cqi": 41, "stance": "RAIDING"},
            {"type": "attack_army", "cqi": 42, "target_cqi": 46},  # MARCH cannot attack
            {"type": "set_stance", "cqi": 42, "stance": "RAIDING"},  # in_settlement + own_region rejected
        ]
        valid, rejected = ex.validate_orders(orders, brief)
        self.assertEqual([o["stance"] for o in valid], ["AMBUSH", "RAIDING"])
        self.assertEqual(valid[1]["stance_key"], "MILITARY_FORCE_ACTIVE_STANCE_TYPE_LAND_RAID")
        self.assertEqual(br.short_stance(valid[1]["stance_key"]), "RAIDING")
        self.assertEqual(len(rejected), 2)
        self.assertIn("MARCH", rejected[0]["reason"])
        # Army 42 in_settlement can still move in MARCH when given move_army
        v_march_move, r_march_move = ex.validate_orders([{"type": "move_army", "cqi": 42, "x": 122, "y": 628}], brief)
        self.assertEqual(r_march_move, [])
        self.assertEqual(len(v_march_move), 1)
        # Raiding in own open region rejected
        brief["our_faction"]["armies"][0]["region_key"] = "att_reg_eildon"
        _, rej_own_raid = ex.validate_orders([{"type": "set_stance", "cqi": 38, "stance": "RAIDING"}], brief)
        self.assertIn("own region", rej_own_raid[0]["reason"])

    def test_human_propose_deal_accept_and_decline_feedback(self) -> None:
        acks = [{
            "status": "executed",
            "actions": [{
                "type": "propose_deal",
                "ok": True,
                "message": "dispatched_to_human actions=trade_agreement",
                "return_value": {"target_faction_key": "mk_fact_england", "actions": "trade_agreement", "offer_gold": 400},
            }],
        }]
        valid_orders = [{
            "type": "propose_deal",
            "target_faction_key": "mk_fact_england",
            "actions": ["trade_agreement"],
            "offer_gold": 400,
            "demand_gold": 0,
            "is_human_target": True,
        }]
        outcomes = rt._collect_deal_outcomes(acks, valid_orders)
        self.assertTrue(outcomes[0]["dispatched_to_human"])
        self.assertFalse(outcomes[0]["accepted"])

        unavailable = [{"status": "error", "actions": [{
            "type": "propose_deal", "ok": False, "message": "diplomatic action type=21 unavailable or blocked",
        }]}]
        blocked = rt._collect_deal_outcomes(unavailable, valid_orders)[0]
        self.assertFalse(blocked["dispatched_to_human"])
        self.assertFalse(blocked["rejected_by_target"])

        m0 = mem.default_memory("mk_fact_scotland")
        self.assertNotIn("pending_human_deals", mem.memory_for_prompt(m0))
        m1 = mem.apply_memory_update(
            m0,
            {"turn_note": "Sent trade deal to England"},
            turn=4,
            deal_outcomes=outcomes,
            snapshot={"turn": 4, "armies": {}, "regions": {}, "at_war_with": [], "notable": {}},
        )
        self.assertEqual(len(m1["pending_human_deals"]), 1)

        # Case A: Player declined -> trade_agreement absent on turn 5
        st_dec = _sample_state()
        st_dec["turn"] = 5
        st_dec["factions"][0]["at_war_with"] = []
        b_dec = br.build_briefing(st_dec, "mk_fact_scotland")
        m_dec = mem.record_turn_observations(m1, b_dec, turn=5)
        self.assertEqual(m_dec["pending_human_deals"], [])
        self.assertEqual(m_dec["declined_deals"]["mk_fact_england:trade_agreement"]["max_gold"], 400)
        self.assertTrue(any("declined deal [trade_agreement]" in x for x in m_dec["milestones"]))

        # Case B: Player accepted -> trade_agreement active on turn 5
        st_acc = _sample_state()
        st_acc["turn"] = 5
        st_acc["factions"][0]["at_war_with"] = []
        st_acc["factions"][0]["trading_with"] = ["mk_fact_england"]
        m_acc_seed = mem.apply_memory_update(m1, None, turn=4, deal_outcomes=[{"target": "mk_fact_england", "actions": ["trade_agreement"], "offer_gold": 200, "rejected_by_target": True}])
        # Re-queue as pending human deal accepted next turn
        m_acc_seed["pending_human_deals"] = list(m1["pending_human_deals"])
        b_acc = br.build_briefing(st_acc, "mk_fact_scotland")
        m_acc = mem.record_turn_observations(m_acc_seed, b_acc, turn=5)
        self.assertNotIn("mk_fact_england:trade_agreement", m_acc["declined_deals"])
        self.assertTrue(any("accepted deal [trade_agreement]" in x for x in m_acc["milestones"]))

        counter = {**b_dec, "incoming_offers": [{"proposer": "mk_fact_england"}]}
        m_counter = mem.record_turn_observations(m1, counter, turn=5)
        self.assertEqual(m_counter["pending_human_deals"], [])
        self.assertTrue(any("counter-offered" in x for x in m_counter["milestones"]))

    def test_live_turn_reconciles_human_decline_once(self) -> None:
        state = _sample_state()
        state["factions"][0]["at_war_with"] = []
        state["factions"][1]["at_war_with"] = []
        brief = br.build_briefing(state, "mk_fact_scotland")
        plan = {"orders": [{
            "type": "propose_deal", "target_faction_key": "mk_fact_england",
            "actions": ["non_aggression_pact"],
        }]}
        reply = {"status": "executed", "actions": [{
            "type": "propose_deal", "ok": True, "message": "dispatched_to_human actions=non_aggression_pact",
        }]}
        settle = mock.Mock(return_value=None)
        with (
            tempfile.TemporaryDirectory() as folder,
            mock.patch.object(rt, "_load_and_probe_briefing", return_value=(state, brief, True)),
            mock.patch.object(rt, "TurnSession") as turn_session,
            mock.patch.object(rt, "submit_batches", return_value=[reply]),
        ):
            session = turn_session.return_value.__enter__.return_value
            session.plan_prompt.side_effect = [{"plan": plan}, {"plan": {"orders": []}}]
            out = rt.run_faction_turn(
                execute=True, refresh_state=True, mid_turn=True, strategic_review=False,
                after_execute_fn=settle, memory_file=Path(folder) / "memory.json",
            )

        recorded = out["updated_memory"]
        self.assertEqual(recorded["pending_human_deals"], [])
        self.assertEqual(recorded["declined_deals"]["mk_fact_england:non_aggression_pact"]["fails"], 1)
        self.assertEqual(sum("declined deal" in item for item in recorded["milestones"]), 1)
        settle.assert_called_once()

    def test_memory_save_reload_rollback_and_checkpoint_sync(self) -> None:
        m = mem.default_memory("mk_fact_scotland")
        for t in (4, 5, 6):
            m = mem.apply_memory_update(
                m,
                {"current_goal": f"Goal T{t}", "turn_note": f"Action on turn {t}"},
                turn=t,
                deal_outcomes=[{"target": "mk_fact_england", "actions": ["peace"], "offer_gold": t * 100, "rejected_by_target": True}] if t == 6 else None,
                snapshot={"turn": t, "armies": {}, "regions": {}, "at_war_with": [], "notable": {}},
            )
            m["milestones"].append(f"T{t}: Event {t}")
        self.assertNotIn("_turn_checkpoints", mem.memory_for_prompt(m))
        self.assertEqual(m["last_turn"], 6)

        # Reloading an earlier Turn 5 save restores Turn 4 checkpoint cleanly (dropping Turn 5 & 6 future state).
        b_reload = br.build_briefing({**_sample_state(), "turn": 5}, "mk_fact_scotland")
        synced = mem.record_turn_observations(m, b_reload, turn=5)
        self.assertEqual(synced["last_turn"], 4)
        self.assertEqual(synced["current_goal"], "Goal T4")
        self.assertNotIn("mk_fact_england:peace", synced["declined_deals"])
        self.assertFalse(any("Turn 5:" in h or "Turn 6:" in h for h in synced["recent_history"]))

        # Fallback trim when no checkpoints exist (legacy memory file):
        legacy = {
            "faction_key": "mk_fact_scotland",
            "last_turn": 8,
            "milestones": ["T3: Early", "T6: Future"],
            "recent_history": ["Turn 4: Old", "Turn 6: Future"],
            "declined_deals": {"a:peace": {"last_turn": 3, "max_gold": 100, "fails": 1}, "b:trade": {"last_turn": 7, "max_gold": 200, "fails": 1}},
            "pending_human_deals": [{"turn": 7, "target": "b", "actions": ["trade"]}],
            "_prev_snapshot": {"turn": 8},
        }
        changed = mem.sync_memory_for_turn(legacy, 6)
        self.assertTrue(changed)
        self.assertEqual(legacy["last_turn"], 5)
        self.assertEqual(legacy["milestones"], ["T3: Early"])
        self.assertEqual(legacy["recent_history"], ["Turn 4: Old"])
        self.assertNotIn("b:trade", legacy["declined_deals"])
        self.assertEqual(legacy["pending_human_deals"], [])
        self.assertEqual(legacy["_prev_snapshot"], {})

    def test_first_turn_reload_resets_undated_memory_before_briefing(self) -> None:
        faction_key = "mk_fact_scotland"
        later = mem.apply_memory_update(
            mem.default_memory(faction_key),
            {"current_goal": "Future goal", "plan_notes": "Future plan", "lessons": ["Future lesson"]},
            turn=2,
            order_results=[{"turn": 2}],
            new_locked_slots={"att_reg_eildon:1": "future lock"},
        )
        with tempfile.TemporaryDirectory() as folder:
            state_file = Path(folder) / "state.json"
            memory_file = Path(folder) / "memory.json"
            state_file.write_text(json.dumps({**_sample_state(), "turn": 1}), encoding="utf-8")
            mem.save_memory(memory_file, later)
            with mock.patch.object(rt, "build_briefing", wraps=br.build_briefing) as build:
                out = rt.run_faction_turn(no_ai=True, state_file=state_file, memory_file=memory_file)

        self.assertEqual(build.call_args.kwargs["locked_slots"], {})
        first_turn = {key: out["memory"][key] for key in mem.default_memory(faction_key)}
        self.assertEqual(first_turn, mem.default_memory(faction_key))
        self.assertNotIn("_turn_checkpoints", out["memory"])

    def test_fog_of_war_and_ambush_spotting_filter(self) -> None:
        state = _sample_state()
        # Ambush army at (130, 622) -> dist ~10.8 from Edinburgh (118,632) and ~13.0 from Wm (142,617) -> > 6.0 -> hidden!
        state["factions"][1]["characters"].append({
            "cqi": 47, "forename": "Ambush", "surname": "", "x": 130, "y": 622,
            "region": "att_reg_eboracum", "in_settlement": False, "is_ambushing": True, "movement_percent": 0, "force_cqi": 21,
        })
        state["factions"][1]["forces"].append({
            "force_cqi": 21, "general_cqi": 47, "is_army": True, "is_garrison": False, "is_navy": False,
            "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_AMBUSH",
            "units": [{"key": "mk_eng_knights", "strength_pct": 100.0}],
        })
        # Deep FoW non-adjacent non-ambushing army in an unowned non-adjacent region at dist ~45 (> 25.0)
        state["regions"].append({
            "key": "att_reg_london", "name": "London", "owner": "mk_fact_england", "x": 180, "y": 540,
            "public_order": 0, "under_siege": False, "garrison_unit_count": 4, "adjacent": [], "slots": [],
        })
        state["factions"][1]["regions"].append("att_reg_london")
        state["factions"][1]["characters"].append({
            "cqi": 48, "forename": "DeepFoW", "surname": "", "x": 148, "y": 578,
            "region": "att_reg_london", "in_settlement": False, "movement_percent": 0, "force_cqi": 22,
        })
        state["factions"][1]["forces"].append({
            "force_cqi": 22, "general_cqi": 48, "is_army": True, "is_garrison": False, "is_navy": False,
            "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT",
            "units": [{"key": "mk_eng_knights", "strength_pct": 100.0}],
        })
        brief_fow = br.build_briefing(state, "mk_fact_scotland", respect_fog_of_war=True)
        eng_fow = next(f for f in brief_fow["notable_factions"] if f["key"] == "mk_fact_england")
        cqis_fow = {a["cqi"] for a in eng_fow.get("nearby_armies") or []}
        self.assertEqual(cqis_fow, {46})

        brief_omniscient = br.build_briefing(state, "mk_fact_scotland", respect_fog_of_war=False)
        eng_omni = next(f for f in brief_omniscient["notable_factions"] if f["key"] == "mk_fact_england")
        cqis_omni = {a["cqi"] for a in eng_omni.get("nearby_armies") or []}
        self.assertEqual(cqis_omni, {46, 47, 48})

        # Bringing ambush army within <= 6.0 tiles of Scotland's army (142, 617) spots it!
        state["factions"][1]["characters"][1]["x"] = 140
        state["factions"][1]["characters"][1]["y"] = 620
        brief_close = br.build_briefing(state, "mk_fact_scotland", respect_fog_of_war=True)
        eng_close = next(f for f in brief_close["notable_factions"] if f["key"] == "mk_fact_england")
        self.assertIn(47, {a["cqi"] for a in eng_close.get("nearby_armies") or []})

    def test_public_order_rebellion_risk_and_rebel_army_alerts(self) -> None:
        state = _sample_state()
        state["season"] = 1
        brief_calm = br.build_briefing(state, "mk_fact_scotland")
        reg_calm = brief_calm["our_faction"]["regions"][0]
        self.assertNotIn("rebellion_risk", reg_calm)
        self.assertNotIn("rebel_army_present", reg_calm)
        prompt_calm = pl.build_turn_prompt("Be brief.", {}, brief_calm)
        self.assertNotIn("Unstable / threatened cities", prompt_calm)

        # Drop PO <= -75 and spawn a rebel stack inside Edinburgh region
        state["regions"][0]["public_order"] = -80
        state["factions"].append({
            "key": "rebels",
            "name": "Scottish Rebels",
            "regions": [],
            "characters": [{"cqi": 501, "forename": "Rebel", "surname": "", "x": 122, "y": 632, "region": "att_reg_eildon", "in_settlement": False, "movement_percent": 0, "force_cqi": 501}],
            "forces": [{"force_cqi": 501, "general_cqi": 501, "is_army": True, "is_garrison": False, "is_navy": False, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0}]}],
        })
        brief_rebel = br.build_briefing(state, "mk_fact_scotland")
        reg_rebel = brief_rebel["our_faction"]["regions"][0]
        self.assertEqual(reg_rebel["rebellion_risk"], "imminent")
        self.assertTrue(reg_rebel["rebel_army_present"])
        self.assertTrue(reg_rebel["threatened"])
        reb_fac = next(f for f in brief_rebel["notable_factions"] if f["key"] == "rebels")
        self.assertEqual(reb_fac["relation"], "at_war")
        v_atk, r_atk = ex.validate_orders([{"type": "attack_army", "cqi": 38, "target_cqi": 501}], brief_rebel)
        self.assertEqual(r_atk, [])
        self.assertEqual(len(v_atk), 1)
        prompt_rebel = pl.build_turn_prompt("Be brief.", {}, brief_rebel)
        self.assertIn("Unstable / threatened cities", prompt_rebel)

    def test_threatened_settlement_and_instant_levy_recruit(self) -> None:
        state = _sample_state()
        state["season"] = 1
        state["factions"][0]["characters"][0]["region"] = "att_reg_eildon"
        state["factions"][0]["levy_pool"] = [{"key": "mk_merc_crossbows", "count": 2}]
        # Enemy army 46 within <= 16.0 tiles of Edinburgh (118, 632) while no own mobile army stays outside/unoccupied
        state["factions"][1]["characters"][0]["x"] = 126
        state["factions"][1]["characters"][0]["y"] = 630
        state["factions"][0]["characters"][0]["region"] = "att_reg_eboracum"  # army away in south

        brief = br.build_briefing(
            state,
            "mk_fact_scotland",
            recruit_pools_by_cqi={
                38: [{"key": "mk_merc_crossbows", "cost": 600, "flags": 16384}],
            },
        )
        # Move army 38 temporarily in region for recruit attachment check
        state["factions"][0]["characters"][0]["region"] = "att_reg_eildon"
        brief_rec = br.build_briefing(
            state,
            "mk_fact_scotland",
            recruit_pools_by_cqi={
                38: [{"key": "mk_merc_crossbows", "cost": 600, "flags": 16384}],
            },
        )
        self.assertTrue(brief["our_faction"]["regions"][0]["threatened"])
        self.assertNotIn("levy_pool", brief_rec["our_faction"])
        opt0 = brief_rec["our_faction"]["armies"][0]["recruit_options"][0]
        self.assertTrue(opt0["instant"])
        self.assertFalse(opt0["needs_muster"])
        prompt = pl.build_turn_prompt("Be brief.", {}, brief_rec)
        self.assertIn("Instant levies / mercenaries", prompt)

        valid, rej = ex.validate_orders([{"type": "recruit_unit", "cqi": 38, "unit_key": "mk_merc_crossbows"}], brief_rec)
        self.assertEqual(rej, [])
        self.assertTrue(valid[0]["instant"])
        batches = ex.build_state_writer_batches(valid, "mk_fact_scotland", mid_turn=True)
        # Instant mercenary/levy deploys directly without requiring a MUSTER batch!
        self.assertEqual(len(batches), 1)
        self.assertEqual([a["type"] for a in batches[0]["actions"]], ["recruit_unit"])

    def test_unorderable_levies_and_zero_upkeep_stay_out_of_the_prompt(self) -> None:
        state = _sample_state()
        ship = "ship_gondor_six_missile_merc_nav_gondor_archer_marines"
        state["factions"][0]["levy_pool"] = {ship: {"unit": ship, "max_count": 2}}
        brief = br.build_briefing(state, "mk_fact_scotland")
        prompt = pl.build_turn_prompt("Be brief.", {}, brief)
        self.assertNotIn(ship, prompt)
        self.assertNotIn("Instant levies / mercenaries", prompt)

        self.assertEqual(br._nonzero_upkeep({"upkeep_cost": 0}), {})
        self.assertEqual(br._nonzero_upkeep({}), {})
        self.assertEqual(br._nonzero_upkeep({"upkeep_cost": 40}), {"upkeep_cost": 40})
        options = [o for r in brief["our_faction"]["regions"] for o in r.get("build_options") or []]
        self.assertTrue(options)
        for option in options:
            self.assertEqual(option.get("upkeep_cost", 0), state["db_buildings"][option["building_key"]].get("upkeep_cost", 0))
            self.assertNotEqual(option.get("upkeep_cost"), 0)

    def test_winter_attrition_and_replenishment_cues(self) -> None:
        state = _sample_state()
        state["season"] = 1  # Summer -> zero winter cues
        brief_sum = br.build_briefing(state, "mk_fact_scotland")
        self.assertNotIn("is_winter", brief_sum)
        arm38_sum = next(a for a in brief_sum["our_faction"]["armies"] if a["cqi"] == 38)
        self.assertNotIn("winter_attrition_risk", arm38_sum)
        self.assertNotIn("needs_replenishment", arm38_sum)
        self.assertNotIn("Attrition & replenishment", pl.build_turn_prompt("Be brief.", {}, brief_sum))

        # Switch to Winter + low strength + enemy territory turns
        state["season"] = 3
        state["factions"][0]["characters"][0]["turns_in_enemy_regions"] = 2
        state["factions"][0]["forces"][0]["units"] = [{"key": "mk_sco_t1_pikemen", "strength_pct": 38.0}]
        brief_win = br.build_briefing(state, "mk_fact_scotland")
        self.assertTrue(brief_win["is_winter"])
        armies = {a["cqi"]: a for a in brief_win["our_faction"]["armies"]}
        self.assertNotIn("turns_in_enemy_regions", armies[38])
        self.assertTrue(armies[38]["winter_attrition_risk"])
        self.assertTrue(armies[38]["needs_replenishment"])
        self.assertNotIn("winter_attrition_risk", armies[41])  # SET_CAMP protects from field winter risk
        self.assertIn("Attrition & replenishment", pl.build_turn_prompt("Be brief.", {}, brief_win))

    def test_player_live_chat_session_lifecycle_delta_memory_and_offer_hook(self) -> None:
        from ai_agent.faction_ai import diplomatic_chat

        class FakeNativeSession:
            def __init__(self, *args, **kwargs):
                self.prompts: list[str] = []
                self.closed = False
                self.is_alive = True

            def ask(self, prompt: str) -> str:
                self.prompts.append(prompt)
                if "=== LIVE DIPLOMATIC TALK WITH " in prompt:
                    n = len(self.prompts)
                    return json.dumps({
                        "reply": f"Scotland hears your envoy (call {n}).",
                        "memory_note": "Considered truce with England if York is spared.",
                    })
                if "LIVE INCOMING DIPLOMATIC OFFER" in prompt:
                    return json.dumps({
                        "accept": True,
                        "reason": "Matches our chat agreement.",
                        "memory_note": "Accepted England NAP after talks.",
                    })
                return json.dumps({
                    "thought_summary": "Hold borders",
                    "orders": [],
                    "diplomatic_messages": [
                        {"recipient": "mk_fact_england", "text": "England, state your intentions before winter."}
                    ],
                    "memory_update": {"current_goal": "Defend Scotland", "turn_note": "Held borders and hailed England"},
                })

            def close(self) -> None:
                self.closed = True
                self.is_alive = False

        created_sessions: list[FakeNativeSession] = []

        def make_native(*args, **kwargs):
            s = FakeNativeSession(*args, **kwargs)
            created_sessions.append(s)
            return s

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            state_path = root / "state.json"
            mem_path = root / "scotland.json"
            prompt_path = cfg.default_prompt_path("mk_fact_scotland")
            chat_dir = root / "chat"

            st4 = _sample_state()
            st4["turn"] = 4
            state_path.write_text(json.dumps(st4), encoding="utf-8")

            active_sessions: dict[str, pl.TurnSession] = {}
            turn_contexts: dict[str, dict] = {}

            with (
                mock.patch.object(pl, "send_codex_message", pl._ORIG_SEND_CODEX),
                mock.patch.object(pl.codex_client, "CodexSession", side_effect=make_native),
                mock.patch.object(rt, "_probe_live_recruit_pools", return_value={}),
                mock.patch.object(rt, "_probe_live_sieges", return_value=({}, {})),
                mock.patch.object(rt, "_probe_force_management", return_value=None),
                mock.patch.object(rt, "refresh_live_state"),
                mock.patch.object(rt, "submit_batches", return_value=[]),
            ):
                res4 = rt.run_faction_turn(
                    agent="codex",
                    faction_key="mk_fact_scotland",
                    player_faction_key="mk_fact_england",
                    state_file=state_path,
                    prompt_file=prompt_path,
                    memory_file=mem_path,
                    execute=True,
                    mid_turn=True,
                    strategic_review=False,
                    chat_dir=chat_dir,
                    chat_recipients={"mk_fact_england"},
                    active_sessions=active_sessions,
                    turn_contexts=turn_contexts,
                    session_timeout_s=1800.0,
                )

            # AI turn finished, initiated chat to England, and kept Turn 4 session open.
            self.assertEqual(len(created_sessions), 1)
            turn4_sess = created_sessions[0]
            self.assertFalse(turn4_sess.closed)
            self.assertIn("mk_fact_scotland", active_sessions)
            self.assertEqual(len(res4["diplomatic_messages"]), 1)
            eng_inbox = diplomatic_chat.messages(chat_dir, "mk_fact_england")
            self.assertEqual(len(eng_inbox), 1)
            self.assertIn("state your intentions", eng_inbox[0][1]["text"])
            diplomatic_chat.mark_read(chat_dir, eng_inbox)

            # Player moves an army on England's turn and sends a live message to Scotland.
            def fake_refresh_move():
                st_moved = _sample_state()
                st_moved["turn"] = 4
                st_moved["factions"][1]["characters"][0]["x"] = 143
                st_moved["factions"][1]["characters"][0]["y"] = 615
                state_path.write_text(json.dumps(st_moved), encoding="utf-8")

            diplomatic_chat.send(chat_dir, "mk_fact_england", "mk_fact_scotland", "We seek a non-aggression pact.")
            replies = wt.handle_pending_player_chat(
                agent="codex",
                faction_key="mk_fact_scotland",
                player_faction_key="mk_fact_england",
                prompt_file=prompt_path,
                memory_file=mem_path,
                state_file=state_path,
                chat_dir=chat_dir,
                active_sessions=active_sessions,
                turn_contexts=turn_contexts,
                refresh_state_fn=fake_refresh_move,
            )
            self.assertEqual(len(replies), 1)
            self.assertIn("Scotland hears your envoy", replies[0]["text"])
            # Same Turn 4 native session was reused and received the compact state delta (x=143).
            self.assertEqual(len(turn4_sess.prompts), 2)
            self.assertIn("STATE UPDATES SINCE YOUR LAST TURN", turn4_sess.prompts[1])
            self.assertIn('"x":143', turn4_sess.prompts[1])

            saved_mem = mem.load_memory(mem_path, "mk_fact_scotland")
            self.assertEqual(
                saved_mem["diplomatic_notes"],
                ["T4 (mk_fact_england): Considered truce with England if York is spared."],
            )

            # Native Attila offer hook also gets the conversation + live session!
            req_path = root / "diplomacy_request.json"
            req_path.write_text(json.dumps({
                "request_id": "dip-chat-1",
                "proposer": "mk_fact_england",
                "recipient": "mk_fact_scotland",
                "actions": "non_aggression_pact",
            }), encoding="utf-8")
            rpc_out = wt.handle_pending_diplomacy_request(
                agent="codex",
                faction_key="mk_fact_scotland",
                player_faction_key="mk_fact_england",
                prompt_file=prompt_path,
                memory_file=mem_path,
                state_file=state_path,
                rpc_dir=root,
                chat_dir=chat_dir,
                session=active_sessions["mk_fact_scotland"],
            )
            self.assertTrue(rpc_out["accept"])
            self.assertEqual(len(turn4_sess.prompts), 3)
            self.assertIn("We seek a non-aggression pact.", turn4_sess.prompts[2])

            # When Scotland's Turn 5 starts, Turn 4 session closes and Turn 5 gets chat + diplomatic_notes!
            st5 = _sample_state()
            st5["turn"] = 5
            state_path.write_text(json.dumps(st5), encoding="utf-8")
            with (
                mock.patch.object(rt.config, "ROLLING_SESSION_TURNS", 1),  # this test is about one session per turn
                mock.patch.object(pl, "send_codex_message", pl._ORIG_SEND_CODEX),
                mock.patch.object(pl.codex_client, "CodexSession", side_effect=make_native),
                mock.patch.object(rt, "_probe_live_recruit_pools", return_value={}),
                mock.patch.object(rt, "_probe_live_sieges", return_value=({}, {})),
                mock.patch.object(rt, "_probe_force_management", return_value=None),
                mock.patch.object(rt, "refresh_live_state"),
                mock.patch.object(rt, "submit_batches", return_value=[]),
            ):
                rt.run_faction_turn(
                    agent="codex",
                    faction_key="mk_fact_scotland",
                    player_faction_key="mk_fact_england",
                    state_file=state_path,
                    prompt_file=prompt_path,
                    memory_file=mem_path,
                    execute=True,
                    mid_turn=True,
                    strategic_review=False,
                    chat_dir=chat_dir,
                    chat_recipients={"mk_fact_england"},
                    active_sessions=active_sessions,
                    turn_contexts=turn_contexts,
                    session_timeout_s=1800.0,
                )

            self.assertTrue(turn4_sess.closed)
            self.assertEqual(len(created_sessions), 2)
            turn5_prompt = created_sessions[1].prompts[0]
            self.assertIn("diplomatic_court_chat", turn5_prompt)
            self.assertNotIn("diplomatic_player_chat", turn5_prompt)
            self.assertIn("We seek a non-aggression pact.", turn5_prompt)
            self.assertIn("Considered truce with England if York is spared.", turn5_prompt)
            active_sessions["mk_fact_scotland"].close()

            # Reloading to Turn 4 trims future Turn 5 diplomatic_notes cleanly.
            mem_check = mem.load_memory(mem_path, "mk_fact_scotland")
            mem.append_diplomatic_note(mem_check, "Future Turn 5 note", turn=5)
            mem.sync_memory_for_turn(mem_check, 5)
            self.assertFalse(any(n.startswith("T5") for n in mem_check["diplomatic_notes"]))

    def test_player_chat_recovers_after_expired_session_and_watcher_polls_chat(self) -> None:
        from ai_agent.faction_ai import diplomatic_chat

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chat_dir = root / "chat"
            state_path = root / "state.json"
            mem_path = root / "scotland.json"
            state_path.write_text(json.dumps(_sample_state()), encoding="utf-8")

            # Dead native session triggers transparent stateless recovery with full context & conversation.
            dead_session = pl.TurnSession(agent="codex", reuse_context=False)
            dead_session.close()
            self.assertFalse(dead_session.is_alive)
            with mock.patch.object(
                pl,
                "send_codex_message",
                return_value=json.dumps({"reply": "Recovered reply.", "memory_note": "Noted recovery."}),
            ) as mock_codex:
                recovered = pl.plan_player_chat_reply(
                    agent="codex",
                    personality_prompt="You lead Scotland.",
                    memory=mem.default_memory("mk_fact_scotland"),
                    briefing=br.build_briefing(_sample_state(), "mk_fact_scotland"),
                    counterpart="mk_fact_england",
                    conversation=[{"sender": "mk_fact_england", "recipient": "mk_fact_scotland", "text": "Hello?"}],
                    new_messages=[{"sender": "mk_fact_england", "recipient": "mk_fact_scotland", "text": "Hello?"}],
                    session=dead_session,
                )
            self.assertFalse(recovered["used_session"])
            self.assertEqual(recovered["reply"], "Recovered reply.")
            self.assertIn("CONVERSATION SO FAR", mock_codex.call_args.args[0])

            # Watcher loop polls player chat during hold wait and posts reply into chat_dir.
            diplomatic_chat.send(chat_dir, "mk_fact_england", "mk_fact_scotland", "Stand down at Berwick.")
            seen_turns: list[int] = []

            def wait_hold(_cid, *, tick_fn, **_kw):
                tick_fn()
                return {"status": "held", "hold_result": {"after": {"turn_number": 4}}}

            out = wt.watch_turns(
                agent="codex",
                faction_key="mk_fact_scotland",
                player_faction_key="mk_fact_england",
                state_file=state_path,
                memory_file=mem_path,
                chat_dir=chat_dir,
                once=True,
                lock_native_diplomacy=False,
                check_running=False,
                probe_fn=lambda _t: ({"turn_number": 4, "is_player_turn": True}, {}),
                arm_fn=lambda *_a, **_kw: ({"command_id": "hold-1"}, {}),
                wait_hold_fn=wait_hold,
                wait_phase_fn=lambda *_a, **_kw: {"status": "ready"},
                run_turn_fn=lambda **kw: (seen_turns.append(4), {"turn": 4})[1],
                release_fn=lambda *_a, **_kw: {"status": "executed"},
                refresh_state_fn=lambda: None,
                reply_chat_fn=lambda **_kw: {"reply": "Berwick stays Scottish.", "memory_note": "Refused England."},
            )
            self.assertEqual(out["status"], "completed")
            self.assertEqual(seen_turns, [4])
            eng_msgs = diplomatic_chat.messages(chat_dir, "mk_fact_england")
            self.assertEqual([m["text"] for _, m in eng_msgs], ["Berwick stays Scottish."])
            self.assertEqual(
                mem.load_memory(mem_path, "mk_fact_scotland")["diplomatic_notes"],
                ["T4 (mk_fact_england): Refused England."],
            )
            # Interactive helper resolves court shorthand cleanly.
            self.assertEqual(
                diplomatic_chat._resolve_court_name("wales", ["mk_fact_scotland", "mk_fact_wales"]),
                "mk_fact_wales",
            )

    def test_build_options_branch_dedup_busy_slots_and_prompt_debloat(self) -> None:
        # 1. Duplicate/wrong-branch buildings are excluded from upgrade options.
        db_buildings = {
            "mk_bld_itakingdoms_city_walled_3": {"level": 3, "create_cost": 9000},
            "mk_bld_itakingdoms_civic_major_palace_3": {"level": 3, "create_cost": 7500},
            "mk_bld_itakingdoms_civic_major_market_2": {"level": 2, "create_cost": 4500},
            "mk_bld_itakingdoms_civic_major_market_3": {"level": 3, "create_cost": 6500},
        }
        by_chain = {
            "mk_bch_itakingdoms_civic_major": [
                ("mk_bld_itakingdoms_civic_major_palace_3", db_buildings["mk_bld_itakingdoms_civic_major_palace_3"]),
                ("mk_bld_itakingdoms_civic_major_market_2", db_buildings["mk_bld_itakingdoms_civic_major_market_2"]),
                ("mk_bld_itakingdoms_civic_major_market_3", db_buildings["mk_bld_itakingdoms_civic_major_market_3"]),
            ]
        }
        reg = {
            "key": "att_reg_venetia_aquileia",
            "slots": [
                {"type": "primary", "has_building": True, "building": {"key": "mk_bld_itakingdoms_city_walled_3", "chain": "mk_bch_itakingdoms_castle"}},
                {"type": "secondary", "has_building": True, "building": {"key": "mk_bld_itakingdoms_civic_major_palace_3", "chain": "mk_bch_itakingdoms_civic_major"}},
                {"type": "secondary", "has_building": True, "building": {"key": "mk_bld_itakingdoms_civic_major_market_2", "chain": "mk_bch_itakingdoms_civic_major"}},
            ],
        }
        _, opts = br._build_region_slots_and_options(
            reg,
            treasury=20000,
            db_buildings=db_buildings,
            by_chain=by_chain,
            faction_secondary_chains=[],
            non_secondary_chains=set(),
        )
        self.assertEqual([o["building_key"] for o in opts], ["mk_bld_itakingdoms_civic_major_market_3"])

        # Busy slot filtering skips under-construction slots.
        _, opts_busy = br._build_region_slots_and_options(
            reg,
            treasury=20000,
            db_buildings=db_buildings,
            by_chain=by_chain,
            faction_secondary_chains=[],
            non_secondary_chains=set(),
            busy_slots={"att_reg_venetia_aquileia:2"},
        )
        self.assertEqual(opts_busy, [])

        # 2. _busy_slots persists for 4 turns (T..T+3), expires on T+4, and rolls back on reload.
        m = mem.default_memory("mk_fact_milan")
        m = mem.apply_memory_update(
            m,
            None,
            turn=2,
            order_results=[{
                "valid_orders": [{"type": "hold", "cqi": 83}, {"type": "recruit_unit", "cqi": 83}],
                "rejected_orders": [],
                "immediate_results": [
                    {"type": "construct_building", "ok": False, "message": "slot is already under construction (project=0x1)"},
                    {"type": "recruit_unit", "ok": True, "message": "queued unit=mk_mil_t1_spearmen"},
                ],
            }],
            new_busy_slots={"att_reg_liguria_mediolanum:2"},
        )
        self.assertEqual(mem.active_busy_slots(m, 2), {"att_reg_liguria_mediolanum:2"})
        self.assertEqual(mem.active_busy_slots(m, 3), {"att_reg_liguria_mediolanum:2"})
        self.assertEqual(mem.active_busy_slots(m, 5), {"att_reg_liguria_mediolanum:2"})
        self.assertEqual(mem.active_busy_slots(m, 6), set())
        prompt_mem = mem.memory_for_prompt(m)
        self.assertNotIn("_busy_slots", prompt_mem)
        self.assertEqual(prompt_mem["last_order_results"][0]["order_counts"], {"hold": 1, "recruit_unit": 1})
        self.assertEqual(len(prompt_mem["last_order_results"][0]["failures"]), 1)

        mem.sync_memory_for_turn(m, 2)
        self.assertEqual(mem.active_busy_slots(m, 2), set())

        # 3. Peaceful garrisoned faction omits ascii_map and distant trade partner omits allied_with/at_war_with.
        st_peace = _sample_state()
        st_peace["factions"][0]["at_war_with"] = []
        st_peace["factions"][0]["trading_with"] = ["mk_fact_far"]
        st_peace["factions"][0]["characters"][0]["in_settlement"] = True
        st_peace["factions"][0]["characters"][1]["in_settlement"] = True
        st_peace["factions"].append({
            "key": "mk_fact_far",
            "name": "Far Kingdom",
            "regions": ["att_reg_far"],
            "characters": [],
            "forces": [],
            "allied_with": ["mk_fact_england"],
            "at_war_with": ["mk_fact_wales"],
        })
        st_peace["regions"].append({
            "key": "att_reg_far",
            "name": "Far",
            "owner": "mk_fact_far",
            "x": 280,
            "y": 500,
            "adjacent": [],
            "slots": [],
        })
        tmap = TestTerrainMapAndSpatialAwareness()._make_sample_tmap()
        b_peace = br.build_briefing(st_peace, "mk_fact_scotland", terrain_map=tmap)
        self.assertNotIn("ascii_map", b_peace)
        far_fac = next(f for f in b_peace["notable_factions"] if f["key"] == "mk_fact_far")
        self.assertNotIn("allied_with", far_fac)
        self.assertNotIn("at_war_with", far_fac)

    def test_watch_turns_multi_faction_rpc_and_offer_routing(self) -> None:
        venice = "mk_fact_venice"
        milan = "mk_fact_milan"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cmd_path = root / "command.json"
            res_path = root / "result.json"
            state_path = root / "state.json"
            chat_dir = root / "chat"
            st = _sample_state()
            st["turn"] = 5
            st["factions"] = [
                {
                    "key": venice, "name": "Venice", "treasury": 5000,
                    "regions": [], "characters": [], "forces": [],
                    "at_war_with": [], "allied_with": [], "trading_with": [],
                },
                {
                    "key": milan, "name": "Milan", "treasury": 4000,
                    "regions": [], "characters": [], "forces": [],
                    "at_war_with": [], "allied_with": [], "trading_with": [],
                },
            ]
            st["regions"] = []
            state_path.write_text(json.dumps(st), encoding="utf-8")

            venice_prompt = root / "venice.txt"
            milan_prompt = root / "milan.txt"
            venice_prompt.write_text("Venice", encoding="utf-8")
            milan_prompt.write_text("Milan", encoding="utf-8")

            sent_cmds: list[dict] = []
            pop_calls = 0
            order_turns = iter([venice, milan])
            captured_offers_by_faction: dict[str, list[dict]] = {}
            rpc_models_seen: list[tuple[str, str]] = []

            def fake_write_command(cmd: dict, path: Path = cmd_path) -> Path:
                nonlocal pop_calls
                sent_cmds.append(cmd)
                act_type = (cmd.get("actions") or [{}])[0].get("type")
                rv = None
                if act_type == "pop_incoming_offers":
                    pop_calls += 1
                    rv = (
                        [
                            {"proposer": "mk_fact_other", "recipient": milan, "actions": "non_aggression_pact"},
                            {"proposer": "mk_fact_third", "recipient": venice, "actions": "trade_agreement"},
                        ]
                        if pop_calls == 1
                        else []
                    )
                res_path.write_text(json.dumps({
                    "command_id": cmd["command_id"],
                    "status": "executed",
                    "actions": [{"type": act_type, "ok": True, "message": "ok", "return_value": rv}],
                }), encoding="utf-8")
                return path

            def fake_wait_result(cmd_id: str, rpath: Path = res_path, **_kw) -> dict:
                return json.loads(rpath.read_text(encoding="utf-8"))

            def fake_respond_offer(**kwargs) -> dict:
                rpc_models_seen.append((kwargs["briefing"]["our_faction"]["key"], kwargs.get("model") or ""))
                return {"accept": True, "reason": "Chat agreed", "memory_note": "Trade agreed"}

            def fake_wait_any(pending: dict, **_kw) -> dict:
                key = next(order_turns)
                return {"status": "held", "faction_key": key, "hold_result": {"after": {"turn_number": 5}}}

            def fake_run_turn(*, faction_key: str, incoming_offers: list[dict] | None = None, **_kw) -> dict:
                captured_offers_by_faction[faction_key] = list(incoming_offers or [])
                if faction_key == milan:
                    (root / "diplomacy_request.json").write_text(json.dumps({
                        "request_id": "dip-live-1",
                        "proposer": milan,
                        "recipient": venice,
                        "actions": "trade_agreement",
                        "offer_gold": 250,
                        "demand_gold": 0,
                    }), encoding="utf-8")
                    deadline = time.monotonic() + 5.0
                    resp_file = root / "diplomacy_response.json"
                    while time.monotonic() < deadline and not resp_file.is_file():
                        time.sleep(0.02)
                    self.assertTrue(resp_file.is_file(), "Background RPC thread did not answer AI-to-AI offer")
                    resp_data = json.loads(resp_file.read_text(encoding="utf-8"))
                    self.assertEqual(resp_data["request_id"], "dip-live-1")
                    self.assertTrue(resp_data["accept"])
                return {"turn": 5}

            ai_map = {
                venice: cfg.AISettings("agy", "venice-model", "low"),
                milan: cfg.AISettings("agy", "milan-model", "low"),
            }
            with (
                mock.patch.dict(cfg.FACTION_AI, ai_map, clear=True),
                mock.patch.object(wt.sw_write, "write_command", side_effect=fake_write_command),
                mock.patch.object(wt.sw_write, "wait_for_result", side_effect=fake_wait_result),
            ):
                out = wt.watch_turns(
                    agent="agy",
                    model="default-model",
                    thinking="low",
                    faction_key=venice,
                    prompt_file=venice_prompt,
                    memory_file=root / f"{venice}.json",
                    state_file=state_path,
                    additional_factions={milan: (milan_prompt, root / f"{milan}.json")},
                    chat_dir=chat_dir,
                    max_turns=2,
                    lock_native_diplomacy=True,
                    check_running=False,
                    command_path=cmd_path,
                    result_path=res_path,
                    probe_fn=lambda _p: ({"turn_number": 5, "is_player_turn": True}, {}),
                    arm_fn=lambda k, **_kw: ({"command_id": f"{k}-5"}, {}),
                    wait_any_hold_fn=fake_wait_any,
                    wait_phase_fn=lambda *_a, **_kw: {"status": "ready"},
                    run_turn_fn=fake_run_turn,
                    release_fn=lambda *_a, **_kw: {"status": "executed"},
                    respond_offer_fn=fake_respond_offer,
                )

            self.assertEqual(out["status"], "completed")
            lock_actions = sent_cmds[0]["actions"]
            hook_act = next(a for a in lock_actions if a["type"] == "enable_diplomacy_hook")
            self.assertEqual(hook_act["faction_keys"], [venice, milan])
            self.assertEqual(rpc_models_seen, [(venice, "venice-model")])
            self.assertEqual([o["recipient"] for o in captured_offers_by_faction[venice]], [venice])
            self.assertEqual([o["recipient"] for o in captured_offers_by_faction[milan]], [milan])
            venice_mem = mem.load_memory(root / f"{venice}.json", venice)
            # An accepted offer waits for the game to confirm it (survives same-turn save reloads correctly).
            self.assertEqual(
                [(d["proposer"], d["actions"]) for d in venice_mem["accepted_offers_unconfirmed"]],
                [(milan, ["trade_agreement"])],
            )
            self.assertNotIn("ACCEPTED", json.dumps(venice_mem.get("recent_history")))

    def test_accepted_offer_is_confirmed_or_dropped_against_live_treaties(self) -> None:
        # Reproduces the reported bug: peace accepted, the player reloads a save from the same turn,
        # the game is at war again -> memory must say the deal is NOT in effect, never "peace signed".
        base = mem.default_memory("mk_fact_england")
        mem.note_accepted_offer(base, turn=12, proposer="mk_fact_france", actions=["peace"], note="War is too costly")
        self.assertIn("accepted_offers_unconfirmed", mem.memory_for_prompt(base))  # the model sees it as pending

        reloaded = copy.deepcopy(base)
        resolved = mem.reconcile_accepted_offers(
            reloaded, {"turn": 12, "our_faction": {"at_war_with": ["mk_fact_france"]}})
        self.assertEqual(resolved[0]["outcome"], "not_in_effect")
        self.assertIn("NOT in effect", reloaded["recent_history"][-1])
        self.assertEqual(reloaded["accepted_offers_unconfirmed"], [])
        self.assertNotIn("accepted_offers_unconfirmed", mem.memory_for_prompt(reloaded))  # empty -> hidden

        kept = copy.deepcopy(base)
        resolved = mem.reconcile_accepted_offers(kept, {"turn": 12, "our_faction": {"at_war_with": []}})
        self.assertEqual(resolved[0]["outcome"], "confirmed")
        self.assertIn("confirmed in effect", kept["recent_history"][-1])

        # It runs automatically as part of each turn's observations.
        observed = mem.record_turn_observations(
            copy.deepcopy(base), {"turn": 12, "our_faction": {"at_war_with": ["mk_fact_france"]}}, turn=12)
        self.assertIn("NOT in effect", " ".join(observed["recent_history"]))

    def test_accepted_offer_rollback_prunes_future_offers_and_waits_for_peace_readback(self) -> None:
        memory = mem.default_memory("mk_fact_england")
        def offer(turn: int, proposer: str) -> None:
            mem.note_accepted_offer(memory, turn=turn, proposer=proposer, actions=["peace"], note="accepted")

        # Diplomacy may be answered while the last planned AI turn is still much earlier.
        memory["last_turn"] = 2
        offer(4, "mk_fact_france")
        offer(5, "mk_fact_scotland")
        self.assertTrue(mem.sync_memory_for_turn(memory, 4))
        self.assertEqual(mem.reconcile_accepted_offers(memory, {"turn": 4, "our_faction": {}}), [])
        pending = memory["accepted_offers_unconfirmed"]
        self.assertEqual([deal["proposer"] for deal in pending], ["mk_fact_france"])
        result = mem.reconcile_accepted_offers(
            memory, {"turn": 4, "notable_factions": [{"key": "mk_fact_france", "relation": "neutral"}]})
        self.assertEqual(result[0]["outcome"], "confirmed")
        self.assertEqual(memory["accepted_offers_unconfirmed"], [])

    def test_governor_garrisons_winter_zones_and_locked_slot_chain(self) -> None:
        # 1. Governor garrison (is_general=True, upkeep=0, is_garrison=True) excluded from mobile armies,
        #    while horde force (upkeep=0, is_garrison=False) is kept, and governor roster feeds land_garrison.
        st = _sample_state()
        st["season"] = 3
        st["climate_phase_index"] = 0
        # Move Scotland southern to Mediterranean latitude (y=444) to test winter zone filtering
        st["regions"][0]["y"] = 444
        st["regions"][0]["governor_cqi"] = 900
        st["regions"][1]["y"] = 380
        st["factions"][0]["characters"][0]["y"] = 444
        st["factions"][0]["characters"][1]["y"] = 444
        st["factions"][0]["characters"].append({
            "cqi": 900, "forename": "Pagano", "is_general": True, "is_colonel": False,
            "in_settlement": True, "region": "att_reg_eildon", "x": 118, "y": 444,
            "movement_percent": 0, "turns_in_enemy_regions": 0,
        })
        st["factions"][0]["forces"].append({
            "force_cqi": 901, "general_cqi": 900, "is_army": True, "is_navy": False,
            "is_garrison": True, "garrison_region": "att_reg_eildon", "upkeep": 0,
            "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT",
            "units": [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0}] * 6,
        })
        st["factions"][0]["forces"][0]["upkeep"] = 1200
        st["factions"][0]["forces"][1]["upkeep"] = 1200
        # Add a free-upkeep horde force (is_garrison=False)
        st["factions"][0]["characters"].append({
            "cqi": 902, "forename": "Khan", "is_general": True, "is_colonel": False,
            "in_settlement": False, "x": 125, "y": 444, "movement_percent": 0,
        })
        st["factions"][0]["forces"].append({
            "force_cqi": 903, "general_cqi": 902, "is_army": True, "is_navy": False,
            "is_garrison": False, "upkeep": 0, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT",
            "units": [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0}],
        })
        st["recent_events"] = [
            {"event": "FactionTurnStart", "faction": "mk_fact_england", "turn": 4},
            {"event": "FactionTurnEnd", "faction": "mk_fact_england", "turn": 4},
            {"event": "FactionLeaderDeclaresWar", "faction": "mk_fact_england", "other_faction": "mk_fact_scotland", "turn": 4},
        ]
        # Lock slot 1 in eildon -> slot 2 (another empty secondary slot) should also be skipped!
        st["regions"][0]["slots"].append({"type": "secondary", "has_building": False})
        b = br.build_briefing(
            st,
            "mk_fact_scotland",
            locked_slots={"att_reg_eildon:1": "mk_bld_weskingdoms_castle_1"},
        )
        army_cqis = {a["cqi"] for a in b["our_faction"]["armies"]}
        self.assertNotIn(900, army_cqis)
        self.assertIn(902, army_cqis)
        # Southern latitude (y=444, climate=0) omits is_winter and winter_attrition_risk
        self.assertNotIn("is_winter", b)
        arm38 = next(a for a in b["our_faction"]["armies"] if a["cqi"] == 38)
        self.assertNotIn("winter_attrition_risk", arm38)
        # Locked slot 1 stops empty slot 2 speculation too
        eildon_new = [o for o in b["our_faction"]["regions"][0]["build_options"] if o["kind"] == "new_building"]
        self.assertEqual(eildon_new, [])
        # FactionTurnStart/FactionTurnEnd filtered out
        self.assertEqual([e["event"] for e in b["recent_events"]], ["FactionLeaderDeclaresWar"])
        # Cold climate (climate_phase_index=1 -> threshold 420) activates winter zone for y=444!
        st["climate_phase_index"] = 1
        b_cold = br.build_briefing(st, "mk_fact_scotland")
        self.assertTrue(b_cold["is_winter"])
        arm38_cold = next(a for a in b_cold["our_faction"]["armies"] if a["cqi"] == 38)
        self.assertTrue(arm38_cold["winter_attrition_risk"])

    def test_winter_map_overlay_grouped_units_and_declined_deal_expiry(self) -> None:
        # 1. Unified '!' attrition overlay marks cold winter latitudes AND year-round desert/swamp CGT tiles.
        tmap = tm.TerrainMap(width=40, height=500, tiles=tm.array.array("H", [tm.BIT_LAND_PASSABLE] * (40 * 500)))
        win_brief = {
            "season": 3,
            "climate_phase_index": 0,
            "our_faction": {
                "regions": [{"key": "r1", "name": "Vienna", "x": 20, "y": 480}],
                "armies": [{"cqi": 10, "general": "Leopold", "x": 20, "y": 480, "can_move": True}],
            },
            "notable_factions": [],
        }
        wmap = tm.render_briefing_maps(tmap, win_brief, "mk_fact_austria")
        self.assertIn("!", wmap)
        self.assertIn("!=attrition land", wmap)
        self.assertIn("On `!` attrition tiles", pl.build_turn_prompt("Be brief.", {}, {**win_brief, "ascii_map": wmap}))

        south_brief = {
            "season": 3,
            "climate_phase_index": 0,
            "our_faction": {
                "regions": [{"key": "r2", "name": "Milan", "x": 20, "y": 440}],
                "armies": [{"cqi": 11, "general": "Manuele", "x": 20, "y": 440, "can_move": True}],
            },
            "notable_factions": [],
        }
        smap = tm.render_briefing_maps(tmap, south_brief, "mk_fact_milan")
        self.assertNotIn("!=attrition land", smap)

        # Desert/swamp CGT marks '!' even in summer (season=1).
        desert_tiles = tm.array.array("H", [tm.BIT_LAND_PASSABLE | tm.CGT_DESERT] * (40 * 500))
        tmap_des = tm.TerrainMap(width=40, height=500, tiles=desert_tiles)
        sum_brief = {**south_brief, "season": 1}
        dmap = tm.render_briefing_maps(tmap_des, sum_brief, "mk_fact_milan")
        self.assertIn("!", dmap)
        self.assertIn("!=attrition land", dmap)
        self.assertIn("On `!` attrition tiles", pl.build_turn_prompt("Be brief.", {}, {**sum_brief, "ascii_map": dmap}))

        # Prompt-only notable_factions compaction toggle (True=compact, False=full backup).
        rich_brief = {
            "turn": 12,
            "our_faction": {"regions": [], "armies": []},
            "notable_factions": [
                {
                    "key": "mk_fact_croatia",
                    "relation": "neutral",
                    "region_count": 2,
                    "distance_to_us": 9.2,
                    "power_rank": 28,
                    "attitude": 7,
                    "can_trade": True,
                    "treaties_with_us": [],
                    "at_war_with": ["mk_fact_wallachia"],
                    "allied_with": [],
                    "nearby_regions": [
                        {
                            "key": "att_reg_dalmatia_salona",
                            "name": "Split",
                            "x": 374,
                            "y": 411,
                            "garrison_unit_count": 20,
                            "distance_to_us": 9.2,
                            "land_garrison": {"unit_count": 20, "avg_strength_pct": 100.0, "estimated_known_men": 1320},
                            "is_walled": True,
                            "has_port": True,
                            "is_adjacent_to_us": True,
                        }
                    ],
                    "nearby_armies": [
                        {
                            "cqi": 1082,
                            "name": "Vukan",
                            "x": 374,
                            "y": 411,
                            "stance": "DEFAULT",
                            "unit_count": 20,
                            "avg_strength_pct": 100.0,
                            "role_summary": {"cavalry": 4, "inf_melee": 14, "inf_ranged": 2},
                            "distance_to_us": 9.2,
                            "tier_summary": {"t1": 20},
                            "army_value": 11873,
                            "avg_unit_cost": 594,
                            "men": 2720,
                            "region_key": "att_reg_dalmatia_salona",
                            "region_name": "Split",
                        }
                    ],
                },
                {
                    "key": "mk_fact_schwyz",
                    "relation": "neutral",
                    "region_count": 2,
                    "distance_to_us": 79.8,
                    "power_rank": 37,
                    "attitude": 5,
                    "can_trade": False,
                    "treaties_with_us": [],
                    "at_war_with": [],
                    "allied_with": [],
                },
            ],
        }
        orig_flag = pl.config.COMPACT_NOTABLE_FACTIONS
        try:
            pl.config.COMPACT_NOTABLE_FACTIONS = True
            p_comp = pl.build_turn_prompt("Be brief.", {}, rich_brief)
            self.assertIn('"tactical"', p_comp)
            self.assertIn('|gar=20u/1320m', p_comp)
            self.assertIn('|4cav/14inf/2rng', p_comp)
            self.assertIn("mk_fact_schwyz|neutral|2r|d=79.8|rk=37|att=+5(neutral)", p_comp)
            self.assertEqual(len(rich_brief["notable_factions"]), 2)
            self.assertIn("nearby_regions", rich_brief["notable_factions"][0])

            pl.config.COMPACT_NOTABLE_FACTIONS = False
            p_full = pl.build_turn_prompt("Be brief.", {}, rich_brief)
            self.assertIn('"nearby_regions"', p_full)
            self.assertNotIn('"tactical"', p_full)
            self.assertLess(len(p_comp), len(p_full))
        finally:
            pl.config.COMPACT_NOTABLE_FACTIONS = orig_flag

        # Prompt-only our_faction compaction toggle (slots + healthy unit cards).
        orig_our_flag = pl.config.COMPACT_OUR_FACTION
        try:
            st_u = _sample_state()
            st_u["factions"][0]["forces"][0]["units"] = [
                {"index": 0, "cqi": 100, "key": "mk_sco_t1_king", "strength_pct": 100.0, "unit_commander_cqi": 38},
                {"index": 1, "cqi": 101, "key": "mk_sco_t1_pikemen", "strength_pct": 100.0},
                {"index": 2, "cqi": 102, "key": "mk_sco_t1_pikemen", "strength_pct": 100.0},
                {"index": 3, "cqi": 103, "key": "mk_sco_t1_archers", "strength_pct": 72.5},
            ]
            b_our = br.build_briefing(st_u, "mk_fact_scotland")
            pl.config.COMPACT_OUR_FACTION = True
            p_our_comp = pl.build_turn_prompt("Be brief.", {}, b_our)
            self.assertIn("0:primary:mk_bld_weskingdoms_castle_1", p_our_comp)
            self.assertNotIn('"cqis"', p_our_comp)
            self.assertIn('"3:mk_sco_t1_archers@72.5%"', p_our_comp)
            self.assertIsInstance(b_our["our_faction"]["regions"][0]["slots"][0], dict)
            pl.config.COMPACT_OUR_FACTION = False
            p_our_full = pl.build_turn_prompt("Be brief.", {}, b_our)
            self.assertIn('"slot_index":0', p_our_full)
            self.assertLess(len(p_our_comp), len(p_our_full))
        finally:
            pl.config.COMPACT_OUR_FACTION = orig_our_flag

        # 2. Grouped unit cards compact repeated units while executor validates indices/keys/cqis.
        st = _sample_state()
        st["factions"][0]["forces"][0]["units"] = [
            {"index": 0, "cqi": 100, "key": "mk_sco_t1_king", "strength_pct": 100.0, "unit_commander_cqi": 38},
            {"index": 1, "cqi": 101, "key": "mk_sco_t1_pikemen", "strength_pct": 100.0},
            {"index": 2, "cqi": 102, "key": "mk_sco_t1_pikemen", "strength_pct": 100.0},
            {"index": 3, "cqi": 103, "key": "mk_sco_t1_pikemen", "strength_pct": 100.0},
            {"index": 4, "cqi": 104, "key": "mk_sco_t1_archers", "strength_pct": 75.0},
        ]
        bg = br.build_briefing(st, "mk_fact_scotland")
        cards = bg["our_faction"]["armies"][0]["units"]
        self.assertEqual(len(cards), 3)
        self.assertEqual(cards[1], {"key": "mk_sco_t1_pikemen", "count": 3, "indices": [1, 2, 3], "pct": 100.0, "cqis": [101, 102, 103]})
        valid_d, rej_d = ex.validate_orders(
            [
                {"type": "disband_unit", "cqi": 38, "unit_indices": [2, 3]},
                {"type": "disband_unit", "cqi": 41, "unit_cqis": [999]},
            ],
            bg,
        )
        self.assertEqual(len(valid_d), 1)
        self.assertEqual(valid_d[0]["unit_indices"], [2, 3])
        self.assertEqual(len(rej_d), 1)

        # 3. Old declined_deals expire after >10 turns while long-term milestones stay intact.
        m = mem.default_memory("mk_fact_venice")
        m["milestones"] = ["T2: Won major battle"]
        m["declined_deals"] = {
            "mk_fact_hungary:trade_agreement": {"last_turn": 4, "max_gold": 0, "fails": 2},
            "mk_fact_croatia:non_aggression_pact": {"last_turn": 12, "max_gold": 300, "fails": 1},
        }
        m2 = mem.apply_memory_update(m, {"turn_note": "Steady"}, turn=16)
        self.assertNotIn("mk_fact_hungary:trade_agreement", m2["declined_deals"])
        self.assertIn("mk_fact_croatia:non_aggression_pact", m2["declined_deals"])
        self.assertEqual(m2["milestones"], ["T2: Won major battle"])

    def test_failed_build_upgrade_cooldown_and_queued_attack_no_false_siege_followup(self) -> None:
        # 1. Failed construct_building upgrade cools down (reg_key:bkey) in busy_slots without locking the occupied slot.
        acks = [{
            "status": "error",
            "actions": [{
                "type": "construct_building",
                "ok": False,
                "message": "engine rejected construction for mk_bld_itakingdoms_agriculture_grain_3",
                "after": {"slot": {"region_key": "att_reg_eildon", "slot_index": 0, "slot_name": "att_reg_eildon:0", "has_building": True}},
            }],
        }]
        orders = [{"type": "construct_building", "region_key": "att_reg_eildon", "slot_index": 0, "building_key": "mk_bld_itakingdoms_agriculture_grain_3", "cost": 4500}]
        succ, fail, locked, busy = rt._collect_build_outcomes(acks, orders, {})
        self.assertEqual(succ, [])
        self.assertEqual(len(fail), 1)
        self.assertEqual(locked, {})
        self.assertIn("att_reg_eildon:mk_bld_itakingdoms_agriculture_grain_3", busy)

        st = _sample_state()
        b_filtered = br.build_briefing(st, "mk_fact_scotland", busy_slots={"att_reg_eildon:mk_bld_weskingdoms_castle_2"})
        eildon_opts = next(r["build_options"] for r in b_filtered["our_faction"]["regions"] if r["key"] == "att_reg_eildon")
        self.assertNotIn("mk_bld_weskingdoms_castle_2", [o["building_key"] for o in eildon_opts])

        # 2. Queued attack (queued=true) does not trigger post_combat_or_siege follow-up mid-turn.
        b_cur = br.build_briefing(st, "mk_fact_scotland")
        trigs, _delta = rt._assess_step_and_build_delta(
            prev_briefing=b_cur,
            next_briefing=b_cur,
            step_valid=[{"type": "attack_settlement", "cqi": 38, "target_region_key": "att_reg_eboracum"}],
            step_rejected=[],
            step_acks=[{"status": "executed", "actions": [{"type": "attack", "ok": True, "message": "target=faction:mk_fact_england queued=true ret=nil"}]}],
            step_imm=[],
            succeeded_builds=[],
            failed_builds=[],
            failed_repairs=[],
            deal_outcomes=[],
            retry_failed_builds=False,
            live_refreshed=True,
        )
        self.assertNotIn("post_combat_or_siege", trigs)

        # 3. Repeated unconfirmed sailing/marching entries for same army+target coalesce in combat_history.
        m_sea = mem.default_memory("mk_fact_venice")
        for t in (21, 22, 23):
            m_sea = mem.apply_memory_update(
                m_sea,
                None,
                turn=t,
                combat_updates=[{
                    "turn": t,
                    "army_cqi": 118,
                    "army": "Jacopo",
                    "battle_result": "unconfirmed",
                    "target_region": "att_reg_cilicia_myra",
                    "target": "Attaleia",
                    "owner_after": "mk_fact_seljuks",
                    "captured": False,
                    "owner_unchanged": True,
                    "moved_closer": True,
                }],
            )
        self.assertEqual(len(m_sea["combat_history"]), 1)
        self.assertEqual(m_sea["combat_history"][0]["turn"], 23)
        # Confirmed victory stays alongside other real battles and cleans stale transit row.
        m_sea = mem.apply_memory_update(
            m_sea,
            None,
            turn=24,
            combat_updates=[{
                "turn": 24,
                "army_cqi": 118,
                "army": "Jacopo",
                "battle_result": "victory",
                "target_region": "att_reg_cilicia_myra",
                "captured": True,
            }],
        )
        self.assertEqual(len(m_sea["combat_history"]), 1)
        self.assertEqual(m_sea["combat_history"][0]["battle_result"], "victory")

    def test_multi_merge_units_ai_offer_peace_far_siege_and_8turn_build_cooldown(self) -> None:
        # 1. Multiple non-overlapping merge_units + hold/move on same army succeed; overlapping merge indices rejected.
        st = _sample_state()
        st["factions"][0]["forces"][0]["units"] = [
            {"index": 0, "cqi": 100, "key": "mk_sco_t1_king", "strength_pct": 100.0, "unit_commander_cqi": 38},
            {"index": 1, "cqi": 101, "key": "mk_sco_t1_pikemen", "strength_pct": 50.0},
            {"index": 2, "cqi": 102, "key": "mk_sco_t1_pikemen", "strength_pct": 50.0},
            {"index": 3, "cqi": 103, "key": "mk_sco_t1_archers", "strength_pct": 40.0},
            {"index": 4, "cqi": 104, "key": "mk_sco_t1_archers", "strength_pct": 40.0},
        ]
        brief = br.build_briefing(st, "mk_fact_scotland")
        v_m, r_m = ex.validate_orders(
            [
                {"type": "merge_units", "cqi": 38, "unit_indices": [1, 2]},
                {"type": "merge_units", "cqi": 38, "unit_indices": [3, 4]},
                {"type": "hold", "cqi": 38},
                {"type": "merge_units", "cqi": 38, "unit_indices": [1, 2]},
            ],
            brief,
        )
        self.assertEqual([o["type"] for o in v_m], ["merge_units", "merge_units", "hold"])
        self.assertEqual(len(r_m), 1)
        self.assertIn("duplicate merge_units", r_m[0]["reason"])

        # 2. AI-target offer_peace routes through propose_deal ("peace") instead of force_make_peace.
        brief_ai_war = br.build_briefing(st, "mk_fact_scotland")
        brief_ai_war["player_faction_key"] = "mk_fact_other_human"
        brief_ai_war["our_faction"]["at_war_with"] = ["mk_fact_england"]
        v_p, r_p = ex.validate_orders([{"type": "offer_peace", "target_faction_key": "mk_fact_england"}], brief_ai_war)
        self.assertEqual(r_p, [])
        batches_p = ex.build_state_writer_batches(v_p, "mk_fact_scotland", mid_turn=True)
        act_types_p = [a["type"] for b in batches_p for a in b["actions"]]
        self.assertEqual(act_types_p, ["propose_deal"])
        self.assertEqual(batches_p[0]["actions"][0]["actions"], "peace")
        outcomes_p = rt._collect_deal_outcomes(
            [{"status": "error", "actions": [{"type": "propose_deal", "ok": False, "message": "ai_evaluated outcome=2 accepted=false actions=peace"}]}],
            v_p,
        )
        self.assertEqual(outcomes_p[0]["actions"], ["peace"])
        self.assertTrue(outcomes_p[0]["rejected_by_target"])

        # 3. Far (>25 tiles) or already-besieged walled attack skips siege_followup batch bundling.
        st_far = _sample_state()
        for reg in st_far["regions"]:
            if reg["key"] == "att_reg_eboracum":
                reg["x"], reg["y"] = 200, 614
                reg["slots"] = [{"slot_index": 0, "building": {"key": "mk_bld_weskingdoms_castle_2"}}]
        b_far = br.build_briefing(st_far, "mk_fact_scotland")
        v_far, _ = ex.validate_orders([{"type": "attack_settlement", "cqi": 38, "target_region_key": "att_reg_eboracum"}], b_far)
        batches_far = ex.build_state_writer_batches(v_far, "mk_fact_scotland", mid_turn=True)
        self.assertEqual([a["type"] for b in batches_far for a in b["actions"]], ["attack"])

        # 4. Rejected building keys cool down for 8 turns (T..T+7) vs 4 turns (T..T+3) for numeric slots.
        m_cd = mem.apply_memory_update(
            mem.default_memory("mk_fact_milan"),
            None,
            turn=10,
            new_busy_slots={"att_reg_liguria_mediolanum:2", "att_reg_liguria_mediolanum:mk_bld_grain_3"},
        )
        self.assertEqual(mem.active_busy_slots(m_cd, 13), {"att_reg_liguria_mediolanum:2", "att_reg_liguria_mediolanum:mk_bld_grain_3"})
        self.assertEqual(mem.active_busy_slots(m_cd, 17), {"att_reg_liguria_mediolanum:mk_bld_grain_3"})
        self.assertEqual(mem.active_busy_slots(m_cd, 18), set())

    def test_upkeep_exposure_descending_merge_and_skipped_trade_followup_refresh(self) -> None:
        # 1. our_faction exposes army upkeep and total_army_upkeep + trade_route_limit_reached.
        st = _sample_state()
        st["factions"][0]["trade_value"] = 900
        st["factions"][0]["trade_route_limit_reached"] = True
        st["factions"][0]["forces"][0]["upkeep"] = 1250
        st["factions"][0]["forces"][0]["units"] = [
            {"index": 0, "cqi": 100, "key": "mk_sco_t1_king", "strength_pct": 100.0, "unit_commander_cqi": 38},
            {"index": 1, "cqi": 101, "key": "mk_sco_t1_pikemen", "strength_pct": 50.0},
            {"index": 2, "cqi": 102, "key": "mk_sco_t1_pikemen", "strength_pct": 50.0},
            {"index": 3, "cqi": 103, "key": "mk_sco_t1_archers", "strength_pct": 40.0},
            {"index": 4, "cqi": 104, "key": "mk_sco_t1_archers", "strength_pct": 40.0},
        ]
        b = br.build_briefing(st, "mk_fact_scotland")
        self.assertEqual(b["our_faction"]["total_army_upkeep"], 1250)
        self.assertEqual(b["our_faction"]["trade_value"], 900)
        self.assertTrue(b["our_faction"]["trade_route_limit_reached"])
        arm38 = next(a for a in b["our_faction"]["armies"] if a["cqi"] == 38)
        self.assertEqual(arm38["upkeep"], 1250)

        # 2. Multiple merge_units on the same cqi are sorted descending by unit_indices in batches.
        v_m, _ = ex.validate_orders(
            [
                {"type": "merge_units", "cqi": 38, "unit_indices": [1, 2]},
                {"type": "merge_units", "cqi": 38, "unit_indices": [3, 4]},
            ],
            b,
        )
        batches_m = ex.build_state_writer_batches(v_m, "mk_fact_scotland", mid_turn=True)
        merge_indices = [a["unit_indices"] for a in batches_m[0]["actions"] if a["type"] == "merge_units"]
        self.assertEqual(merge_indices, [[3, 4], [1, 2]])

        # 3. Routine 0-gold rejected/unavailable trade_agreement records declined_deals WITHOUT deal_followup or live re-dump.
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            sp = td_path / "state.json"
            mp = td_path / "mem.json"
            st["factions"][0]["treasury"] = 2000
            st["factions"][0]["trade_route_limit_reached"] = False
            st["factions"][0]["verified_trade_partners"] = ["mk_fact_england"]
            st["factions"][0]["at_war_with"] = []
            st["factions"][1]["at_war_with"] = []
            sp.write_text(json.dumps(st), encoding="utf-8")
            m0 = mem.default_memory("mk_fact_scotland")
            m0["_prev_snapshot"] = {"treasury": 2500}
            mem.save_memory(mp, m0)

            seen_prompts: list[str] = []
            plan = {
                "thought_summary": "Try trade",
                "orders": [{"type": "propose_deal", "target_faction_key": "mk_fact_england", "actions": ["trade_agreement"]}],
                "memory_update": {"turn_note": "Trade attempt"},
            }
            refresh_calls = {"n": 0}

            def fake_refresh():
                refresh_calls["n"] += 1

            with (
                mock.patch.object(pl, "send_codex_message", side_effect=lambda p, **_kw: (seen_prompts.append(p), json.dumps(plan))[1]),
                mock.patch.object(rt, "refresh_live_state", side_effect=fake_refresh),
                mock.patch.object(rt, "submit_batches", return_value=[{"status": "error", "actions": [{"type": "propose_deal", "ok": False, "message": "diplomatic action type=0 unavailable or blocked (avail=0 blocked=0 added=0/1)"}]}]),
                mock.patch.object(rt, "_probe_live_recruit_pools", return_value={}),
                mock.patch.object(rt, "_probe_live_sieges", return_value=({}, {})),
                mock.patch.object(rt, "_probe_force_management", return_value=None),
            ):
                out = rt.run_faction_turn(
                    agent="codex",
                    state_file=sp,
                    memory_file=mp,
                    refresh_state=True,
                    execute=True,
                    mid_turn=True,
                    strategic_review=False,
                )
            self.assertEqual(out["steps_executed"], 1)
            self.assertEqual(refresh_calls["n"], 1)  # skipped intra-turn Step 1->2 state dump!
            self.assertEqual(out["followup_triggers"], [])
            self.assertIn('"treasury_change_last_turn":-500', seen_prompts[0])
            self.assertIn("mk_fact_england:trade_agreement", out["updated_memory"]["declined_deals"])

    def test_war_nearby_radius_astar_routing_and_step2_commit_lock(self) -> None:
        # 1. War-front scouting buffer: 80-tile reserve visible for war target, hidden for neutral
        st = _sample_state()
        # Scotland vanguard (cqi 38) is at (142, 617); place England (at war) reserve at dist=80 and Abbasids (neutral) at dist=80
        st["factions"][1]["characters"].append({"cqi": 49, "forename": "PercyReserve", "x": 142, "y": 537, "force_cqi": 49})
        st["factions"][1]["forces"].append({"force_cqi": 49, "general_cqi": 49, "is_army": True, "is_garrison": False, "is_navy": False, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0}]})
        st["factions"][2]["characters"] = [{"cqi": 95, "forename": "FarNeutral", "x": 222, "y": 617, "force_cqi": 95}]
        st["factions"][2]["forces"] = [{"force_cqi": 95, "general_cqi": 95, "is_army": True, "is_garrison": False, "is_navy": False, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0}]}]
        brief = br.build_briefing(st, "mk_fact_scotland", respect_fog_of_war=False)
        nf_by_key = {f["key"]: f for f in brief["notable_factions"]}
        self.assertIn(49, {a["cqi"] for a in nf_by_key["mk_fact_england"]["nearby_armies"]})
        self.assertEqual(nf_by_key["mk_fact_abbasids"].get("nearby_armies", []), [])

        # 2. A* destination snapping + mountain ridge bypass routing in executor
        w, h = 40, 40
        tiles = array.array("H", [tm.CGT_PLAINS | tm.BIT_LAND_PASSABLE] * (w * h))
        for my in range(5, 25):
            tiles[my * w + 20] = tm.CGT_MOUNTAIN
        tmap = tm.TerrainMap(width=w, height=h, tiles=tiles)
        route_brief = {
            "turn": 1,
            "player_faction_key": "mk_fact_england",
            "our_faction": {
                "key": "mk_fact_scotland",
                "treasury": 2000,
                "regions": [],
                "armies": [{"cqi": 38, "x": 15, "y": 15, "can_move": True, "movement_remaining_pct": 100, "stance": "DEFAULT", "units": []}],
                "at_war_with": [],
            },
            "notable_factions": [],
        }
        # Requested destination (20, 15) is on mountain; route must snap & route around y=4 or y=25
        valid, rejected = ex.validate_orders(
            [{"type": "move_army", "cqi": 38, "x": 20, "y": 15}],
            route_brief,
            terrain_map=tmap,
        )
        self.assertEqual(rejected, [])
        self.assertEqual(valid[0]["requested_xy"], [20, 15])
        self.assertTrue(len(valid[0]["waypoints"]) >= 1)
        wx, wy = valid[0]["x"], valid[0]["y"]
        self.assertTrue(tmap.is_land_passable(wx, wy))
        self.assertFalse(wx == 20 and 5 <= wy <= 24)
        batches = ex.build_state_writer_batches(valid, "mk_fact_scotland", mid_turn=True)
        move_acts = [a for b in batches for a in b.get("actions", []) if a.get("type") == "move_to"]
        self.assertGreaterEqual(len(move_acts), 1)
        self.assertFalse(move_acts[0]["queued"])
        if len(move_acts) > 1:
            self.assertTrue(move_acts[1]["queued"])

        # 3. Same-turn Step-1 -> Step-2 commit lock suppresses contradicting retreat when no new enemies spotted
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            sp = td_path / "state.json"
            mp = td_path / "memory.json"
            s0 = _sample_state()
            s0["db_buildings"]["mk_bld_infra_roads_1"] = {"chain": "mk_bch_infra_roads", "level": 0, "create_cost": 1000, "create_time": 1}
            # Enable both armies to move on Step 1 (Attila movement_percent=0 -> 100% remaining)
            s0["factions"][0]["forces"][1]["stance"] = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT"
            s0["factions"][0]["characters"][0].update(x=140, y=612, movement_percent=0)
            s0["factions"][0]["characters"][2].update(x=140, y=613, movement_percent=0)
            s1 = copy.deepcopy(s0)
            # CQI 41 advances cleanly from (140,613) -> (141,612); failed build triggers build_or_repair_retry in Step 2
            s1["factions"][0]["characters"][2].update(x=141, y=612, movement_percent=30)
            s1["factions"][0]["treasury"] = 2500
            b0 = br.build_briefing(s0, "mk_fact_scotland")
            b1 = br.build_briefing(s1, "mk_fact_scotland")
            sp.write_text(json.dumps(s0), encoding="utf-8")

            step_plans = [
                json.dumps(
                    {
                        "thought_summary": "Attack York with 38, support with 41, construct building",
                        "orders": [
                            {"type": "attack_settlement", "cqi": 38, "target_region_key": "att_reg_eboracum"},
                            {"type": "move_army", "cqi": 41, "x": 141, "y": 612},
                            {"type": "construct_building", "region_key": "att_reg_eildon", "slot_index": 1, "building_key": "mk_bld_infra_roads_1"},
                        ],
                    }
                ),
                json.dumps(
                    {
                        "thought_summary": "Move 41 on in Step 2, it still has movement left",
                        "orders": [{"type": "move_army", "cqi": 41, "x": 144, "y": 620}],
                    }
                ),
            ]
            def acknowledge(batches, **_kwargs):
                return [
                    {
                        "status": "partial_error",
                        "actions": [
                            {"type": action["type"], "index": index, "ok": action["type"] != "construct_building",
                             "message": "queued=true" if action["type"] == "attack" else ""}
                            for index, action in enumerate(batch["actions"], start=1)
                        ],
                    }
                    for batch in batches
                ]
            seen_prompts: list[str] = []
            snaps = [(s0, b0, True), (s1, b1, True)]
            with (
                mock.patch.object(pl, "send_codex_message", side_effect=lambda p, **_kw: (seen_prompts.append(p), step_plans[len(seen_prompts) - 1])[1]),
                mock.patch.object(rt, "_load_and_probe_briefing", side_effect=snaps),
                mock.patch.object(rt, "submit_batches", side_effect=acknowledge),
                mock.patch.object(rt, "read_move_positions", return_value=({}, None)),
            ):
                out = rt.run_faction_turn(
                    agent="codex",
                    state_file=sp,
                    memory_file=mp,
                    refresh_state=True,
                    execute=True,
                    mid_turn=True,
                    max_steps=2,
                    strategic_review=False,
                )
            self.assertEqual(out["steps_executed"], 2)
            self.assertIn("committed_orders", seen_prompts[1])
            self.assertTrue(any(o.get("cqi") == 41 and o.get("x") == 144 for o in out["valid_orders"]))

        # 4. Land A* avoids hostile ZoC when clear bypass corridor exists
        zoc_tiles = array.array("H", [tm.CGT_PLAINS | tm.BIT_LAND_PASSABLE] * (20 * 20))
        zoc_tmap = tm.TerrainMap(width=20, height=20, tiles=zoc_tiles)
        zoc_brief = {
            "turn": 1,
            "our_faction": {"key": "mk_fact_scotland", "armies": [], "at_war_with": ["mk_fact_england"]},
            "notable_factions": [
                {
                    "key": "mk_fact_england",
                    "relation": "at_war",
                    "nearby_armies": [{"cqi": 46, "x": 10, "y": 10}],
                    "nearby_regions": [],
                }
            ],
        }
        wps_zoc = tm.route_move_waypoints(zoc_tmap, zoc_brief, "mk_fact_scotland", (5, 10), (15, 10))
        self.assertIsNotNone(wps_zoc)
        self.assertNotEqual(wps_zoc[0], (15, 10))
        self.assertGreater(abs(wps_zoc[0][1] - 10), 1)

    def test_assault_odds_upkeep_consolidation_recruit_protection_and_war_thinking(self) -> None:
        # 1. Pre-computed assault_odds (solo vs grouped) and upkeep_pressure / consolidate_hint
        st = _sample_state()
        st["factions"][0]["losing_money"] = True
        st["factions"][0]["forces"][0]["upkeep"] = 1200
        st["factions"][0]["forces"][0]["units"] = [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0}] * 6
        st["factions"][0]["forces"][1]["upkeep"] = 900
        st["factions"][0]["forces"][1]["units"] = [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0}] * 6
        st["factions"][0]["characters"][0].update(x=140, y=612)
        st["factions"][0]["characters"][2].update(x=141, y=615)
        st["regions"][1]["garrison_unit_count"] = 8
        unstaged = br.build_briefing(st, "mk_fact_scotland")
        york_unstaged = next(f for f in unstaged["notable_factions"] if f["key"] == "mk_fact_england")["nearby_regions"][0]
        self.assertNotIn("grouped_ratio", york_unstaged["assault_odds"])
        self.assertIn("rally_ratio", york_unstaged["assault_odds"])
        attack = {"type": "attack_settlement", "cqi": 38, "target_region_key": york_unstaged["key"], "support_cqis": [41]}
        valid, rejected = ex.validate_orders([attack], unstaged)
        self.assertEqual(valid, [])
        self.assertIn("required support army 41", rejected[0]["reason"])
        solo_attack, _ = ex.validate_orders([{**attack, "support_cqis": []}], unstaged)
        self.assertEqual(len(solo_attack), 1)
        st["factions"][0]["characters"][2].update(y=612)
        brief = br.build_briefing(st, "mk_fact_scotland")
        self.assertNotIn("upkeep_pressure", brief["our_faction"])
        self.assertTrue(all("consolidate_hint" not in a for a in brief["our_faction"]["armies"]))
        eng = next(f for f in brief["notable_factions"] if f["key"] == "mk_fact_england")
        york = eng["nearby_regions"][0]
        self.assertIn("assault_odds", york)
        self.assertGreater(york["assault_odds"]["grouped_ratio"], york["assault_odds"]["solo_ratio"])
        self.assertEqual(york["assault_odds"]["support_cqis"], [41])
        self.assertEqual(len(ex.validate_orders([attack], brief)[0]), 1)
        self.assertIn("assault_odds", eng["nearby_armies"][0])
        prompt = pl.build_turn_prompt("Lead Scotland.", mem.default_memory("mk_fact_scotland"), brief)
        self.assertIn('|odds=', prompt)
        self.assertNotIn("upkeep_pressure", prompt)

        # 2. Next-turn CAI MUSTER protection batches when mid_turn=True and protect_next_turn is set
        brief["our_faction"]["armies"][0]["region_key"] = "att_reg_eildon"
        brief["our_faction"]["armies"][0]["recruit_options"] = [
            {"unit_key": "mk_sco_t1_pikemen", "cost": 400, "create_time": 1, "needs_muster": True}
        ]
        v_rec, rej_rec = ex.validate_orders([{"type": "recruit_unit", "cqi": 38, "unit_key": "mk_sco_t1_pikemen"}], brief)
        self.assertEqual(rej_rec, [])
        batches = ex.build_state_writer_batches(v_rec, "mk_fact_scotland", mid_turn=True, protect_next_turn=5)
        self.assertEqual([b["turn_phase"] for b in batches], ["immediate", "immediate", "FactionBeginTurnPhaseNormal", "FactionAboutToEndTurn"])
        self.assertEqual(batches[2]["min_turn"], 5)
        self.assertEqual(batches[2]["actions"][0]["type"], "disable_movement_for_character")
        self.assertEqual(batches[3]["actions"][0]["type"], "enable_movement_for_character")

        # 3. Optional war thinking/model upgrade (defaults to None -> keeps fast low; upgrades when configured)
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            sp = td_path / "state.json"
            mp = td_path / "memory.json"
            sp.write_text(json.dumps(st), encoding="utf-8")
            default_war = rt.run_faction_turn(state_file=sp, memory_file=mp, no_ai=True)
            self.assertEqual(default_war["thinking"], cfg.THINKING)
            self.assertEqual(default_war["model"], cfg.MODEL)
            with mock.patch.object(cfg, "WAR_THINKING", "medium"), mock.patch.object(cfg, "WAR_MODEL", "gemini-3.8-flash-medium"):
                war_out = rt.run_faction_turn(state_file=sp, memory_file=mp, no_ai=True)
                self.assertEqual(war_out["thinking"], "medium")
                self.assertEqual(war_out["model"], "gemini-3.8-flash-medium")
                st_peace = copy.deepcopy(st)
                st_peace["factions"][0]["at_war_with"] = []
                st_peace["factions"][1]["at_war_with"] = []
                sp.write_text(json.dumps(st_peace), encoding="utf-8")
                peace_out = rt.run_faction_turn(state_file=sp, memory_file=mp, no_ai=True)
                self.assertEqual(peace_out["thinking"], cfg.THINKING)
                self.assertEqual(peace_out["model"], cfg.MODEL)

        # 4. Active repair project marks slot busy in briefing.repair_options + BIT_CM6_NONZERO blocked in land A*
        st_rep = _sample_state()
        st_rep["regions"][0]["slots"][0]["building"]["health_pct"] = 60
        b_rep = br.build_briefing(st_rep, "mk_fact_scotland", busy_slots={"att_reg_eildon:0"})
        self.assertNotIn("repair_options", b_rep["our_faction"]["regions"][0])

        cm6_tiles = array.array("H", [tm.CGT_PLAINS | tm.BIT_LAND_PASSABLE] * 100)
        cm6_tiles[5 * 10 + 5] |= tm.BIT_CM6_NONZERO
        cm6_tmap = tm.TerrainMap(width=10, height=10, tiles=cm6_tiles)
        cm6_path = tm.find_land_path(cm6_tmap, (2, 5), (8, 5))
        self.assertIsNotNone(cm6_path)
        self.assertNotIn((5, 5), cm6_path)
        self.assertIn(tm.classify_raw_tile(tm.CGT_PLAINS | tm.BIT_LAND_PASSABLE | tm.BIT_CM6_NONZERO), ("#", "~"))
        self.assertEqual(tm.classify_raw_tile(tm.CGT_PLAINS | tm.BIT_LAND_PASSABLE | tm.BIT_EDGE_BARRIER), ".")

    def test_memory_treasury_busy_ttl_validator_conflicts_and_sea_port_odds(self) -> None:
        st = _sample_state()
        st["regions"][0]["wealth"] = 1250
        st["regions"][0]["town_wealth_growth"] = 35
        st["regions"][1]["slots"] = [
            {"slot_index": 1, "type": "port", "has_building": True, "building": {"key": "port_1", "chain": "port"}}
        ]
        st["factions"][0]["forces"][0]["units"] = [
            {"key": "mk_sco_t1_king", "category": "cavalry", "class": "com", "strength_pct": 100.0},
            {"key": "mk_sco_t1_spearmen", "category": "inf_melee", "class": "inf_spr", "strength_pct": 40.0},
            {"key": "mk_sco_t1_spearmen", "category": "inf_melee", "class": "inf_spr", "strength_pct": 45.0},
        ]
        brief = br.build_briefing(st, "mk_fact_scotland")
        self.assertEqual(brief["our_faction"]["regions"][0]["wealth"], 1250)
        self.assertEqual(brief["our_faction"]["regions"][0]["town_wealth_growth"], 35)
        snap = mem.snapshot_from_briefing(brief)
        self.assertEqual(snap["treasury"], brief["our_faction"]["treasury"])

        # 8-turn rejected building cooldown survives rollback within +7 turns
        m = mem.default_memory("mk_fact_scotland")
        m["last_turn"] = 10
        m["_busy_slots"] = {"att_reg_eildon:0": 2, "att_reg_eildon:mk_bld_farm_1": 5}
        self.assertTrue(mem.sync_memory_for_turn(m, 9))
        self.assertNotIn("att_reg_eildon:0", m["_busy_slots"])
        self.assertIn("att_reg_eildon:mk_bld_farm_1", m["_busy_slots"])

        # Validator rejects merge+disband conflict and move_army on transfer_units target_cqi
        v_bad, r_bad = ex.validate_orders(
            [
                {"type": "merge_units", "cqi": 38, "unit_indices": [1, 2]},
                {"type": "disband_unit", "cqi": 38, "unit_indices": [1]},
                {"type": "transfer_units", "cqi": 38, "target_cqi": 41, "unit_indices": [1]},
                {"type": "move_army", "cqi": 41, "x": 120, "y": 630},
            ],
            brief,
        )
        self.assertEqual([o["type"] for o in v_bad], ["merge_units"])
        self.assertGreaterEqual(len(r_bad), 2)

        # Stationary SET_CAMP/MUSTER protection via protect_existing_cqis
        batches = ex.build_state_writer_batches([], "mk_fact_scotland", mid_turn=True, protect_next_turn=9, protect_existing_cqis={38})
        self.assertEqual([b["turn_phase"] for b in batches], ["FactionBeginTurnPhaseNormal", "FactionAboutToEndTurn"])
        self.assertEqual(batches[0]["actions"][0]["character_cqi"], 38)

        # Embarked sea army gets assault_odds against hostile port regions
        st_sea = _sample_state()
        st_sea["regions"][1]["slots"] = [
            {"slot_index": 1, "type": "port", "has_building": True, "building": {"key": "port_1", "chain": "port"}}
        ]
        st_sea["factions"][0]["characters"] = [st_sea["factions"][0]["characters"][0]]
        st_sea["factions"][0]["characters"][0]["x"] = 148
        st_sea["factions"][0]["characters"][0]["y"] = 582
        st_sea["factions"][0]["forces"] = [st_sea["factions"][0]["forces"][0]]
        st_sea["factions"][0]["forces"][0]["is_at_sea"] = True
        brief_sea = br.build_briefing(st_sea, "mk_fact_scotland")
        york_sea = next(f for f in brief_sea["notable_factions"] if f["key"] == "mk_fact_england")["nearby_regions"][0]
        self.assertIn("assault_odds", york_sea)

    def test_landbridge_ally_zoc_human_gold_reconcile_turn1_busy_and_undefended_siege_skip(self) -> None:
        # 1. BIT_IS_LANDBRIDGE is walkable even over water/non-landpassable bits
        tiles = array.array("H", [tm.CGT_PLAINS | tm.BIT_LAND_PASSABLE] * 100)
        for y in range(10):
            tiles[y * 10 + 5] = tm.CGT_SEA_COAST | tm.BIT_IS_SEA
        tiles[5 * 10 + 5] = tm.CGT_SEA_COAST | tm.BIT_IS_SEA | tm.BIT_IS_LANDBRIDGE
        bridge_map = tm.TerrainMap(width=10, height=10, tiles=tiles)
        self.assertIsNotNone(tm.find_land_path(bridge_map, (2, 5), (8, 5)))
        self.assertEqual(tm.snap_passable_tile(bridge_map, (5, 5)), (5, 5))

        # 2. collect_astar_obstacles blocks own other armies and omits ZoC on allied armies
        st = _sample_state()
        st["factions"].append({
            "key": "mk_fact_wales", "name": "Wales", "treasury": 1000, "is_human": False,
            "at_war_with": [], "allied_with": ["mk_fact_scotland"], "trading_with": [],
            "non_aggression_pacts_with": [], "defensive_allies_with": [], "military_allies_with": [],
            "military_access_with": [], "vassals": [], "vassal_of": [], "attitudes": {},
            "regions": ["att_reg_gwynedd"],
            "characters": [{"cqi": 99, "forename": "Llywelyn", "surname": "", "x": 140, "y": 620, "force_cqi": 990}],
            "forces": [{"force_cqi": 990, "general_cqi": 99, "is_army": True, "is_garrison": False, "is_navy": False, "units": [{"key": "mk_wal_t1", "strength_pct": 100.0}]}],
        })
        st["factions"][0]["allied_with"] = ["mk_fact_wales"]
        st["factions"][0]["defensive_allies_with"] = ["mk_fact_wales"]
        st["regions"].append({"key": "att_reg_gwynedd", "name": "Gwynedd", "owner": "mk_fact_wales", "x": 160, "y": 620, "adjacent": []})
        brief = br.build_briefing(st, "mk_fact_scotland")
        hard, zoc = tm.collect_astar_obstacles(brief, "mk_fact_scotland")
        self.assertIn((142, 617), hard)  # own army included
        self.assertNotIn((140, 620), zoc)  # ally does not exert ZoC

        # 3. Turn-1 reset clears _busy_slots; gold-only human deal is not marked declined
        m = mem.default_memory("mk_fact_scotland")
        m["last_turn"] = 5
        m["_busy_slots"] = {"att_reg_eildon:0": 3, "att_reg_eildon:mk_bld_farm_1": 4}
        mem.sync_memory_for_turn(m, 1)
        self.assertNotIn("_busy_slots", m)

        m_gold = mem.default_memory("mk_fact_scotland")
        m_gold["pending_human_deals"] = [
            {"turn": 3, "target": "mk_fact_england", "actions": ["payments"], "offer_gold": 500, "demand_gold": 0}
        ]
        brief_gold = br.build_briefing(_sample_state(), "mk_fact_scotland")
        brief_gold["turn"] = 4
        brief_gold["our_faction"]["treasury_change_last_turn"] = -500
        resolved = mem.reconcile_pending_human_deals(m_gold, brief_gold)
        self.assertEqual(resolved[0]["outcome"], "accepted")
        self.assertEqual(m_gold["declined_deals"], {})

        # 4. Allied defending armies within 12 tiles included in assault_odds
        st_ally = _sample_state()
        st_ally["factions"][1]["allied_with"] = ["mk_fact_france"]
        st_ally["factions"].append({
            "key": "mk_fact_france", "name": "France", "treasury": 2000, "is_human": False,
            "at_war_with": ["mk_fact_scotland"], "allied_with": ["mk_fact_england"], "trading_with": [],
            "non_aggression_pacts_with": [], "defensive_allies_with": [], "military_allies_with": [],
            "military_access_with": [], "vassals": [], "vassal_of": [], "attitudes": {},
            "regions": [],
            "characters": [{"cqi": 77, "forename": "Philip", "surname": "", "x": 140, "y": 605, "region": "att_reg_eboracum", "force_cqi": 770}],
            "forces": [{"force_cqi": 770, "general_cqi": 77, "is_army": True, "is_garrison": False, "is_navy": False, "units": [{"key": "mk_eng_knights", "strength_pct": 100.0}] * 10}],
        })
        st_ally["db_units"] = {"mk_eng_knights": {"recruitment_cost": 800, "num_men": 80}, "mk_sco_inf": {"recruitment_cost": 400, "num_men": 120}}
        b_alone = br.build_briefing(_sample_state(), "mk_fact_scotland")
        b_with_ally = br.build_briefing(st_ally, "mk_fact_scotland")
        solo_york = next(f for f in b_alone["notable_factions"] if f["key"] == "mk_fact_england")["nearby_regions"][0]["assault_odds"]
        ally_york = next(f for f in b_with_ally["notable_factions"] if f["key"] == "mk_fact_england")["nearby_regions"][0]["assault_odds"]
        self.assertGreater(ally_york["defender_power"], solo_york["defender_power"])

        # 5. Undefended walled settlement skips siege follow-up in validate_orders and execute_validated_orders
        st_empty = _sample_state()
        st_empty["regions"][1]["garrison_unit_count"] = 0
        st_empty["regions"][1]["slots"] = [{"slot_index": 0, "type": "primary", "has_building": True, "building": {"key": "mk_bld_city_walled_2", "chain": "wall"}}]
        st_empty["factions"][1]["forces"] = []
        st_empty["factions"][1]["characters"] = []
        b_empty = br.build_briefing(st_empty, "mk_fact_scotland")
        v_empty, r_empty = ex.validate_orders([{"type": "attack_settlement", "cqi": 38, "target_region_key": "att_reg_eboracum"}], b_empty)
        self.assertEqual(r_empty, [])
        self.assertTrue(v_empty[0]["skip_siege_followup"])

        sleeps: list[float] = []
        writes: list[str] = []
        batches = [
            {"command_id": "atk-1", "turn_phase": "immediate", "actions": [{"type": "attack", "character_cqi": 38, "target_region_key": "att_reg_eboracum"}]},
            {"command_id": "siege-1", "turn_phase": "immediate", "actions": [{"type": "build_siege_equipment", "character_cqi": 38}]},
        ]
        with mock.patch.object(ex.sw_write, "write_command", side_effect=lambda b, _p: writes.append(b["command_id"])), mock.patch.object(
            ex.sw_write, "wait_for_result", return_value={"status": "executed", "actions": [{"type": "attack", "ok": True, "character_cqi": 38, "message": "fallback=move_to_undefended_settlement"}]}
        ):
            ex.submit_batches(batches, sleep_fn=lambda s: sleeps.append(s))
        self.assertEqual(writes, ["atk-1"])
        self.assertEqual(sleeps, [])


    def test_live_undefended_attack_receipt_skips_only_the_matching_siege_followup(self) -> None:
        batches = [
            {
                "command_id": "attack", "turn_phase": "immediate",
                "actions": [
                    {"type": "attack", "character_cqi": 39, "target_region_key": "other_region"},
                    {"type": "attack", "character_cqi": 38, "target_region_key": "att_reg_eboracum"},
                ],
            },
            {
                "command_id": "siege", "turn_phase": "immediate",
                "actions": [
                    {"type": "build_siege_equipment", "character_cqi": 38},
                    {"type": "maintain_siege", "character_cqi": 39},
                ],
            },
        ]
        attack_receipt = {
            "status": "executed",
            "actions": [
                {"type": "attack", "index": 1, "ok": True, "message": "target=character_cqi:55"},
                {"type": "attack", "index": 2, "ok": True, "message": "undefended_settlement_move_to=455,397 queued=true ret=nil"},
            ],
        }
        with mock.patch.object(ex.sw_write, "write_command") as write, mock.patch.object(
            ex.sw_write, "wait_for_result", side_effect=[attack_receipt, {"status": "executed", "actions": []}]
        ):
            ex.submit_batches(batches, sleep_fn=lambda _: None)
        self.assertEqual(
            write.call_args_list[1].args[0]["actions"],
            [{"type": "maintain_siege", "character_cqi": 39}],
        )


class StrategicReviewTests(unittest.TestCase):
    def test_a_court_that_answers_knows_its_lost_army_calm_cities_and_trade(self) -> None:
        us, them = "mk_fact_scotland", "mk_fact_england"
        state = _sample_state()
        scotland, england = state["factions"][0], state["factions"][1]
        army = next(f for f in scotland["forces"] if not f.get("is_garrison"))
        cqi, enemy = army["general_cqi"], england["characters"][0]
        memory = mem.default_memory(us)
        memory["_prev_snapshot"] = mem.snapshot_from_briefing(br.build_briefing(state, us))
        for lost in memory["_prev_snapshot"]["armies"].values():
            lost["unit_count"] = 12
        scotland["forces"].remove(army)
        state["audit_event_window"] = {"events": [{
            "event": "CharacterCompletedBattle", "turn": 4, "char_cqi": enemy["cqi"], "char_faction": them,
            "battle": {"attacker_cqi": enemy["cqi"], "defender_cqi": cqi, "defender_battle_result": "decisive_defeat"},
        }]}
        mem.note_armies_lost_since(memory, state, us)
        self.assertEqual(len(memory["milestones"]), 1)
        self.assertIn("last battle: decisive defeat against", memory["milestones"][0])
        self.assertIn("(Kingdom of England)", memory["milestones"][0])

        regions = [{"key": f"r{i}", "name": f"City {i}", "threatened": i == 0} for i in range(10)]
        kept, calm = pl._compact_owned_regions_for_diplomacy(regions)
        self.assertEqual(([r["key"] for r in kept], calm), (["r0"], [f"City {i}" for i in range(1, 10)]))

        with tempfile.TemporaryDirectory() as folder, mock.patch.object(rt, "refresh_live_state") as refresh:
            path = Path(folder) / "state.json"
            path.write_text(json.dumps(state), encoding="utf-8")
            with mock.patch.object(rt, "_ORIG_REFRESH_LIVE_STATE", refresh):
                rt._load_and_probe_briefing(
                    path, us, courts=[them], player_faction_key=None, incoming_offers=None, refresh_state=True,
                )
        self.assertEqual(refresh.call_args.kwargs["focus_factions"], (us, them))

    def test_a_plan_is_kept_and_the_model_is_told_what_changed(self) -> None:
        state = _sample_state()
        briefing = br.build_briefing(state, "mk_fact_scotland")
        memory = mem.default_memory("mk_fact_scotland")
        memory.update(last_turn=3, current_goal="Take York now", plan_notes="War office instructions")
        proposal = mem.bind_strategic_plan({
            "focus": "Capture York from England.",
            "objective": {"region_key": "att_reg_eboracum", "required_cqis": [38, 999]},
            "army_directives": [{"cqi": 38, "role": "attack", "target_region_key": "att_reg_eboracum", "plan": "Storm York."}],
        }, memory, briefing)
        mem.accept_strategic_plan(memory, proposal, briefing, turn=4, trigger_reason="periodic")
        gone = "Armies that no longer exist: 999."
        self.assertEqual(memory["strategic_plan"]["changed_since_plan"], [gone])

        out_of_sight = {**briefing, "notable_factions": [], "our_faction": {
            **briefing["our_faction"],
            "regions": [{**r, "adjacent": []} for r in briefing["our_faction"]["regions"]],
        }}
        self.assertEqual(mem.update_strategic_plan_changes(memory, out_of_sight), [])

        state["turn"] = 5
        state["factions"][1]["regions"].remove("att_reg_eboracum")
        state["factions"][2]["regions"].append("att_reg_eboracum")
        state["regions"][1]["owner"] = state["factions"][2]["key"]
        fresh = br.build_briefing(state, "mk_fact_scotland")
        for prompt in (pl.build_turn_prompt("", memory, fresh), pl.build_strategic_plan_prompt("", memory, fresh)):
            for text in ("Capture York from England.", "War office instructions", "Ownership of att_reg_eboracum changed", gone):
                self.assertIn(text, prompt)
        updated = mem.record_turn_observations(memory, fresh, turn=5)
        self.assertEqual(updated["current_goal"], "Take York now")
        self.assertEqual(len(updated["strategic_plan"]["changed_since_plan"]), 2)
        self.assertEqual(mem.should_run_strategic_review(updated, 5), (False, None))
        # The same facts are not reported as new again, and a plan made with them in view starts clean.
        self.assertEqual(mem.update_strategic_plan_changes(updated, fresh), [])
        mem.accept_strategic_plan(updated, mem.bind_strategic_plan(
            {"focus": "Hold.", "objective": {"region_key": "att_reg_eboracum"}}, updated, fresh,
        ), fresh, turn=5, trigger_reason="periodic")
        self.assertNotIn("changed_since_plan", updated["strategic_plan"])

    def test_a_planned_army_with_a_new_general_is_not_called_lost(self) -> None:
        state = _sample_state()
        briefing = br.build_briefing(state, "mk_fact_scotland")
        memory = mem.default_memory("mk_fact_scotland")
        mem.accept_strategic_plan(memory, mem.bind_strategic_plan({
            "focus": "Hold.", "army_directives": [{"cqi": 38, "role": "defend", "plan": "Guard the crossing."}],
        }, memory, briefing), briefing, turn=4, trigger_reason="periodic")
        memory = json.loads(json.dumps(memory))
        for army in briefing["our_faction"]["armies"]:
            if army["cqi"] == 38:
                army["cqi"] = 77
        prompt = pl.build_turn_prompt("", memory, briefing)
        self.assertIn("The army of cqi 38 is now led by cqi 77.", prompt)
        self.assertIn("Guard the crossing.", prompt)
        self.assertNotIn("no longer exist", prompt)
        letters = pl.compact_chat_briefing(briefing)
        mem.update_strategic_plan_changes(memory, letters)
        self.assertNotIn("changed_since_plan", memory["strategic_plan"])

    def test_a_plan_to_attack_enemies_near_our_own_city_reaches_the_model(self) -> None:
        briefing = br.build_briefing(_sample_state(), "mk_fact_scotland")
        memory = mem.default_memory("mk_fact_scotland")
        ours = briefing["our_faction"]["regions"][0]["key"]
        mem.accept_strategic_plan(memory, mem.bind_strategic_plan({
            "focus": "Clear our border.", "objective": {"region_key": ours},
            "army_directives": [{"cqi": 38, "role": "attack", "target_region_key": ours, "plan": "Destroy the raiders north of the city."}],
        }, memory, briefing), briefing, turn=4, trigger_reason="periodic")
        self.assertNotIn("changed_since_plan", memory["strategic_plan"])
        self.assertIn("Destroy the raiders north of the city.", pl.build_turn_prompt("", memory, briefing))

    def test_strategist_retires_only_the_tactical_notes_it_reviewed(self) -> None:
        state = _sample_state()
        briefing = br.build_briefing(state, "mk_fact_scotland")
        memory = mem.default_memory("mk_fact_scotland")
        memory.update(last_turn=3, current_goal="Meet the lost army", plan_notes="Wait for it at York.")
        parsed = pl.extract_strategic_plan(json.dumps({
            "focus": "Fall back to Edinburgh.",
            "objective": {"region_key": "att_reg_eildon"},
            "retire_turn_plan": "The rendezvous army was destroyed.",
        }))
        proposal = mem.bind_strategic_plan(parsed, memory, briefing)
        revised = {**memory, "current_goal": "Defend Edinburgh."}
        mem.apply_ready_strategic_plan(revised, (4, "periodic", proposal), briefing)
        self.assertEqual(revised["current_goal"], "Defend Edinburgh.")
        mem.apply_ready_strategic_plan(memory, (4, "periodic", proposal), briefing)
        self.assertNotIn("current_goal", memory)
        self.assertEqual(memory["_retired_turn_plan"]["plan_notes"], "Wait for it at York.")
        self.assertEqual(memory["strategic_plan"]["focus"], "Fall back to Edinburgh.")
        trimmed = {**briefing, "our_faction": {
            **briefing["our_faction"], "regions": [], "interior_summary": {"calm_interior_regions": 1},
        }}
        self.assertEqual(mem.update_strategic_plan_changes(memory, trimmed), [])

    def _state_with_turn(self, turn: int, *, regions: list[str] | None = None, at_war: list[str] | None = None) -> dict:
        state = copy.deepcopy(_sample_state())
        state["turn"] = turn
        for fac in state.get("factions") or []:
            if fac.get("key") == "mk_fact_scotland":
                if at_war is not None:
                    fac["at_war_with"] = list(at_war)
            elif isinstance(at_war, list) and fac.get("key") == "mk_fact_england":
                fac["at_war_with"] = ["mk_fact_scotland"] if "mk_fact_scotland" in at_war else []
        if regions is not None:
            reg_set = set(regions)
            for reg in state.get("regions") or []:
                if reg.get("key") in reg_set:
                    reg["owner"] = "mk_fact_scotland"
                elif reg.get("owner") == "mk_fact_scotland":
                    reg["owner"] = "mk_fact_england"
        return state

    def test_strategic_review_cadence_stagger_and_shock_cooldown(self) -> None:
        self.assertEqual(cfg.STRATEGIC_PLAN_INTERVAL, 3)
        self.assertEqual(cfg.STRATEGIC_PLAN_SHOCK_COOLDOWN, 2)
        base_mem = mem.default_memory("mk_fact_scotland")
        # Default 3-turn cadence: due on Turn 3 (and even when at peace, prompt encourages expansion planning).
        self.assertEqual(mem.should_run_strategic_review(base_mem, 2, execute=True), (False, None))
        self.assertEqual(mem.should_run_strategic_review(base_mem, 3, execute=True), (True, "periodic"))

        for t in range(1, 7):
            due, reason = mem.should_run_strategic_review(base_mem, t, interval=7, shock_cooldown=3, execute=True)
            self.assertEqual((due, reason), (False, None))

        self.assertEqual(mem.should_run_strategic_review(base_mem, 7, interval=7, shock_cooldown=3, execute=True), (True, "periodic"))
        self.assertEqual(mem.should_run_strategic_review(base_mem, 7, interval=7, shock_cooldown=3, execute=False), (False, None))
        self.assertEqual(mem.should_run_strategic_review(base_mem, 1, interval=7, shock_cooldown=3, explicit=True, execute=False), (True, "explicit"))
        self.assertEqual(mem.should_run_strategic_review(base_mem, 7, interval=7, shock_cooldown=3, explicit=False, execute=True), (False, None))

        # Three-faction stagger spaces initial reviews to turns 7, 9, 11 under interval=7.
        offsets = [(idx * 7) // 3 for idx in range(3)]
        first_turns = []
        for off in offsets:
            found = next(
                t for t in range(1, 15)
                if mem.should_run_strategic_review(base_mem, t, interval=7, shock_cooldown=3, stagger_offset=off, execute=True)[0]
            )
            first_turns.append(found)
        self.assertEqual(first_turns, [7, 9, 11])
        self.assertEqual(len(set(first_turns)), 3)

        # Record Turn 7 plan; verify cooldown suppresses Turn 9 shock, allows Turn 10 shock, suppresses Turn 12 shock.
        mem.record_strategic_plan(
            base_mem,
            {"focus": "Secure northern borders.", "priorities": ["Take York"], "lessons": ["Keep reserve"]},
            turn=7,
            trigger_reason="periodic",
            interval=7,
        )
        self.assertEqual(mem.should_run_strategic_review(base_mem, 8, interval=7, shock_cooldown=3, execute=True), (False, None))
        self.assertEqual(
            mem.should_run_strategic_review(base_mem, 9, interval=7, shock_cooldown=3, shock_reason="lost_region:edinburgh", execute=True),
            (False, None),
        )
        self.assertEqual(
            mem.should_run_strategic_review(base_mem, 10, interval=7, shock_cooldown=3, shock_reason="lost_region:edinburgh", execute=True),
            (True, "shock:lost_region:edinburgh"),
        )
        mem.record_strategic_plan(
            base_mem,
            {"focus": "Recapture Edinburgh.", "priorities": ["Rally armies"]},
            turn=10,
            trigger_reason="shock:lost_region:edinburgh",
            interval=7,
        )
        self.assertEqual(
            mem.should_run_strategic_review(base_mem, 12, interval=7, shock_cooldown=3, shock_reason="war_started:mk_fact_england", execute=True),
            (False, None),
        )
        self.assertEqual(mem.should_run_strategic_review(base_mem, 16, interval=7, shock_cooldown=3, execute=True), (False, None))
        self.assertEqual(mem.should_run_strategic_review(base_mem, 17, interval=7, shock_cooldown=3, execute=True), (True, "periodic"))

    def test_detect_strategic_shock_universal(self) -> None:
        prev = {
            "turn": 8,
            "regions": {"dd_reg_erebor": {"name": "Erebor"}},
            "armies": {"10": {"unit_count": 14}, "11": {"unit_count": 3}},
            "at_war_with": ["dd_fact_rhun"],
        }
        self.assertIsNone(mem.detect_strategic_shock(prev, dict(prev, turn=9), turn=9))
        self.assertIsNone(mem.detect_strategic_shock(prev, dict(prev, turn=8), turn=8))
        # Merging a small 3-unit stack should not count as an army destruction shock.
        merged_small = copy.deepcopy(prev)
        merged_small["armies"].pop("11")
        self.assertIsNone(mem.detect_strategic_shock(prev, merged_small, turn=9))
        # Losing a full 14-unit field army triggers shock.
        lost_big = copy.deepcopy(prev)
        lost_big["armies"].pop("10")
        self.assertEqual(mem.detect_strategic_shock(prev, lost_big, turn=9), "army_lost:10")
        # Territory loss, capture, war declared, and total peace trigger shocks.
        lost_city = copy.deepcopy(prev)
        lost_city["regions"] = {}
        self.assertEqual(mem.detect_strategic_shock(prev, lost_city, turn=9), "lost_region:dd_reg_erebor")
        gained_city = copy.deepcopy(prev)
        gained_city["regions"]["dd_reg_dale"] = {"name": "Dale"}
        self.assertEqual(mem.detect_strategic_shock(prev, gained_city, turn=9), "captured_region:dd_reg_dale")
        new_war = copy.deepcopy(prev)
        new_war["at_war_with"] = ["dd_fact_rhun", "dd_fact_gundabad"]
        self.assertEqual(mem.detect_strategic_shock(prev, new_war, turn=9), "war_started:dd_fact_gundabad")
        peace = copy.deepcopy(prev)
        peace["at_war_with"] = []
        self.assertEqual(mem.detect_strategic_shock(prev, peace, turn=9), "all_wars_ended")

    def test_strategic_plan_checkpoint_rollback_and_turn1_reset(self) -> None:
        memory = mem.default_memory("mk_fact_scotland")
        mem.record_strategic_plan(
            memory,
            {
                "focus": "Hold Scotland and trade with France.",
                "priorities": ["Upgrade Edinburgh", "Secure sea lanes"],
                "diplomacy_stance": "Peace with neighbors while building income.",
                "economy_focus": "Keep upkeep below trade surplus.",
                "avoid": "Two-front war",
                "lessons": ["Check siege odds before attacking walls"],
            },
            turn=7,
            trigger_reason="periodic",
        )
        prompt_mem = mem.memory_for_prompt(memory)
        self.assertIn("strategic_plan", prompt_mem)
        self.assertNotIn("_last_strategic_plan_turn", prompt_mem)

        updated = mem.apply_memory_update(memory, {"turn_note": "Turn 7 built farm"}, turn=7)
        self.assertIn("strategic_plan", updated)
        ckpt7 = updated["_turn_checkpoints"]["7"]
        self.assertIn("strategic_plan", ckpt7)
        self.assertEqual(ckpt7["_last_strategic_plan_turn"], 7)

        # Simulate later Turn 14 plan, then reload Turn 10 via fallback (without checkpoints).
        mem.record_strategic_plan(updated, {"focus": "Invade Iberia."}, turn=14, trigger_reason="periodic")
        updated = mem.apply_memory_update(updated, {"turn_note": "Turn 14 marched south"}, turn=14)
        updated.pop("_turn_checkpoints", None)
        mem.sync_memory_for_turn(updated, 10)
        self.assertNotIn("strategic_plan", updated)
        self.assertEqual(updated["_last_strategic_plan_turn"], 0)

        # Turn 1 restart scrubs strategic plan and internal counters completely.
        mem.record_strategic_plan(updated, {"focus": "Should reset"}, turn=7)
        mem.sync_memory_for_turn(updated, 1)
        self.assertNotIn("strategic_plan", updated)
        self.assertNotIn("_last_strategic_plan_turn", updated)

    def test_strategic_summary_compact_and_excludes_map_and_units(self) -> None:
        state = self._state_with_turn(7)
        briefing = br.build_briefing(state, "mk_fact_scotland")
        briefing["ascii_map"] = "....F....\n" * 20
        memory = mem.default_memory("mk_fact_scotland")
        mem.record_strategic_plan(
            memory,
            {"focus": "Fortify the border.", "priorities": ["Defend Edinburgh"]},
            turn=7,
        )

        summary = pl.build_strategic_summary(memory, briefing)
        summary_json = json.dumps(summary)
        self.assertNotIn("ascii_map", summary)
        self.assertNotIn('"slots"', summary_json)
        self.assertNotIn('"build_options"', summary_json)
        self.assertNotIn('"recruit_options"', summary_json)
        self.assertNotIn('"units"', summary_json)
        self.assertNotIn("locked_slots", summary.get("memory") or {})
        self.assertNotIn("last_order_results", summary.get("memory") or {})

        long_pri = "Consolidate two full armies near York and attack together once siege equipment finishes without leaving Edinburgh undefended against raids or public order rebellion in the north."
        mem.record_strategic_plan(
            memory,
            {
                "focus": "Focus " + "expansion " * 30,
                "priorities": [long_pri],
                "diplomacy_stance": "Stance " + "trade " * 45,
            },
            turn=7,
        )
        self.assertEqual(memory["strategic_plan"]["priorities"][0], long_pri)
        self.assertGreater(len(memory["strategic_plan"]["diplomacy_stance"]), 220)

        strat_prompt = pl.build_strategic_plan_prompt("You are Scotland.", memory, briefing, trigger_reason="periodic")
        tact_prompt = pl.build_turn_prompt("You are Scotland.", memory, briefing)
        self.assertIn("strategic_plan", tact_prompt)
        self.assertLess(len(strat_prompt), len(tact_prompt))

    def test_resolve_ai_override_aligns_agy_suffix_and_codex(self) -> None:
        base_agy = cfg.AISettings("agy", "gemini-3.8-flash-low", "low")
        high_agy = rt._resolve_ai_override(base_agy, model_override=cfg.STRATEGIC_MODEL, thinking_override="high")
        self.assertEqual(high_agy, cfg.AISettings("agy", "gemini-3.8-flash-high", "high"))

        custom_agy = cfg.AISettings("agy", "gemini-4-argon-low", "low")
        high_custom = rt._resolve_ai_override(custom_agy, model_override=None, thinking_override="high")
        self.assertEqual(high_custom, cfg.AISettings("agy", "gemini-4-argon-high", "high"))

        explicit_agy = rt._resolve_ai_override(custom_agy, model_override="gemini-4-hydrogen-medium", thinking_override="high")
        self.assertEqual(explicit_agy, cfg.AISettings("agy", "gemini-4-hydrogen-high", "high"))

        base_codex = cfg.AISettings("codex", "gpt-5.4", "medium")
        high_codex = rt._resolve_ai_override(base_codex, model_override=None, thinking_override="high")
        self.assertEqual(high_codex, cfg.AISettings("codex", "gpt-5.4", "high"))

    def test_run_faction_turn_strategic_review_and_error_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_path = root / "state.json"
            mem_path = root / "mem.json"
            state_path.write_text(json.dumps(self._state_with_turn(7)), encoding="utf-8")

            strat_json = json.dumps({
                "focus": "Consolidate Scotland and build border defenses before marching on York.",
                "priorities": ["Recruit pikemen", "Upgrade Edinburgh farm", "Hold truce with Wales"],
                "diplomacy_stance": "Seek NAP with non-English neighbors.",
                "economy_focus": "Keep net treasury positive.",
                "avoid": "Assailing walled York below 1.5x odds",
                "lessons": ["Stage heavy infantry before siege"],
            })
            tactical_plan = {
                "thought_summary": "Follow Turn 7 strategic plan.",
                "orders": [],
                "memory_update": {"current_goal": "Fortify border", "turn_note": "Held turn 7"},
            }
            seen_strat_calls: list[dict] = []
            seen_tact_prompts: list[str] = []

            def fake_invoke(**kwargs):
                seen_strat_calls.append(kwargs)
                return strat_json

            class FakeSession:
                def __init__(self, **_kwargs):
                    self.supports_followup = False
                    self.session_kind = "single"

                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    self.close()

                def plan_prompt(self, prompt: str):
                    seen_tact_prompts.append(prompt)
                    return {
                        "prompt": prompt,
                        "raw_reply": json.dumps(tactical_plan),
                        "plan": tactical_plan,
                    }

                def close(self) -> None:
                    pass

            with mock.patch.object(pl, "_invoke_agent_text", side_effect=fake_invoke), \
                 mock.patch.object(rt, "TurnSession", side_effect=FakeSession):
                out = rt.run_faction_turn(
                    agent="agy",
                    model="gemini-3.8-flash-low",
                    thinking="low",
                    faction_key="mk_fact_scotland",
                    state_file=state_path,
                    memory_file=mem_path,
                    execute=True,
                    save_mem=True,
                )

            self.assertEqual(len(seen_strat_calls), 1)
            self.assertEqual(seen_strat_calls[0]["model"], "gemini-3.8-flash-high")
            self.assertEqual(seen_strat_calls[0]["thinking"], "high")
            self.assertEqual(out["strategic_review"]["status"], "updated")
            self.assertEqual(out["strategic_review"]["trigger"], "periodic")
            self.assertIn("Consolidate Scotland", seen_tact_prompts[0])
            saved = json.loads(mem_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["_last_strategic_plan_turn"], 7)
            self.assertEqual(saved["strategic_plan"]["turn"], 7)
            self.assertIn("Stage heavy infantry before siege", saved["lessons"])

            # Error fallback: if high-thinking strategic review times out, tactical turn still runs.
            mem_err = root / "mem_err.json"
            with mock.patch.object(pl, "_invoke_agent_text", side_effect=TimeoutError("high model busy")), \
                 mock.patch.object(rt, "TurnSession", side_effect=FakeSession):
                out_err = rt.run_faction_turn(
                    agent="agy",
                    model="gemini-3.8-flash-low",
                    thinking="low",
                    faction_key="mk_fact_scotland",
                    state_file=state_path,
                    memory_file=mem_err,
                    execute=True,
                    save_mem=True,
                )
            self.assertEqual(out_err["strategic_review"]["status"], "error")
            self.assertIn("high model busy", out_err["strategic_review"]["error"])


class UniversalCompatibilityTests(unittest.TestCase):
    def test_region_has_walls_across_vanilla_lotr_and_mk1212(self) -> None:
        self.assertTrue(br._region_has_walls({"slots": [{"type": "primary", "building": {"key": "att_bld_roman_west_city_major_1", "chain": "att_bch_all_city_major"}}]}))
        self.assertFalse(br._region_has_walls({"slots": [{"type": "primary", "building": {"key": "att_bld_roman_west_city_minor_generic_1", "chain": "att_bch_all_city_minor"}}]}))
        self.assertFalse(br._region_has_walls({"slots": [{"type": "primary", "building": {"key": "att_bld_all_city_major_ruins", "chain": "att_bch_all_city_major"}}]}))
        self.assertTrue(br._region_has_walls({"slots": [{"type": "primary", "building": {"key": "rom_settlement_erebor_2", "chain": "rom_chain_settlement_erebor"}}]}))
        self.assertTrue(br._region_has_walls({"slots": [{"type": "primary", "building": {"key": "rom_est_city_major_2_city", "chain": "rom_chain_all_city_major"}}]}))
        self.assertFalse(br._region_has_walls({"slots": [{"type": "primary", "building": {"key": "rom_lor_city_minor_1", "chain": "rom_chain_all_city_minor"}}]}))
        self.assertTrue(br._region_has_walls({"slots": [{"type": "primary", "building": {"key": "mk_bld_ibekingdoms_city_walled_1"}}]}))

    def test_winter_cold_threshold_adapts_to_tundra_terrain_and_default_prompt_fallback(self) -> None:
        import array

        w, h = 10, 100
        tiles = array.array("H", [tm.build_raw_tile(cgt=tm.CGT_PLAINS, land_passable=True)] * (w * h))
        for y in range(75, h):
            for x in range(w):
                tiles[y * w + x] = tm.build_raw_tile(cgt=tm.CGT_TUNDRA, land_passable=True)
        tmap = tm.TerrainMap(width=w, height=h, tiles=tiles)
        self.assertEqual(tmap.tundra_min_y(), 75)
        thresh = tm.winter_cold_y_threshold({"season": 3, "climate_phase_index": 0}, terrain_map=tmap)
        self.assertEqual(thresh, 75.0)
        self.assertFalse(br._is_cold_winter_location(60, 0, threshold=thresh))
        self.assertTrue(br._is_cold_winter_location(80, 0, threshold=thresh))
        # Unknown faction falls back cleanly to universal strategist prompt instead of KeyError.
        fallback_path = cfg.default_prompt_path("custom_mod_unknown_faction")
        self.assertEqual(fallback_path.name, cfg.UNIVERSAL_PROMPT_NAME)
        self.assertTrue(fallback_path.is_file())

    def test_notable_factions_total_regions_and_recent_events_region_filter(self) -> None:
        state = _sample_state()
        scot_reg = next(f["regions"][0] for f in state["factions"] if f["key"] == "mk_fact_scotland")
        state["recent_events"] = [
            {"event": "CharacterBesiegesSettlement", "region": "att_reg_makran_phra", "turn": 1},
            {"event": "CharacterBesiegesSettlement", "region": scot_reg, "turn": 1},
            {"event": "GlobalClimateEvent", "turn": 1},
        ]
        b = br.build_briefing(state, "mk_fact_scotland")
        ev_regs = [e.get("region") for e in b["recent_events"]]
        self.assertNotIn("att_reg_makran_phra", ev_regs)
        self.assertIn(scot_reg, ev_regs)
        self.assertTrue(any(e.get("event") == "GlobalClimateEvent" for e in b["recent_events"]))
        comp = pl._compact_notable_factions_for_prompt(b["notable_factions"])
        eng = next(x for x in comp["tactical"] if x["key"] == "mk_fact_england")
        self.assertGreater(eng["reg"], 0)
        self.assertIn("dist", eng)

    def test_imperial_hybrid_and_council_modes(self) -> None:
        from ai_agent.faction_ai import imperial as imp

        regs = []
        for i in range(14):
            regs.append({
                "key": f"r_{i}",
                "name": f"City{i}",
                "x": 100 + (i % 4) * 80,
                "y": 200 + (i // 4) * 90,
                "public_order": -30 if i == 0 else 10,
                "sanitation": 2,
                "squalor": 5 if i == 1 else 1,
                "wealth": 500 + i * 50,
                "garrison_unit_count": 4,
                "slots": [{"slot_index": 0, "type": "primary", "has_building": True, "building_key": "b0"}],
                "build_options": [
                    {"kind": "upgrade", "slot_index": 0, "building_key": f"b_{i}", "cost": 1000, "create_time": 1}
                ],
                "adjacent": [
                    {"key": f"r_{(i + 1) % 14}", "owner": "emp"},
                    *(
                        [{"key": "enemy_border", "owner": "enemy_f"}]
                        if i == 2
                        else []
                    ),
                ],
            })
        big_brief = {
            "turn": 2,
            "season": 0,
            "our_faction": {
                "key": "emp",
                "name": "Empire",
                "treasury": 10000,
                "regions": regs,
                "armies": [
                    {"cqi": 10, "name": "GenA", "x": 100, "y": 200, "unit_count": 8, "can_move": True, "region_key": "r_0"},
                    {"cqi": 11, "name": "GenB", "x": 340, "y": 470, "unit_count": 8, "can_move": True, "region_key": "r_13"},
                ],
                "at_war_with": ["enemy_f"],
            },
            "notable_factions": [
                {
                    "key": "enemy_f",
                    "relation": "at_war",
                    "total_regions": 3,
                    "distance": 30.0,
                    "nearby_regions": [{"key": "enemy_border", "name": "EnemyTown", "x": 265, "y": 205}],
                }
            ],
            "incoming_offers": [],
            "recent_events": [],
        }

        # Hybrid keeps only critical/border regions + interior summary.
        hyb = imp.build_hybrid_briefing(big_brief)
        kept_keys = {r["key"] for r in hyb["our_faction"]["regions"]}
        self.assertEqual(kept_keys, {"r_0", "r_1", "r_2"})
        self.assertEqual(hyb["our_faction"]["interior_summary"]["calm_interior_regions"], 11)
        self.assertEqual(len(hyb["our_faction"]["interior_summary"]["top_interior_upgrades"]), 5)

        # Council clusters into theaters and merges Emperor overrides over Governor orders.
        theaters = imp.cluster_empire_theaters(big_brief, max_theaters=3)
        self.assertGreaterEqual(len(theaters), 2)
        self.assertEqual(sum(len(t["regions"]) for t in theaters), 14)

        def fake_invoke(*, agent, prompt, **_kw):
            if "EMPEROR / HIGH COMMAND" in prompt:
                return json.dumps({
                    "thought_summary": "Emperor coordinates war and overrides army 10.",
                    "orders": [
                        {"type": "hold", "cqi": 10},
                        {"type": "offer_peace", "target_faction_key": "enemy_f"},
                    ],
                    "memory_update": {"current_goal": "Stabilize borders"},
                })
            return json.dumps({
                "thought_summary": "Gov defends theater.",
                "theater_report": "All steady.",
                "orders": [
                    {"type": "hold", "cqi": 10},
                    {"type": "hold", "cqi": 11},
                    {"type": "declare_war", "target_faction_key": "ignored_by_gov"},
                ],
            })

        with mock.patch.object(imp, "_invoke_agent_text", side_effect=fake_invoke):
            plan, entries, dumps = imp.run_council_step(
                faction_key="emp",
                personality_prompt="Rule wisely.",
                memory=mem.default_memory("emp"),
                briefing=big_brief,
                gov_ai=cfg.AISettings("agy", "gemini-3.8-flash-low", "low"),
                emperor_ai=cfg.AISettings("codex", "gpt-6-luna", "medium"),
            )
        self.assertIn("emperor", dumps)
        self.assertEqual(len(entries), len(theaters) + 1)
        order_types = [o["type"] for o in plan["orders"]]
        self.assertIn("offer_peace", order_types)
        self.assertNotIn("declare_war", order_types)
        # cqi 10 overridden by Emperor (appears once, not duplicated by Governor)
        self.assertEqual(sum(1 for o in plan["orders"] if o.get("cqi") == 10), 1)

    def test_imperial_config_toggles_and_dynamic_scaling(self) -> None:
        from ai_agent.faction_ai import imperial as imp

        def _make_empire(n_regs: int, *, n_armies: int = 4, wars: list[str] | None = None) -> dict[str, Any]:
            regs = [
                {
                    "key": f"reg_{i}",
                    "name": f"Town{i}",
                    "x": 50 + (i % 10) * 60,
                    "y": 100 + (i // 10) * 70,
                    "public_order": -25 if i == 0 else 10,
                    "sanitation": 4,
                    "squalor": 2,
                    "wealth": 400 + i * 20,
                    "build_options": [
                        {"kind": "upgrade", "slot_index": j, "building_key": f"b_{i}_{j}", "cost": 800, "create_time": 1}
                        for j in range(6)
                    ],
                    "adjacent": (
                        [{"key": f"ext_{i}", "owner": "war_enemy" if i < 2 else "neutral_peer"}]
                        if i < max(2, n_regs - 5)
                        else [{"key": f"reg_{(i + 1) % n_regs}", "owner": "emp"}]
                    ),
                }
                for i in range(n_regs)
            ]
            armies = [
                {"cqi": 100 + j, "name": f"Gen{j}", "x": 80 + j * 30, "y": 150, "unit_count": 8, "region_key": f"reg_{j % n_regs}"}
                for j in range(n_armies)
            ]
            return {
                "turn": 3,
                "season": 1,
                "our_faction": {
                    "key": "emp",
                    "name": "Empire",
                    "treasury": 20000,
                    "regions": regs,
                    "armies": armies,
                    "at_war_with": list(wars or []),
                },
                "notable_factions": [],
            }

        b10 = _make_empire(10)
        b20 = _make_empire(20, n_armies=4, wars=["war_enemy"])
        b40 = _make_empire(40, n_armies=8, wars=["war_enemy"])
        b68 = _make_empire(68, n_armies=11, wars=["war_enemy", "w2", "w3", "w4"])

        with mock.patch.object(cfg, "IMPERIAL_SCALING_ENABLED", True), \
             mock.patch.object(cfg, "IMPERIAL_MODE", "auto"), \
             mock.patch.object(cfg, "IMPERIAL_HYBRID_ENABLED", True), \
             mock.patch.object(cfg, "IMPERIAL_COUNCIL_ENABLED", True), \
             mock.patch.object(cfg, "IMPERIAL_REGION_THRESHOLD", 12), \
             mock.patch.object(cfg, "IMPERIAL_MODE_BY_FACTION", {}):
            # Auto progression by empire size
            self.assertEqual(imp.resolve_imperial_mode("emp", b10), "full")
            self.assertEqual(imp.resolve_imperial_mode("emp", b20), "hybrid")
            # Auto never escalates to council (token-heavy); only an explicit pick runs it
            self.assertEqual(imp.resolve_imperial_mode("emp", b40), "hybrid")
            self.assertEqual(imp.resolve_imperial_mode("emp", b68), "hybrid")
            self.assertEqual(imp.resolve_imperial_mode("emp", b40, override_mode="council"), "council")
            # Explicit CLI/function override bypasses config defaults
            self.assertEqual(imp.resolve_imperial_mode("emp", b40, override_mode="full"), "full")
            self.assertEqual(imp.resolve_imperial_mode("emp", b10, override_mode="hybrid"), "hybrid")

            # Master switch disables both modes cleanly
            with mock.patch.object(cfg, "IMPERIAL_SCALING_ENABLED", False):
                self.assertEqual(imp.resolve_imperial_mode("emp", b68), "full")

            # Council toggle off -> large empire safely stays Hybrid
            with mock.patch.object(cfg, "IMPERIAL_COUNCIL_ENABLED", False):
                self.assertEqual(imp.resolve_imperial_mode("emp", b68), "hybrid")

            # Dynamic Governor count grows smoothly with regions + war/army pressure
            self.assertEqual(imp.compute_theater_count(b20), 2)
            self.assertEqual(imp.compute_theater_count(b40), 3)
            self.assertEqual(
                imp.compute_theater_count(_make_empire(40, n_armies=10, wars=["w1", "w2", "w3", "w4"])),
                4,
            )
            self.assertEqual(imp.compute_theater_count(b68), 6)

            # Dynamic Hybrid caps huge neutral borders while preserving urgent crisis & war-border cities
            with mock.patch.object(cfg, "IMPERIAL_HYBRID_MAX_DETAILED_REGIONS", 12):
                hyb68 = imp.build_hybrid_briefing(b68)
            kept68 = {r["key"] for r in hyb68["our_faction"]["regions"]}
            self.assertEqual(len(kept68), 12)
            self.assertIn("reg_0", kept68)
            self.assertIn("reg_1", kept68)
            self.assertLessEqual(len(hyb68["our_faction"]["regions"][0]["build_options"]), 3)
            self.assertEqual(hyb68["our_faction"]["interior_summary"]["calm_interior_regions"], 56)

    def test_hybrid_keeps_full_detail_only_for_cities_that_are_not_quiet(self) -> None:
        from ai_agent.faction_ai import imperial as imp

        def city(key: str, neighbour: str = "emp", **flags: Any) -> dict[str, Any]:
            return {
                "key": key, "name": key.title(), "x": 1, "y": 2, "public_order": 50, "sanitation": 3, "squalor": 0,
                "garrison_unit_count": 5, "wealth": 100,
                "adjacent": [{"key": "n", "name": "N", "owner": neighbour}],
                "build_options": [{"kind": "upgrade", "slot_index": 0, "building_key": f"{key}_city_2", "cost": 900}],
                **flags,
            }

        quiet = [city("inner"), city("ally_border", "ally"), city("neutral_border", "neutral"), city("low_but_fine", public_order=-19)]
        detailed = [
            city("war_border", "foe"), city("unfriendly_border", "sour"), city("unknown_border", "stranger"),
            city("rebels_near", "att_fact_rebels"), city("unrest", public_order=-60), city("dirty", squalor=9),
            city("damaged", repair_options=[{"slot_index": 0}]), city("besieged", under_siege=True),
            city("reachable", exposure_1t={"ratio": 1.4}), city("big_neutral_army_near", "neutral", neutral_threat_1t={"units": 20}),
            city("ally_border_unrest", "ally", public_order=-20),
        ]
        brief = {
            "our_faction": {"key": "emp", "at_war_with": ["foe"], "regions": quiet + detailed, "armies": []},
            "notable_factions": [
                {"key": "foe", "attitude_tier": "bitter_enemy"}, {"key": "ally", "attitude_tier": "trusted_ally"},
                {"key": "neutral", "attitude_tier": "neutral"}, {"key": "sour", "attitude_tier": "unfriendly"},
                {"key": "att_fact_rebels", "attitude_tier": "neutral"},
            ],
        }
        our = imp.build_hybrid_briefing(brief)["our_faction"]
        self.assertEqual({r["key"] for r in our["regions"]}, {r["key"] for r in detailed})
        summary = our["interior_summary"]
        self.assertEqual(summary["quiet_cities"], [{"key": r["key"], "name": r["name"], "x": 1, "y": 2} for r in quiet])
        self.assertNotIn("other_border_cities", summary)
        with mock.patch.object(cfg, "IMPERIAL_HYBRID_MAX_DETAILED_REGIONS", 8):
            capped = imp.build_hybrid_briefing(brief)["our_faction"]
        self.assertEqual({c["key"] for c in capped["interior_summary"]["other_border_cities"]}, {"unfriendly_border", "unknown_border", "rebels_near"})
        self.assertIn("big_neutral_army_near", {r["key"] for r in capped["regions"]})
        # Their upgrades can still be ordered: the validator sees every owned city.
        self.assertEqual({u["region_key"] for u in summary["top_interior_upgrades"]}, {r["key"] for r in quiet})

    def test_executor_and_council_speed_and_safety_fixes(self) -> None:
        from ai_agent.faction_ai import imperial as imp

        # 1. set_stance DEFAULT + move_army same turn succeeds, while NaN coordinate is rejected cleanly.
        s = _sample_state()
        s["factions"][0]["forces"][1]["stance"] = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_SET_CAMP"
        s["factions"][0]["characters"][2]["movement_percent"] = 0
        b = br.build_briefing(s, "mk_fact_scotland")
        arm41 = next(a for a in b["our_faction"]["armies"] if a["cqi"] == 41)
        self.assertFalse(arm41["can_move"])
        valid, rejected = ex.validate_orders(
            [
                {"type": "set_stance", "cqi": 41, "stance": "DEFAULT"},
                {"type": "move_army", "cqi": 41, "x": 141, "y": 612},
                {"type": "move_army", "cqi": 38, "x": float("nan"), "y": 612},
            ],
            b,
        )
        self.assertEqual([v["type"] for v in valid], ["set_stance", "move_army"])
        self.assertEqual(len(rejected), 1)
        self.assertIn("numeric", rejected[0]["reason"])

        # 2. _retry_transient_immediate_batch retries only failed actions without replaying succeeded ones.
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            cmd_p = tdp / "cmd.json"
            res_p = tdp / "res.json"
            written_batches: list[dict[str, Any]] = []

            def fake_write(batch, _path):
                written_batches.append(batch)

            def fake_wait(cid, _path, **_kw):
                return {
                    "command_id": cid,
                    "status": "executed",
                    "actions": [{"type": "b", "ok": True, "message": "recovered"}],
                }

            orig_batch = {
                "command_id": "orig-1",
                "actions": [{"type": "a", "k": 1}, {"type": "b", "k": 2}],
            }
            orig_ack = {
                "command_id": "orig-1",
                "status": "partial_error",
                "actions": [
                    {"type": "a", "ok": True, "message": "already_ok"},
                    {"type": "b", "ok": False, "message": "busy_transient"},
                ],
            }
            with mock.patch.object(ex.sw_write, "write_command", side_effect=fake_write), \
                 mock.patch.object(ex.sw_write, "wait_for_result", side_effect=fake_wait):
                final_ack = ex._retry_transient_immediate_batch(
                    orig_batch,
                    orig_ack,
                    error_needle="busy_transient",
                    prefix="retry",
                    retry_wait_s=0.0,
                    command_path=cmd_p,
                    result_path=res_p,
                    timeout_s=5.0,
                    sleep_fn=lambda _s: None,
                )
            self.assertEqual(len(written_batches), 1)
            self.assertEqual(len(written_batches[0]["actions"]), 1)
            self.assertEqual(written_batches[0]["actions"][0]["type"], "b")
            self.assertEqual(final_ack["status"], "executed")
            self.assertEqual(final_ack["actions"][0]["message"], "already_ok")
            self.assertEqual(final_ack["actions"][1]["message"], "recovered")

        # 3. Council per-entity filtering and _merge_council_orders theater scope guard.
        emp_brief = {
            "our_faction": {
                "key": "emp",
                "treasury": 10000,
                "regions": [
                    {"key": "west_reg", "name": "West", "x": 50, "y": 500, "wealth": 500},
                    {"key": "east_reg", "name": "East", "x": 500, "y": 200, "wealth": 500},
                ],
                "armies": [
                    {"cqi": 1, "name": "WestGen", "x": 50, "y": 500, "region_key": "west_reg"},
                    {"cqi": 2, "name": "EastGen", "x": 500, "y": 200, "region_key": "east_reg"},
                ],
            },
            "notable_factions": [
                {
                    "key": "neighbor",
                    "nearby_regions": [
                        {"key": "near_west", "x": 60, "y": 500},
                        {"key": "near_east", "x": 510, "y": 200},
                    ],
                    "nearby_armies": [],
                }
            ],
        }
        theaters = imp.cluster_empire_theaters(emp_brief, max_theaters=2)
        west_th = next(t for t in theaters if "west_reg" in t["region_keys"])
        self.assertEqual([r["key"] for r in west_th["notable_factions"][0]["nearby_regions"]], ["near_west"])
        merged = imp._merge_council_orders(
            [
                {
                    "region_keys": {"west_reg"},
                    "army_cqis": {1},
                    "orders": [
                        {"type": "hold", "cqi": 1},
                        {"type": "hold", "cqi": 2},
                        {"type": "construct_building", "region_key": "east_reg", "slot_index": 0, "building_key": "b1"},
                    ],
                }
            ],
            {"orders": []},
            treasury=10000,
        )
        self.assertEqual(merged, [{"type": "hold", "cqi": 1}])

        # 4. Universal city_major vs city_minor secondary chain filtering blocks impossible builds.
        bm_state = _sample_state()
        bm_state["db_buildings"].update({
            "att_bld_roman_east_city_major_1": {"chain": "att_bch_all_city_major", "level": 1, "create_cost": 1000},
            "att_bld_roman_east_city_minor_generic_1": {"chain": "att_bch_all_city_minor", "level": 1, "create_cost": 1000},
            "att_bld_all_industry_major_generic_1": {"chain": "att_bch_all_industry_major", "level": 1, "create_cost": 900},
            "att_bld_roman_civic_major_1": {"chain": "att_bch_roman_civic_major", "level": 1, "create_cost": 900},
            "att_bld_all_agriculture_generic_1": {"chain": "att_bch_all_agriculture", "level": 1, "create_cost": 900},
        })
        bm_state["factions"][0]["regions"] = ["r_maj", "r_min"]
        bm_state["regions"] = [
            {
                "key": "r_maj",
                "name": "MajorCap",
                "owner": "mk_fact_scotland",
                "x": 100,
                "y": 500,
                "slots": [
                    {"slot_index": 0, "type": "primary", "has_building": True, "building": {"key": "att_bld_roman_east_city_major_1", "chain": "att_bch_all_city_major"}},
                    {"slot_index": 1, "type": "secondary", "has_building": False},
                    {"slot_index": 2, "type": "secondary", "has_building": True, "building": {"key": "att_bld_all_industry_major_generic_1", "chain": "att_bch_all_industry_major"}},
                ],
                "adjacent": [],
            },
            {
                "key": "r_min",
                "name": "MinorTown",
                "owner": "mk_fact_scotland",
                "x": 110,
                "y": 500,
                "slots": [
                    {"slot_index": 0, "type": "primary", "has_building": True, "building": {"key": "att_bld_roman_east_city_minor_generic_1", "chain": "att_bch_all_city_minor"}},
                    {"slot_index": 1, "type": "secondary", "has_building": False},
                    {"slot_index": 2, "type": "secondary", "has_building": True, "building": {"key": "att_bld_all_agriculture_generic_1", "chain": "att_bch_all_agriculture"}},
                ],
                "adjacent": [],
            },
        ]
        bm_brief = br.build_briefing(bm_state, "mk_fact_scotland")
        maj_opts = {o["building_key"] for r in bm_brief["our_faction"]["regions"] if r["key"] == "r_maj" for o in r["build_options"]}
        min_opts = {o["building_key"] for r in bm_brief["our_faction"]["regions"] if r["key"] == "r_min" for o in r["build_options"]}
        self.assertIn("att_bld_roman_civic_major_1", maj_opts)
        self.assertNotIn("att_bld_all_agriculture_generic_1", maj_opts)
        self.assertNotIn("att_bld_all_industry_major_generic_1", min_opts)
        self.assertNotIn("att_bld_roman_civic_major_1", min_opts)

    def test_watch_turns_defers_strategic_review_between_turns(self) -> None:
        import threading
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            state_path = tdp / "state.json"
            prompt_path = tdp / "scotland.txt"
            mem_path = tdp / "mem.json"
            prompt_path.write_text("Rule Scotland.", encoding="utf-8")

            s0 = _sample_state()
            s0["turn"] = 6
            state_path.write_text(json.dumps(s0), encoding="utf-8")
            m0 = mem.default_memory("mk_fact_scotland")
            m0["last_turn"] = 5
            mem.save_memory(mem_path, m0)

            call_idx = {"n": 0}
            seen_prompts: list[str] = []
            strat_started = threading.Event()
            strat_release = threading.Event()

            def fake_strat(*, agent, personality_prompt, memory, briefing, **_kw):
                strat_started.set()
                strat_release.wait(timeout=2.0)
                return {
                    "prompt": "strat",
                    "plan": {
                        "focus": "Consolidate northern border before crushing York",
                        "objective": {"region_key": "att_reg_eboracum", "required_cqis": [38]},
                        "priorities": ["Take York with 2 stacks"],
                    },
                }

            class FakeSession:
                session_kind = "single"
                uses_native_session = False

                def __init__(self, **_kw):
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, *_a):
                    pass

                def plan_prompt(self, prompt_text: str):
                    seen_prompts.append(prompt_text)
                    call_idx["n"] += 1
                    return {
                        "plan": {
                            "thought_summary": f"Turn action {call_idx['n']}",
                            "orders": [],
                            "memory_update": {"turn_note": f"Turn note {call_idx['n']}"},
                        }
                    }

                def close(self):
                    pass

            turn_seq = iter([6, 7])
            current_turn = {"val": 6}

            def fake_arm(fkey, **_kw):
                return {"command_id": f"h-{current_turn['val']}"}, {}

            def fake_wait_hold(_cid, **_kw):
                t = next(turn_seq)
                current_turn["val"] = t
                if t == 7:
                    # Wait for background strategic plan to finish while "player took turn 7"
                    strat_started.wait(timeout=2.0)
                    strat_release.set()
                    time.sleep(0.05)
                s_now = _sample_state()
                s_now["turn"] = t
                state_path.write_text(json.dumps(s_now), encoding="utf-8")
                return {
                    "status": "held",
                    "hold_result": {"after": {"turn_number": t, "faction": {"treasury": 2000}}},
                }

            with mock.patch.object(cfg, "STRATEGIC_PLAN_ASYNC", True), \
                 mock.patch.object(cfg, "STRATEGIC_PLAN_INTERVAL", 7), \
                 mock.patch.object(wt, "plan_strategic_review", side_effect=fake_strat), \
                 mock.patch.object(rt, "TurnSession", side_effect=FakeSession), \
                 mock.patch.object(rt, "refresh_live_state"), \
                 mock.patch.object(rt, "load_or_probe_terrain_map", return_value=None), \
                 mock.patch.object(rt, "submit_batches", return_value=[]), \
                 mock.patch.object(ex.sw_write, "write_command"), \
                 mock.patch.object(ex.sw_write, "wait_for_result", return_value={"status": "executed", "actions": [{}]}), \
                 mock.patch.object(rt, "_probe_live_recruit_pools", return_value={}), \
                 mock.patch.object(rt, "_probe_live_sieges", return_value=({}, {})), \
                 mock.patch.object(rt, "_probe_force_management", return_value=None):
                out = wt.watch_turns(
                    agent="agy",
                    model="gemini-3.8-flash-low",
                    thinking="low",
                    faction_key="mk_fact_scotland",
                    player_faction_key="mk_fact_england",
                    prompt_file=prompt_path,
                    memory_file=mem_path,
                    state_file=state_path,
                    max_turns=2,
                    lock_native_diplomacy=False,
                    check_running=False,
                    arm_fn=fake_arm,
                    wait_hold_fn=fake_wait_hold,
                    wait_phase_fn=lambda *_a, **_kw: {"status": "ready"},
                    release_fn=lambda *_a, **_kw: {"status": "released"},
                    probe_fn=lambda *_a, **_kw: ({"turn_number": 6, "is_player_turn": True, "blocking_ui": []}, {}),
                    sleep_fn=lambda _s: None,
                )

            self.assertEqual(out["status"], "completed")
            self.assertEqual(out["turns_handled"], 2)
            self.assertEqual(len(seen_prompts), 2)
            # Turn 7's tactical prompt already contains the between-turns background strategic plan!
            self.assertIn("Consolidate northern border before crushing York", seen_prompts[1])
            saved = mem.load_memory(mem_path, "mk_fact_scotland")
            self.assertEqual(saved["strategic_plan"]["focus"], "Consolidate northern border before crushing York")


class TestCompassInitiativeAndPrewarm(unittest.TestCase):
    def test_compass_bearing_and_distant_war_target_fallback(self) -> None:
        st = json.loads(json.dumps(_sample_state()))
        # England owns a distant fortress far to the NE (> 90 tiles from Edinburgh at 118, 632)
        st["regions"].append({
            "key": "att_reg_far_keep",
            "name": "Far Keep",
            "owner": "mk_fact_england",
            "x": 218,
            "y": 732,
            "public_order": 5,
            "under_siege": False,
            "garrison_unit_count": 4,
            "adjacent": [],
        })
        st["regions"] = [r for r in st["regions"] if r["key"] != "att_reg_eboracum"]
        st["factions"][1]["regions"] = ["att_reg_far_keep"]
        st["factions"][1]["forces"] = []
        st["factions"][1]["characters"] = []
        # Peaceful third faction within diplomacy ring (120 tiles S)
        st["regions"].append({
            "key": "att_reg_london",
            "name": "London",
            "owner": "mk_fact_france",
            "x": 118,
            "y": 510,
            "public_order": 10,
            "under_siege": False,
            "garrison_unit_count": 3,
            "adjacent": [],
        })
        st["factions"].append({
            "key": "mk_fact_france",
            "name": "Kingdom of France",
            "regions": ["att_reg_london"],
            "forces": [],
            "characters": [],
            "at_war_with": [],
            "allied_with": [],
            "trading_with": [],
        })

        brief = br.build_briefing(st, "mk_fact_scotland", include_map=False)
        self.assertNotIn("difficulty", brief)
        st["difficulty_level"] = -2
        brief_vh = br.build_briefing(st, "mk_fact_scotland", include_map=False)
        self.assertEqual(brief_vh["difficulty"], "very_hard")
        nf_by_key = {f["key"]: f for f in brief["notable_factions"]}
        self.assertEqual(nf_by_key["mk_fact_england"]["compass"], "NE of Edinburgh")
        # Even at ~137.8 tiles (> 90 war_nearby_radius), active-war enemy still exposes nearest settlement target!
        self.assertEqual(len(nf_by_key["mk_fact_england"]["nearby_regions"]), 1)
        self.assertEqual(nf_by_key["mk_fact_england"]["nearby_regions"][0]["key"], "att_reg_far_keep")
        self.assertGreater(nf_by_key["mk_fact_england"]["nearby_regions"][0]["distance_to_us"], 90.0)
        self.assertEqual(nf_by_key["mk_fact_france"]["compass"], "S of Edinburgh")

        compacted = pl._compact_notable_factions_for_prompt(brief["notable_factions"])
        self.assertEqual(compacted["tactical"][0]["dir"], "NE of Edinburgh")
        self.assertTrue(any("dir=S of Edinburgh" in row for row in compacted["distant"]))

    def test_home_raid_war_chest_surplus_and_rally_opportunities(self) -> None:
        st = json.loads(json.dumps(_sample_state()))
        # Give Scotland 18,500 treasury at war + two separate medium land stacks 20 tiles apart
        st["factions"][0]["treasury"] = 18500
        st["factions"][0]["losing_money"] = False
        units_8 = [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0} for _ in range(8)]
        units_9 = [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0} for _ in range(9)]
        st["factions"][0]["characters"] = [
            {
                "cqi": 11, "forename": "Robert", "surname": "", "x": 110, "y": 632,
                "region": "att_reg_eildon", "in_settlement": False, "movement_percent": 0, "force_cqi": 101,
            },
            {
                "cqi": 12, "forename": "Wallace", "surname": "", "x": 130, "y": 632,
                "region": "att_reg_eildon", "in_settlement": False, "movement_percent": 0, "force_cqi": 102,
            },
        ]
        st["factions"][0]["forces"] = [
            {
                "force_cqi": 101, "general_cqi": 11, "is_army": True, "is_garrison": False, "is_navy": False,
                "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": units_8,
            },
            {
                "force_cqi": 102, "general_cqi": 12, "is_army": True, "is_garrison": False, "is_navy": False,
                "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": units_9,
            },
        ]
        # Place English invading army directly inside Scotland's owned att_reg_eildon
        st["factions"][1]["characters"] = [
            {
                "cqi": 21, "forename": "Edward", "surname": "", "x": 119, "y": 630,
                "region": "att_reg_eildon", "in_settlement": False, "movement_percent": 20, "force_cqi": 201,
            },
        ]
        st["factions"][1]["forces"] = [
            {
                "force_cqi": 201, "general_cqi": 21, "is_army": True, "is_garrison": False, "is_navy": False,
                "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_LAND_RAID", "units": units_8,
            },
        ]

        brief = br.build_briefing(st, "mk_fact_scotland", include_map=False)
        self.assertNotIn("war_chest_surplus", brief["our_faction"])
        rallies = brief["our_faction"]["rally_opportunities"]
        self.assertEqual(len(rallies), 1)
        self.assertEqual({rallies[0]["cqi_a"], rallies[0]["cqi_b"]}, {11, 12})
        self.assertEqual(rallies[0]["dist"], 20.0)
        self.assertEqual((rallies[0]["mid_x"], rallies[0]["mid_y"]), (120, 632))

        eng_armies = [f for f in brief["notable_factions"] if f["key"] == "mk_fact_england"][0]["nearby_armies"]
        self.assertTrue(eng_armies[0]["raiding_home_soil"])

        prompt = pl.build_turn_prompt("Be bold.", mem.default_memory("mk_fact_scotland"), brief)
        self.assertIn("Home-territory intruders", prompt)
        self.assertIn("within ~5-6 tiles of the target", prompt)
        self.assertIn('|home_raid', prompt)

    def test_agy_session_prestart_spawns_once_and_watch_turns_closes_unused(self) -> None:
        from ai_agent.agy_agent.client import AgySession

        popen_calls: list[list[str]] = []

        class FakeProc:
            def __init__(self) -> None:
                self.stdin = mock.MagicMock()
                self.stdout = iter([])
                self.stderr = iter([])
                self.returncode = None

            def poll(self):
                return None

            def terminate(self) -> None:
                self.returncode = 0

            def wait(self, timeout=None) -> int:
                return 0

        with mock.patch("ai_agent.agy_agent.client.find_agy", return_value="agy.exe"), \
             mock.patch("ai_agent.agy_agent.client.subprocess.Popen", side_effect=lambda cmd, **_kw: popen_calls.append(cmd) or FakeProc()):
            sess = AgySession(model="gemini-3.8-flash-low", thinking="low", timeout=30.0)
            sess.prestart()
            sess.prestart()
            self.assertEqual(len(popen_calls), 1)
            self.assertEqual(sess._proc.stdin.write.call_count, 0)
            sess.close()

        # Verify watch_turns prewarms during FactionTurnStart -> FactionAboutToEndTurn and cleans up on popup exit
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            prompt_path = td_path / "prompt.txt"
            mem_path = td_path / "mem.json"
            state_path = td_path / "state.json"
            prompt_path.write_text("Hold the north.", encoding="utf-8")
            state_path.write_text(json.dumps(_sample_state()), encoding="utf-8")

            events: list[str] = []

            class FakeNativeAgy:
                is_alive = True

                def __init__(self, **_kw) -> None:
                    events.append("init")

                def prestart(self) -> None:
                    events.append("prestart")

                def close(self) -> None:
                    events.append("close")

            def fake_wait_phase(_fkey, **_kw):
                events.append("wait_phase")
                return {"status": "interrupted_popup", "reason": "diplomacy_dropdown"}

            with mock.patch("ai_agent.agy_agent.client.AgySession", FakeNativeAgy):
                res = wt.watch_turns(
                    agent="agy",
                    model="gemini-3.8-flash-low",
                    thinking="low",
                    faction_key="mk_fact_scotland",
                    player_faction_key="mk_fact_england",
                    prompt_file=prompt_path,
                    memory_file=mem_path,
                    state_file=state_path,
                    max_turns=1,
                    lock_native_diplomacy=False,
                    check_running=False,
                    arm_fn=lambda *_a, **_kw: ({"command_id": "h-1"}, {}),
                    wait_hold_fn=lambda *_a, **_kw: {"status": "held", "hold_result": {"after": {"turn_number": 4}}},
                    wait_phase_fn=fake_wait_phase,
                    release_fn=lambda *_a, **_kw: {"status": "released"},
                    probe_fn=lambda *_a, **_kw: ({"turn_number": 4, "is_player_turn": True, "blocking_ui": []}, {}),
                    sleep_fn=lambda _s: None,
                )

            self.assertEqual(res["status"], "stopped_on_popup")
            self.assertEqual(events, ["init", "prestart", "wait_phase", "close"])

        # Also verify handoff path passes prewarmed_session into run_faction_turn before asking
        with tempfile.TemporaryDirectory() as td2:
            td2_path = Path(td2)
            p2 = td2_path / "prompt.txt"
            m2 = td2_path / "mem.json"
            s2 = td2_path / "state.json"
            p2.write_text("Hold the north.", encoding="utf-8")
            s2.write_text(json.dumps(_sample_state()), encoding="utf-8")

            handoff_events: list[str] = []

            class FakeHandoffAgy:
                is_alive = True

                def __init__(self, **_kw) -> None:
                    handoff_events.append("init")

                def prestart(self) -> None:
                    handoff_events.append("prestart")

                def ask(self, _prompt: str) -> str:
                    handoff_events.append("ask")
                    return json.dumps({
                        "thought_summary": "Steady.",
                        "orders": [],
                        "memory_update": {"turn_note": "Held"},
                    })

                def close(self) -> None:
                    handoff_events.append("close")

            def ready_phase(_fkey, **_kw):
                handoff_events.append("wait_phase")
                return {"status": "ready"}

            with mock.patch.object(cfg, "STRATEGIC_PLAN_INTERVAL", 0), \
                 mock.patch.object(cfg, "STRATEGIC_PLAN_ASYNC", False), \
                 mock.patch("ai_agent.agy_agent.client.AgySession", FakeHandoffAgy), \
                 mock.patch.object(rt, "refresh_live_state"), \
                 mock.patch.object(rt, "load_or_probe_terrain_map", return_value=None), \
                 mock.patch.object(rt, "submit_batches", return_value=[]), \
                 mock.patch.object(ex.sw_write, "write_command"), \
                 mock.patch.object(ex.sw_write, "wait_for_result", return_value={"status": "executed", "actions": [{}]}), \
                 mock.patch.object(rt, "_probe_live_recruit_pools", return_value={}), \
                 mock.patch.object(rt, "_probe_live_sieges", return_value=({}, {})), \
                 mock.patch.object(rt, "_probe_force_management", return_value=None):
                res2 = wt.watch_turns(
                    agent="agy",
                    model="gemini-3.8-flash-low",
                    thinking="low",
                    faction_key="mk_fact_scotland",
                    player_faction_key="mk_fact_england",
                    prompt_file=p2,
                    memory_file=m2,
                    state_file=s2,
                    max_turns=1,
                    lock_native_diplomacy=False,
                    check_running=False,
                    arm_fn=lambda *_a, **_kw: ({"command_id": "h-2"}, {}),
                    wait_hold_fn=lambda *_a, **_kw: {"status": "held", "hold_result": {"after": {"turn_number": 4}}},
                    wait_phase_fn=ready_phase,
                    release_fn=lambda *_a, **_kw: {"status": "released"},
                    probe_fn=lambda *_a, **_kw: ({"turn_number": 4, "is_player_turn": False, "blocking_ui": []}, {}),
                    sleep_fn=lambda _s: None,
                )

            self.assertEqual(res2["status"], "completed")
            # Crucial ordering: native session prestarted BEFORE wait_phase, reused for ask without re-init, then closed on exit!
            self.assertEqual(handoff_events, ["init", "prestart", "wait_phase", "ask", "close"])

    def test_strip_json_trailing_comma_and_session_repair_retry(self) -> None:
        raw_trailing = '```json\n{"thought_summary": "Steady", "orders": [],}\n```'
        parsed = pl.extract_json_object(raw_trailing)
        self.assertEqual(parsed["thought_summary"], "Steady")

        # Native session retries once in-session when first JSON reply is malformed.
        calls: list[str] = []

        class RepairCodex:
            is_alive = True

            def __init__(self, **_kw) -> None:
                pass

            def ask(self, prompt: str) -> str:
                calls.append(prompt)
                if len(calls) == 1:
                    return '{"thought_summary": "Oops" "orders": []}'
                return '{"thought_summary": "Fixed", "orders": [], "memory_update": {}}'

            def close(self) -> None:
                pass

        with mock.patch("ai_agent.faction_ai.planner.codex_client.CodexSession", RepairCodex):
            sess = pl.TurnSession(agent="codex", reuse_context=True)
            out = sess.plan_prompt("Turn prompt")
            self.assertEqual(len(calls), 2)
            self.assertIn("invalid JSON", calls[1])
            self.assertEqual(out["plan"]["thought_summary"], "Fixed")
            sess.close()

    def test_watch_turns_no_false_reload_during_late_ai_turn_end(self) -> None:
        # Turn 1 has 2 watched factions, then minor factions still finish Turn 1 (is_player_turn=False, turn=1)
        # before Turn 2 starts. Probe returning (turn=1, is_player_turn=False) must NOT trigger save reload!
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            p1, p2 = td_path / "p1.txt", td_path / "p2.txt"
            m1, m2 = td_path / "m1.json", td_path / "m2.json"
            s1 = td_path / "state.json"
            p1.write_text("One", encoding="utf-8")
            p2.write_text("Two", encoding="utf-8")
            s1.write_text(json.dumps(_sample_state()), encoding="utf-8")

            probe_seq = iter([
                {"turn_number": 1, "is_player_turn": True, "blocking_ui": []},   # init
                {"turn_number": 1, "is_player_turn": False, "blocking_ui": []},  # after f1+f2 finish Turn 1, late Turn 1 AI
                {"turn_number": 2, "is_player_turn": True, "blocking_ui": []},   # Turn 2 begins
            ])
            wait_calls = {"n": 0}

            def fake_wait_any(pending_map, *, tick_fn=None, **_kw):
                wait_calls["n"] += 1
                if wait_calls["n"] == 3 and tick_fn is not None:
                    tick_fn()  # probes turn=1, is_player_turn=False while min_turns={f1:2, f2:2}
                fk = sorted(pending_map)[0]
                t_num = 1 if wait_calls["n"] <= 2 else 2
                return {"status": "held", "faction_key": fk, "hold_result": {"after": {"turn_number": t_num}}}

            turns_seen: list[tuple[str, int]] = []
            res = wt.watch_turns(
                agent="agy",
                faction_key="mk_fact_scotland",
                player_faction_key="mk_fact_england",
                prompt_file=p1,
                memory_file=m1,
                additional_factions={"mk_fact_wales": (p2, m2)},
                state_file=s1,
                max_turns=3,
                interactive=True,
                lock_native_diplomacy=False,
                check_running=False,
                arm_fn=lambda fk, min_turn=1, **_kw: ({"command_id": f"h-{fk}-{min_turn}"}, {}),
                wait_any_hold_fn=fake_wait_any,
                wait_phase_fn=lambda *_a, **_kw: {"status": "ready"},
                run_turn_fn=lambda faction_key="", **_kw: (
                    turns_seen.append((faction_key, 1 if len(turns_seen) < 2 else 2))
                    or {"turn": 1 if len(turns_seen) <= 2 else 2, "valid_orders": [], "rejected_orders": []}
                ),
                release_fn=lambda *_a, **_kw: {"status": "released"},
                probe_fn=lambda *_a, **_kw: (next(probe_seq, {"turn_number": 2, "is_player_turn": False, "blocking_ui": []}), {}),
                poll_interval_s=0.0,
                sleep_fn=lambda _s: None,
            )
            self.assertEqual(res["status"], "completed")
            self.assertEqual(res["turns_handled"], 3)

    def test_watch_turns_mid_ai_turn_manual_battle_rearms_peers_locks_and_skips_force_end_turn(self) -> None:
        # Multi-faction: Faction A attacks human during A's turn -> human fights a manual 3D battle
        # -> campaign Lua VM restarts (lua_session_id changes from sid-1 to sid-2) and turn advances
        # to player turn. Watcher must re-apply diplomacy locks, re-arm peer B's wiped hold, and
        # NOT issue force_end_turn on the player's turn.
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
                # Init probe
                {"turn_number": 1, "is_player_turn": True, "blocking_ui": [], "lua_session_id": "sid-1", "pending_command_ids": []},
                # final_settle_and_popups sees active battle popup
                {"turn_number": 1, "is_player_turn": False, "active_faction": "mk_fact_scotland", "blocking_ui": [{"id": "popup_pre_battle"}], "pending_battle": {"is_active": True}, "lua_session_id": "sid-1"},
                # After human finishes manual 3D battle: Lua VM restarted (sid-2) and turn already returned to player!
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
            # Locks applied initially (2 factions) AND re-applied after mid-turn VM reset (2 factions) = 4
            self.assertEqual(len(lock_calls), 4)
            # Peer mk_fact_wales was re-armed after the mid-turn VM reset!
            wales_arms = [a for a in armed_calls if a[0] == "mk_fact_wales"]
            self.assertEqual(len(wales_arms), 2)
            # Must NOT force_end_turn when turn already advanced to player turn after the 3D battle!
            self.assertEqual(release_force_flags, [False])

    def test_watch_turns_session_id_change_triggers_rearm_even_when_hold_requeued(self) -> None:
        # Even when non-bundled command.json re-queues the old hold ID into pending_command_ids
        # after a Lua VM restart, a changed lua_session_id must still trigger lock + hold recovery.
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
                # Post-order probe still sees the held turn, before the next hold is armed.
                {"turn_number": 1, "is_player_turn": False, "active_faction": "att_fact_eastern_roman_empire",
                 "blocking_ui": [], "lua_session_id": "sid-1", "pending_command_ids": []},
                # Lua VM restarted (sid-2) even though h-2 was re-queued by M.poll()!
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
                    tick_fn()  # sees sid-1 -> sid-2 even though h-2 is in pending_command_ids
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

    def test_diplomacy_policy_guardrails_and_pipe_server(self) -> None:
        policy = {
            "auto_accept": ["trade_agreement", "non_aggression_pact"],
            "auto_reject": ["military_access"],
            "factions": {"mk_fact_enemy_friend": "reject"},
        }
        # Auto-accept routine trade agreement from non-human AI with 0 gold demanded
        dec_ok = wt.evaluate_diplomacy_policy(
            policy,
            {"proposer": "mk_fact_france", "actions": "trade_agreement,non_aggression_pact", "offer_gold": 200, "demand_gold": 0},
            player_faction_key="mk_fact_england",
            own_war_with=["mk_fact_rebels"],
        )
        self.assertIsNotNone(dec_ok)
        self.assertTrue(dec_ok[0])

        # Never auto-handle human player, gold demand, active war enemy, peace/alliance, or unconfigured terms
        self.assertIsNone(wt.evaluate_diplomacy_policy(
            policy, {"proposer": "mk_fact_england", "actions": "trade_agreement", "demand_gold": 0},
            player_faction_key="mk_fact_england",
        ))
        self.assertIsNone(wt.evaluate_diplomacy_policy(
            policy, {"proposer": "mk_fact_france", "actions": "trade_agreement", "demand_gold": 500},
            player_faction_key="mk_fact_england",
        ))
        self.assertIsNone(wt.evaluate_diplomacy_policy(
            policy, {"proposer": "mk_fact_rebels", "actions": "trade_agreement", "demand_gold": 0},
            player_faction_key="mk_fact_england", own_war_with=["mk_fact_rebels"],
        ))
        self.assertIsNone(wt.evaluate_diplomacy_policy(
            policy, {"proposer": "mk_fact_france", "actions": "peace,trade_agreement", "demand_gold": 0},
            player_faction_key="mk_fact_england",
        ))
        self.assertIsNone(wt.evaluate_diplomacy_policy(
            policy, {"proposer": "mk_fact_france", "actions": "defensive_alliance", "demand_gold": 0},
            player_faction_key="mk_fact_england",
        ))

        if wt.os.name == "nt":
            import uuid

            pipe_name = rf"\\.\pipe\tw_attila_test_{uuid.uuid4().hex[:8]}"
            srv = wt._DipRpcPipeServer(
                lambda offer: {"request_id": offer["request_id"], "accept": True, "reason": "ok"},
                pipe_name=pipe_name,
            )
            self.assertTrue(srv.start())
            try:
                time.sleep(0.05)
                with open(pipe_name, "r+b", buffering=0) as ph:
                    ph.write(b'{"request_id":"req-p1","actions":"trade_agreement"}\n')
                    line = ph.readline().decode("utf-8")
                self.assertEqual(json.loads(line)["accept"], True)
            finally:
                srv.stop()

    def test_parallel_fanout_cache_hit_and_invalidation(self) -> None:
        from ai_agent.faction_ai import diplomatic_chat

        scotland = cfg.FACTION_KEY
        wales = "mk_fact_wales"
        france = "mk_fact_france"

        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            ps, pw, pf = tdp / "ps.txt", tdp / "pw.txt", tdp / "pf.txt"
            ms, mw, mf = tdp / "ms.json", tdp / "mw.json", tdp / "mf.json"
            sp = tdp / "state.json"
            chat_dir = tdp / "chat"
            for p, txt in ((ps, "IDENTITY_SCOTLAND_UNIT"), (pw, "IDENTITY_WALES_UNIT"), (pf, "IDENTITY_FRANCE_UNIT")):
                p.write_text(txt, encoding="utf-8")

            st = _sample_state()
            st["factions"][2].update(key=wales, treasury=2000, regions=[], characters=[], forces=[])
            st["factions"].append({
                **st["factions"][2], "key": france, "name": "France", "treasury": 2500, "regions": [], "characters": [], "forces": [],
            })
            sp.write_text(json.dumps(st), encoding="utf-8")

            b_s = br.build_briefing(st, scotland)
            b_w = br.build_briefing(st, wales)
            b_w2 = copy.deepcopy(b_w)
            b_w2["our_faction"]["treasury"] = 1200
            fp1 = rt.compute_turn_invalidation_fingerprint(b_w)
            fp2 = rt.compute_turn_invalidation_fingerprint(b_w2)
            self.assertNotEqual(fp1, fp2)
            replan_prompt, major = rt.build_invalidation_replan_prompt(b_w, b_w2)
            self.assertFalse(major)
            self.assertIn("1200", replan_prompt or "")

            b_war = copy.deepcopy(b_w)
            b_war["our_faction"]["at_war_with"] = [scotland]
            _rp, major_war = rt.build_invalidation_replan_prompt(b_w, b_war)
            self.assertTrue(major_war)

            # End-to-end watch_turns fan-out: wales hits CACHE HIT, france sees treasury/chat change -> WARM REPLAN!
            calls: list[tuple[str, bool]] = []

            class FakeSess:
                uses_native_session = True
                is_alive = True
                has_context = True
                session_kind = "fake"

                def __init__(self, **_kw):
                    self.n = 0
                    self.tag: str | None = None

                def prestart(self):
                    pass

                def ask(self, prompt: str) -> str:
                    self.n += 1
                    is_replan = "PRE-TURN DRAFT INVALIDATED" in prompt
                    if "IDENTITY_SCOTLAND_UNIT" in prompt:
                        self.tag = "scot"
                    elif "IDENTITY_WALES_UNIT" in prompt:
                        self.tag = "wales"
                    elif "IDENTITY_FRANCE_UNIT" in prompt:
                        self.tag = "france"
                    tag = self.tag or "france"
                    if not ("=== LIVE DIPLOMATIC TALK" in prompt or "court exchange" in prompt.lower() or "Replies from other factions' courts:" in prompt):
                        calls.append((tag, is_replan))
                    if tag == "scot" and self.n == 1:
                        return json.dumps({
                            "thought_summary": "S1",
                            "orders": [],
                            "diplomatic_messages": [{"recipient": france, "text": "Hail France"}],
                            "memory_update": {},
                        })
                    return json.dumps({"thought_summary": f"done-{tag}", "orders": [], "memory_update": {}})

                def ask_parsed(self, prompt: str, parser):
                    raw = self.ask(prompt)
                    return {"prompt": prompt, "raw_reply": raw, "raw": raw, "parsed": parser(raw), "plan": parser(raw)}

                def plan_prompt(self, prompt: str, _meta=None):
                    return self.ask_parsed(prompt, pl.extract_json_object)

                def close(self):
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, *_a):
                    self.close()

            seq = iter([scotland, wales, france])
            state_v = {"turn": 0}

            def fake_wait_phase(fk, **_kw):
                if fk == scotland:
                    return {
                        "status": "ready",
                        "prepared": {
                            "state_request_id": "req-t4",
                            "treaty": {},
                            "force_management": {"army_count": 2, "army_cap": 3},
                            "peers": {
                                wales: {"treaty": {}, "force_management": {"army_count": 0, "army_cap": 2}},
                                france: {"treaty": {}, "force_management": {"army_count": 0, "army_cap": 2}},
                            },
                        },
                    }
                if fk == france:
                    # Simulate France receiving an incoming treaty change after Scotland ran
                    st_f = json.loads(sp.read_text(encoding="utf-8"))
                    for f in st_f["factions"]:
                        if f["key"] == france:
                            f["non_aggression_pacts_with"] = ["mk_fact_wales"]
                    st_f["request_id"] = "req-t4-fr"
                    sp.write_text(json.dumps(st_f), encoding="utf-8")
                    return {
                        "status": "ready",
                        "prepared": {
                            "state_request_id": "req-t4-fr",
                            "treaty": {"non_aggression_pacts_with": ["mk_fact_wales"]},
                            "force_management": {"army_count": 0, "army_cap": 2},
                        },
                    }
                return {
                    "status": "ready",
                    "prepared": {
                        "state_request_id": "req-t4",
                        "treaty": {},
                        "force_management": {"army_count": 0, "army_cap": 2},
                    },
                }

            st["request_id"] = "req-t4"
            sp.write_text(json.dumps(st), encoding="utf-8")
            audit_rows = []
            with (
                mock.patch.object(cfg, "STRATEGIC_PLAN_INTERVAL", 0),
                mock.patch.object(cfg, "STRATEGIC_PLAN_ASYNC", False),
                mock.patch.object(rt, "TurnSession", FakeSess),
                mock.patch.object(wt._rt_mod, "TurnSession", FakeSess),
                mock.patch.object(pl, "send_agy_message", return_value=json.dumps({"reply": "Agreed."})),
                mock.patch.object(rt, "refresh_live_state"),
                mock.patch.object(rt, "load_or_probe_terrain_map", return_value=None),
                mock.patch.object(rt, "submit_batches", return_value=[]),
                mock.patch.object(wt.sw_write, "write_command"),
                mock.patch.object(wt.sw_write, "wait_for_result", return_value={"status": "executed"}),
            ):
                out = wt.watch_turns(
                    agent="agy",
                    faction_key=scotland,
                    player_faction_key="mk_fact_england",
                    prompt_file=ps,
                    memory_file=ms,
                    additional_factions={wales: (pw, mw), france: (pf, mf)},
                    state_file=sp,
                    command_path=tdp / "cmd.json",
                    result_path=tdp / "res",
                    chat_dir=chat_dir,
                    max_turns=3,
                    lock_native_diplomacy=False,
                    check_running=False,
                    arm_fn=lambda fk, min_turn=1, **_kw: ({"command_id": f"h-{fk}-{min_turn}"}, {}),
                    wait_any_hold_fn=lambda pend, **_kw: {
                        "status": "held",
                        "faction_key": next(seq),
                        "hold_result": {"after": {"turn_number": 4}},
                    },
                    wait_phase_fn=fake_wait_phase,
                    release_fn=lambda *_a, **_kw: {"status": "released"},
                    probe_fn=lambda *_a, **_kw: ({"turn_number": 4, "is_player_turn": False, "blocking_ui": []}, {}),
                    on_audit_fn=audit_rows.append,
                    sleep_fn=lambda _s: None,
                )
            self.assertEqual(out["status"], "completed")
            # Wales cached Step 1 cleanly with ZERO extra LLM call (only 1 Wales call total!);
            # France saw changed treasury and issued 1 speculative + 1 warm delta replan!
            wales_calls = [c for c in calls if c[0] == "wales"]
            france_calls = [c for c in calls if c[0] == "france"]
            self.assertEqual(wales_calls, [("wales", False)])
            self.assertTrue(any(r is True for _, r in france_calls))
            outcomes = {row["faction_key"]: row for row in audit_rows if row["event"] == "speculative_result"}
            self.assertIn(outcomes[wales]["status"], ("exact_hit", "validated_hit"))
            self.assertEqual(outcomes[france]["status"], "warm_replan")
            self.assertTrue(outcomes[france]["reason"])

    def test_pruned_followup_triggers_and_deferred_post_writes(self) -> None:
        st = _sample_state()
        st["factions"][0]["treasury"] = 100
        prev_b = br.build_briefing(st, "mk_fact_scotland")
        next_b = copy.deepcopy(prev_b)
        triggers, _delta = rt._assess_step_and_build_delta(
            prev_briefing=prev_b,
            next_briefing=next_b,
            step_valid=[{"type": "raise_army", "region_key": "att_reg_eildon"}],
            step_rejected=[],
            step_acks=[{"actions": [{"type": "raise_army", "ok": True}, {"type": "construct_building", "ok": False}]}],
            step_imm=[],
            succeeded_builds=[],
            failed_builds=[{"region_key": "att_reg_eildon", "slot_index": 1, "message": "failed"}],
            failed_repairs=[],
            deal_outcomes=[],
            retry_failed_builds=True,
            live_refreshed=False,
        )
        # Broke treasury (100 < cost) must skip both build_or_repair_retry and army_raised
        self.assertNotIn("build_or_repair_retry", triggers)
        self.assertNotIn("army_raised", triggers)

        # Verify defer_post_writes=True defers save_memory & mailbox send until post_write_fn runs,
        # and multi-recipient court replies omit ascii_map & build_options while running concurrently.
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            p_f, m_f = tdp / "pf.txt", tdp / "mf.json"
            p_w, m_w = tdp / "pw.txt", tdp / "mw.json"
            p_e, m_e = tdp / "pe.txt", tdp / "me.json"
            sp = tdp / "state.json"
            chat_dir = tdp / "chat"
            for p, txt in ((p_f, "Scot"), (p_w, "Wales"), (p_e, "France")):
                p.write_text(txt, encoding="utf-8")
            st2 = _sample_state()
            st2["factions"][2].update(key="mk_fact_wales", regions=[], characters=[], forces=[])
            st2["factions"].append({**st2["factions"][2], "key": "mk_fact_france", "name": "France", "regions": [], "characters": [], "forces": []})
            sp.write_text(json.dumps(st2), encoding="utf-8")

            seen_court_prompts: list[dict] = []

            def fake_court(prompt, **_kw):
                if "=== LIVE DIPLOMATIC TALK WITH" in prompt:
                    seen_court_prompts.append(prompt)
                    return json.dumps({"reply": "Agreed."})
                if len(seen_court_prompts) == 0:
                    return json.dumps({
                        "thought_summary": "Talk to both courts",
                        "orders": [],
                        "diplomatic_messages": [
                            {"recipient": "mk_fact_wales", "text": "Hi Wales"},
                            {"recipient": "mk_fact_france", "text": "Hi France"},
                            {"recipient": "mk_fact_england", "text": "Offline human note"},
                        ],
                        "memory_update": {"turn_note": "Deferred save test"},
                    })
                return json.dumps({"thought_summary": "Done", "orders": [], "memory_update": {"turn_note": "Deferred save test"}})

            with (
                mock.patch.object(pl, "send_agy_message", side_effect=fake_court),
                mock.patch.object(rt, "load_or_probe_terrain_map", return_value=None),
                mock.patch.object(rt, "submit_batches", return_value=[]),
            ):
                res = rt.run_faction_turn(
                    agent="agy",
                    faction_key="mk_fact_scotland",
                    player_faction_key="mk_fact_england",
                    prompt_file=p_f,
                    memory_file=m_f,
                    state_file=sp,
                    refresh_state=False,
                    execute=True,
                    save_mem=True,
                    strategic_review=False,
                    defer_post_writes=True,
                    chat_dir=chat_dir,
                    chat_profiles={"mk_fact_wales": (p_w, m_w), "mk_fact_france": (p_e, m_e)},
                    chat_ai_settings={"mk_fact_wales": cfg.AISettings("agy", "m", "low"), "mk_fact_france": cfg.AISettings("agy", "m", "low")},
                    chat_recipients={"mk_fact_wales", "mk_fact_france", "mk_fact_england"},
                )
            self.assertFalse(m_f.exists())
            self.assertFalse(res["memory_saved"])
            self.assertEqual(len(seen_court_prompts), 2)
            for cp in seen_court_prompts:
                self.assertNotIn("ascii_map", cp)
                self.assertNotIn("build_options", cp)
            res["post_write_fn"]()
            self.assertTrue(m_f.exists())
            saved_mem = json.loads(m_f.read_text(encoding="utf-8"))
            self.assertIn("Deferred save test", " ".join(saved_mem.get("recent_history", [])))

    def test_model_order_receipts_and_legacy_memories_hide_human_dispatch(self) -> None:
        message = "dispatched_to_human actions=trade_agreement"
        raw = [{"status": "executed", "actions": [{"type": "propose_deal", "ok": True, "message": message}]}]
        receipts = rt._extract_immediate_results(raw)
        self.assertEqual(receipts[0]["message"], "dispatched actions=trade_agreement")
        self.assertEqual(raw[0]["actions"][0]["message"], message)
        legacy = {"last_order_results": [{"order_counts": {"propose_deal": 1}, "succeeded": [message]}]}
        clean = mem.memory_for_prompt(legacy)
        self.assertEqual(clean["last_order_results"][0]["succeeded"], ["dispatched actions=trade_agreement"])
        self.assertEqual(legacy["last_order_results"][0]["succeeded"], [message])
        raw_memory = {"last_order_results": [{"immediate_results": raw[0]["actions"]}]}
        self.assertNotIn("dispatched_to_human", json.dumps(mem.memory_for_prompt(raw_memory)))

    def test_field_army_reinforcements_reach_the_compact_prompt(self) -> None:
        support = {"defending_armies": [{"cqi": 123, "unit_count": 9, "distance": 6.0}]}
        factions = [{"key": "mk_fact_england", "nearby_armies": [{"cqi": 42, "potential_reinforcements": support}]}]
        compact = pl._compact_notable_factions_for_prompt(factions)
        self.assertEqual(compact["tactical"][0]["armies"][0]["reinf"], support)

    def test_new_third_party_vassal_invalidates_only_relevant_speculative_orders(self) -> None:
        earlier = {
            "turn": 4, "our_faction": {"key": "mk_fact_scotland", "treasury": 1000},
            "notable_factions": [
                {"key": "mk_fact_england", "vassals": ["mk_fact_ireland"]},
                {"key": "mk_fact_wales"},
            ],
        }
        later = copy.deepcopy(earlier)
        later["notable_factions"][0]["vassals"].append("mk_fact_wales")
        later["notable_factions"][1]["vassal_of"] = ["mk_fact_england"]
        self.assertNotEqual(
            rt.compute_turn_invalidation_fingerprint(earlier),
            rt.compute_turn_invalidation_fingerprint(later),
        )
        # Unrelated third-party vassal change does not invalidate an unrelated plan.
        self.assertEqual(
            rt.can_fast_validate_speculative_plan(earlier, later, {"orders": []}),
            (True, "validated_hit"),
        )
        # Declaring war on a faction whose vassal status just changed DOES invalidate.
        self.assertEqual(
            rt.can_fast_validate_speculative_plan(
                earlier,
                later,
                {"orders": [{"type": "declare_war", "target_faction_key": "mk_fact_wales"}]},
            ),
            (False, "vassal_relationships_changed"),
        )
        # Being at war with a faction whose vassal status just changed also invalidates.
        earlier_war = copy.deepcopy(earlier)
        later_war = copy.deepcopy(later)
        earlier_war["our_faction"]["at_war_with"] = ["mk_fact_wales"]
        later_war["our_faction"]["at_war_with"] = ["mk_fact_wales"]
        self.assertEqual(
            rt.can_fast_validate_speculative_plan(earlier_war, later_war, {"orders": []}),
            (False, "vassal_relationships_changed"),
        )

    def test_optimization_v2_briefing_validation_speculative_and_court_telemetry(self) -> None:
        # 1. constructing_slots, unbuilt_locked_slots, and Tier-2-only chains ('*_2' at level>=1) are excluded
        st = _sample_state()
        st["db_buildings"]["mk_tier2_only_2"] = {"chain": "mk_chain_t2_only", "level": 1, "create_cost": 1500, "create_time": 2, "upkeep_cost": 0}
        st["factions"][0]["treasury"] = 8000
        # Edinburgh slots: 0=primary, 1=secondary empty (make busy via constructing), 2=add empty unbuilt slot
        st["regions"][0]["slots"].append({"name": "att_reg_eildon:2", "type": "secondary", "has_building": False})
        cache: dict = {}
        b_filt = br.build_briefing(
            st,
            "mk_fact_scotland",
            busy_slots={"att_reg_eildon:1"},
            unbuilt_locked_slots={"att_reg_eildon:2"},
            derived_cache=cache,
        )
        ed = next(r for r in b_filt["our_faction"]["regions"] if r["key"] == "att_reg_eildon")
        self.assertFalse(any(o.get("building_key") == "mk_tier2_only_2" for o in ed["build_options"]))
        self.assertFalse(any(o.get("slot_index") in (1, 2) for o in ed["build_options"]))

        # Reuse derived_cache across a second faction without mixing treaty lists
        b_eng = br.build_briefing(st, "mk_fact_england", derived_cache=cache)
        self.assertEqual(b_eng["our_faction"]["key"], "mk_fact_england")

        # 2. can_trade enforcement on total_regions>0 targets + inline raise_army.recruit_units + bundled submit_batches
        st_tr = _sample_state()
        st_tr["factions"].append({
            "key": "mk_fact_farland", "name": "Farland", "regions": ["att_reg_far"],
            "treasury": 1000, "at_war_with": [], "allied_with": [], "trading_with": [],
            "non_aggression_pacts_with": [], "characters": [], "forces": [],
        })
        st_tr["regions"].append({
            "key": "att_reg_far", "name": "Far", "owner": "mk_fact_farland", "x": 400, "y": 400,
            "slots": [], "adjacent": [], "garrison_unit_count": 3,
        })
        b_tr = br.build_briefing(
            st_tr,
            "mk_fact_scotland",
            force_management={"army_count": 2, "army_cap": 4, "can_raise_army": True, "candidates": [{"cqi": 901, "name": "Malcolm", "cost": 0}]},
        )
        b_tr["notable_factions"].append({"key": "mk_fact_farland", "relation": "neutral", "total_regions": 1})
        v_tr, r_tr = ex.validate_orders([
            {"type": "propose_deal", "target_faction_key": "mk_fact_farland", "actions": ["non_aggression_pact", "trade_agreement"]},
            {"type": "raise_army", "region_key": "att_reg_eildon", "recruit_units": ["mk_sco_t1_spearmen"]},
        ], b_tr)
        self.assertEqual(r_tr, [])
        self.assertEqual(v_tr[0]["actions"], ["non_aggression_pact"])
        self.assertEqual(v_tr[1]["recruit_units"], ["mk_sco_t1_spearmen"])
        batches = ex.build_state_writer_batches(v_tr, "mk_fact_scotland", mid_turn=True)
        self.assertEqual(len(batches), 2)
        self.assertEqual(batches[0]["actions"][0]["recruit_units"], ["mk_sco_t1_spearmen"])

        # Bundled submit_batches combines eligible batches (raise_army with recruit_units is
        # intentionally unbundled so recruitment can wait for MUSTER).
        v_bun, r_bun = ex.validate_orders([
            {"type": "propose_deal", "target_faction_key": "mk_fact_farland", "actions": ["non_aggression_pact"]},
            {"type": "raise_army", "region_key": "att_reg_eildon"},
        ], b_tr)
        self.assertEqual(r_bun, [])
        bun_batches = ex.build_state_writer_batches(v_bun, "mk_fact_scotland", mid_turn=True)
        self.assertEqual(len(bun_batches), 2)

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            cmd_p = td_p / "command.json"
            res_p = td_p / "result.json"
            written: list[dict] = []

            def fake_write_bun(bcmd, _p):
                written.append(bcmd)
                res_p.write_text(json.dumps({
                    "command_id": bcmd["command_id"],
                    "status": "executed",
                    "turn_phase": "bundle",
                    "results": [
                        {"command_id": sub["command_id"], "status": "executed", "actions": [{"type": a["type"], "ok": True, "message": "ok"} for a in sub["actions"]]}
                        for sub in bcmd["commands"]
                    ],
                }), encoding="utf-8")

            with mock.patch.object(ex.sw_write, "write_command", side_effect=fake_write_bun):
                acks = ex.submit_batches(bun_batches, command_path=cmd_p, result_path=res_p)
            self.assertEqual(len(written), 1)
            self.assertIn("commands", written[0])
            self.assertEqual(len(acks), 2)

        # 3. _visible_enemy_sets excludes neutrals; routine 0-gold NAP+trade & inline raise skip Step 2
        b_peace = copy.deepcopy(b_eng)
        b_peace["our_faction"]["at_war_with"] = []
        b_peace["notable_factions"] = [
            {"key": "mk_fact_neutral", "relation": "neutral", "nearby_armies": [{"cqi": 999}], "nearby_regions": [{"key": "reg_x"}]}
        ]
        ecqis, eregs = rt._visible_enemy_sets(b_peace)
        self.assertEqual((ecqis, eregs), (set(), set()))

        self.assertTrue(rt._is_routine_zero_gold_deal_reject({"actions": ["non_aggression_pact", "trade_agreement"], "offer_gold": 0, "demand_gold": 0}))
        self.assertFalse(rt._is_routine_zero_gold_deal_reject({"actions": ["peace", "trade_agreement"], "offer_gold": 0, "demand_gold": 0}))
        self.assertFalse(rt._is_routine_zero_gold_deal_reject({"actions": ["non_aggression_pact"], "offer_gold": 500, "demand_gold": 0}))
        self.assertFalse(rt._raise_army_needs_followup(
            [{"actions": [{"type": "raise_army", "ok": True, "return_value": {"force_cqi": 77, "recruited": [{"unit_key": "u1", "ok": True}]}}]}],
            [{"type": "raise_army", "region_key": "att_reg_edinburgh", "recruit_units": ["u1"]}],
        ))

        # 4. Speculative Layer 2 accepts harmless treasury/neutral drift, but rejects unaffordable orders or explicit drift cap
        spec_b = br.build_briefing(_sample_state(), "mk_fact_scotland")
        spec_plan = {"orders": [{"type": "move_army", "cqi": 38, "x": 140, "y": 620}]}
        live_ok = copy.deepcopy(spec_b)
        live_ok["our_faction"]["treasury"] = int(spec_b["our_faction"]["treasury"]) + 80
        live_ok["notable_factions"].append({"key": "mk_fact_far", "relation": "neutral", "total_regions": 2})
        ok_val, _ = rt.can_fast_validate_speculative_plan(spec_b, live_ok, spec_plan)
        self.assertTrue(ok_val)

        live_tr_shift = copy.deepcopy(spec_b)
        live_tr_shift["our_faction"]["treasury"] = max(0, int(spec_b["our_faction"]["treasury"]) - 1200)
        ok_shift, _ = rt.can_fast_validate_speculative_plan(spec_b, live_tr_shift, spec_plan)
        self.assertTrue(ok_shift)
        ok_bad, reason_bad = rt.can_fast_validate_speculative_plan(spec_b, live_tr_shift, spec_plan, treasury_drift_limit=400)
        self.assertFalse(ok_bad)
        self.assertEqual(reason_bad, "treasury_drift")

        # Unread inbox arrival, reinforced/moved enemy, non-war treaty, own army strength drop, and strategic_plan update all invalidate
        self.assertEqual(
            rt.can_fast_validate_speculative_plan(spec_b, spec_b, spec_plan, spec_inbox_sig=[], live_inbox_sig=[("msg1", 5)]),
            (False, "inbox_changed"),
        )
        self.assertEqual(
            rt.can_fast_validate_speculative_plan(spec_b, spec_b, spec_plan, spec_strategic_plan=None, live_strategic_plan={"focus": "Take York"}),
            (False, "strategic_plan_changed"),
        )
        live_treaty = copy.deepcopy(spec_b)
        live_treaty["our_faction"]["non_aggression_pacts_with"] = ["mk_fact_wales"]
        self.assertEqual(
            rt.can_fast_validate_speculative_plan(spec_b, live_treaty, spec_plan),
            (False, "treaties_changed"),
        )
        live_weak = copy.deepcopy(spec_b)
        live_weak["our_faction"]["armies"][0]["men"] = 120
        self.assertEqual(
            rt.can_fast_validate_speculative_plan(spec_b, live_weak, spec_plan),
            (False, "own_army_changed:38:men"),
        )
        live_enemy_reinf = copy.deepcopy(spec_b)
        for nf in live_enemy_reinf["notable_factions"]:
            if nf.get("nearby_armies"):
                nf["nearby_armies"][0]["unit_count"] = int(nf["nearby_armies"][0].get("unit_count") or 0) + 8
                break
        self.assertEqual(
            rt.can_fast_validate_speculative_plan(spec_b, live_enemy_reinf, spec_plan),
            (False, "enemy_state_changed"),
        )

        # 5. Court reply telemetry logged inside planning
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            sp = td_p / "state.json"
            mp = td_p / "mem.json"
            p_f = td_p / "scotland.txt"
            p_e = td_p / "england.txt"
            m_e = td_p / "mem_e.json"
            chat_d = td_p / "chat"
            sp.write_text(json.dumps(st_tr), encoding="utf-8")
            p_f.write_text("You lead Scotland.", encoding="utf-8")
            p_e.write_text("You lead Farland.", encoding="utf-8")
            court_calls = {"n": 0}

            def fake_llm_court(prompt, **_kw):
                if "LIVE DIPLOMATIC TALK" in prompt:
                    court_calls["n"] += 1
                    return json.dumps({"reply": "Agreed on borders."})
                if court_calls["n"] == 0:
                    return json.dumps({
                        "thought_summary": "Talk to Farland",
                        "orders": [],
                        "diplomatic_messages": [{"recipient": "mk_fact_farland", "text": "Peace?"}],
                        "memory_update": {"turn_note": "Court note"},
                    })
                return json.dumps({"thought_summary": "Done", "orders": [], "memory_update": {"turn_note": "Court note"}})

            with (
                mock.patch.object(pl, "send_codex_message", side_effect=fake_llm_court),
                mock.patch.object(rt, "load_or_probe_terrain_map", return_value=None),
                mock.patch.object(rt, "submit_batches", return_value=[]),
            ):
                out_c = rt.run_faction_turn(
                    agent="codex",
                    faction_key="mk_fact_scotland",
                    player_faction_key="mk_fact_england",
                    prompt_file=p_f,
                    memory_file=mp,
                    state_file=sp,
                    refresh_state=False,
                    execute=True,
                    strategic_review=False,
                    chat_dir=chat_d,
                    chat_profiles={"mk_fact_farland": (p_e, m_e)},
                    chat_ai_settings={"mk_fact_farland": cfg.AISettings("codex", "m", "low")},
                    chat_recipients={"mk_fact_farland"},
                    court_sessions={},
                    court_locks={},
                )
            court_logs = [p for p in out_c["planning"] if p.get("role") == "court_reply"]
            self.assertEqual(len(court_logs), 1)
            self.assertEqual(court_logs[0]["recipient"], "mk_fact_farland")

    def test_stress_test_fixes_subculture_busy_json_and_council_resilience(self) -> None:
        # 1. Opposite subculture prefixes (_west_ vs _east_) excluded in build_options & besieged repair_options suppressed
        st = _sample_state()
        st["db_buildings"] = {
            "att_bld_roman_east_city_major_1": {"chain": "att_bch_roman_city_major", "level": 1, "create_cost": 1000, "create_time": 1, "upkeep_cost": 0},
            "att_bld_roman_east_civic_1": {"chain": "att_bch_roman_east_civic", "level": 1, "create_cost": 1200, "create_time": 1, "upkeep_cost": 0},
            "att_bld_roman_west_civic_garrison_1": {"chain": "att_bch_roman_west_garrison", "level": 1, "create_cost": 1500, "create_time": 2, "upkeep_cost": 0},
        }
        reg = next(r for r in st["regions"] if r.get("owner") == "mk_fact_scotland")
        for f in st["factions"]:
            if f.get("key") == "mk_fact_scotland":
                f["treasury"] = 5000
        reg["under_siege"] = True
        reg["slots"] = [
            {"type": "primary", "has_building": True, "building": {"key": "att_bld_roman_east_city_major_1", "chain": "att_bch_roman_city_major", "health_pct": 60}},
            {"type": "secondary", "has_building": False},
        ]
        b = br.build_briefing(st, "mk_fact_scotland")
        own_r = b["our_faction"]["regions"][0]
        bkeys = [o["building_key"] for o in own_r.get("build_options") or []]
        self.assertIn("att_bld_roman_east_civic_1", bkeys)
        self.assertNotIn("att_bld_roman_west_civic_garrison_1", bkeys)
        self.assertEqual(own_r.get("repair_options") or [], [])

        # 2. _collect_build_outcomes marks succeeded builds' slot and region:building_key busy
        succ, fail, locked, busy = rt._collect_build_outcomes(
            [{"status": "executed", "actions": [{"type": "construct_building", "ok": True, "after": {"slot": {"region_key": "r1", "slot_index": 2, "slot_name": "r1:2"}}}]}],
            [{"type": "construct_building", "region_key": "r1", "slot_index": 2, "slot_name": "r1:2", "building_key": "bld_a", "cost": 1000}],
            {},
        )
        self.assertEqual(len(succ), 1)
        self.assertEqual(fail, [])
        self.assertIn("r1:2", busy)
        self.assertIn("r1:bld_a", busy)

        # 3. _strip_json_fences tolerates concatenated JSON objects via raw_decode
        parsed = pl._strip_json_fences('{"thought_summary":"ok","orders":[]}\n{"extra":"note"}')
        self.assertEqual(parsed["thought_summary"], "ok")
        self.assertEqual(parsed["orders"], [])

        # 4. Council Emperor failure degrades gracefully to Governor plans & lifts misplaced memory_update orders
        from ai_agent.faction_ai import imperial as imp

        b_emp = br.build_briefing(_sample_state(), "mk_fact_scotland")
        gov_out = json.dumps({"theater_report": "Holding.", "orders": [{"type": "hold", "cqi": 38}]})
        with mock.patch.object(imp, "_invoke_agent_text", side_effect=[gov_out, "NOT VALID JSON {{{"]):
            with mock.patch.object(imp, "cluster_empire_theaters", return_value=[{
                "name": "west",
                "budget": 5000,
                "regions": b_emp["our_faction"]["regions"],
                "region_keys": {r["key"] for r in b_emp["our_faction"]["regions"]},
                "armies": b_emp["our_faction"]["armies"],
                "notable_factions": [],
            }]):
                comb, plan_log, _ = imp.run_council_step(
                    faction_key="mk_fact_scotland",
                    personality_prompt="Test.",
                    memory=mem.default_memory("mk_fact_scotland"),
                    briefing=b_emp,
                    gov_ai=cfg.AISettings("agy", "m", "low"),
                    emperor_ai=cfg.AISettings("codex", "m", "medium"),
                )
        self.assertEqual(len(comb["orders"]), 1)
        self.assertEqual(comb["orders"][0]["type"], "hold")
        self.assertTrue(any(p.get("role") == "emperor" and p.get("error") for p in plan_log))

        emp_with_mem_order = json.dumps({
            "thought_summary": "Steady.",
            "orders": [{"type": "memory_update", "current_goal": "Hold Italy"}],
        })
        with mock.patch.object(imp, "_invoke_agent_text", side_effect=[gov_out, emp_with_mem_order]):
            with mock.patch.object(imp, "cluster_empire_theaters", return_value=[{
                "name": "west",
                "budget": 5000,
                "regions": b_emp["our_faction"]["regions"],
                "region_keys": {r["key"] for r in b_emp["our_faction"]["regions"]},
                "armies": b_emp["our_faction"]["armies"],
                "notable_factions": [],
            }]):
                comb2, _, _ = imp.run_council_step(
                    faction_key="mk_fact_scotland",
                    personality_prompt="Test.",
                    memory=mem.default_memory("mk_fact_scotland"),
                    briefing=b_emp,
                    gov_ai=cfg.AISettings("agy", "m", "low"),
                    emperor_ai=cfg.AISettings("codex", "m", "medium"),
                )
        self.assertEqual([o["type"] for o in comb2["orders"]], ["hold"])
        self.assertEqual(comb2["memory_update"].get("current_goal"), "Hold Italy")

    def test_engine_listed_construction_rejection_is_limited_to_region_and_building(self) -> None:
        key = "att_bld_all_agriculture_generic_1"
        order = {"type": "construct_building", "region_key": "naples", "slot_index": 3, "building_key": key}
        slot = {"region_key": "naples", "slot_index": 3, "slot_name": "naples:3", "has_building": False}
        receipt = {
            "type": "construct_building", "ok": False,
            "message": f"engine rejected construction for {key}",
            "after": {"slot": slot},
        }
        _, failed, locked, busy = rt._collect_build_outcomes(
            [{"status": "error", "actions": [receipt]}],
            [order], {"naples": {"slots": [{"slot_index": 0, "building_key": "att_city_2"}]}},
            existing_busy_slots={f"rhegium:{key}"}, engine_buildables={"naples:3": [key]},
        )
        self.assertEqual(len(failed), 1)
        self.assertEqual(locked, {})
        self.assertEqual(busy, {f"naples:{key}"})

        receipt["before"] = {"faction": {"treasury": 4000}}
        order["cost"] = 1000
        _, _, _, busy = rt._collect_build_outcomes(
            [{"status": "error", "actions": [receipt]}], [order], {},
            existing_busy_slots={f"rhegium:{key}"}, engine_buildables={"naples:3": [key]},
        )
        self.assertEqual(busy, {f"naples:{key}"})
        self.assertNotIn(f"*:{key}", busy)
        _, _, _, repeated = rt._collect_build_outcomes(
            [{"status": "error", "actions": [receipt]}], [order], {},
            existing_busy_slots={f"rejected:rhegium:{key}", f"rhegium:{key}"}, engine_buildables={"naples:3": [key]},
        )
        self.assertEqual(repeated, {f"naples:{key}"})
        self.assertNotIn(f"*:{key}", repeated)

    def test_dynamic_prereq_suppression_and_region_culture_prefix_filter(self) -> None:
        # 1. Failed upgrade rejection blocks only that region:building_key (never faction-wide *:bkey)
        _, fail1, _, busy1 = rt._collect_build_outcomes(
            [{
                "status": "partial_error",
                "actions": [{
                    "type": "construct_building",
                    "ok": False,
                    "message": "engine rejected construction for mk_bld_itakingdoms_grain_3 (check treasury, prereqs)",
                    "after": {"slot": {"region_key": "r1", "slot_index": 2, "slot_name": "r1:2", "has_building": True}},
                }],
            }],
            [{"type": "construct_building", "region_key": "r1", "slot_index": 2, "slot_name": "r1:2", "building_key": "mk_bld_itakingdoms_grain_3", "cost": 2000}],
            {},
        )
        self.assertEqual(len(fail1), 1)
        self.assertIn("r1:mk_bld_itakingdoms_grain_3", busy1)
        self.assertNotIn("*:mk_bld_itakingdoms_grain_3", busy1)

        # 2. Empty-slot new_building rejection across 2 regions stays scoped per region (never promotes to *:bkey)
        _, _, _, busy_new_1 = rt._collect_build_outcomes(
            [{
                "status": "error",
                "actions": [{
                    "type": "construct_building",
                    "ok": False,
                    "message": "engine rejected construction for mk_bld_itakingdoms_armory_1 (check prereqs)",
                    "after": {"slot": {"region_key": "r1", "slot_index": 4, "slot_name": "r1:4", "has_building": False}},
                }],
            }],
            [{"type": "construct_building", "region_key": "r1", "slot_index": 4, "slot_name": "r1:4", "building_key": "mk_bld_itakingdoms_armory_1", "cost": 1500}],
            {},
        )
        self.assertEqual(busy_new_1, {"r1:mk_bld_itakingdoms_armory_1"})
        self.assertNotIn("*:mk_bld_itakingdoms_armory_1", busy_new_1)

        _, _, _, busy_new_2 = rt._collect_build_outcomes(
            [{
                "status": "error",
                "actions": [{
                    "type": "construct_building",
                    "ok": False,
                    "message": "engine rejected construction for mk_bld_itakingdoms_armory_1 (check prereqs)",
                    "after": {"slot": {"region_key": "r2", "slot_index": 3, "slot_name": "r2:3", "has_building": False}},
                }],
            }],
            [{"type": "construct_building", "region_key": "r2", "slot_index": 3, "slot_name": "r2:3", "building_key": "mk_bld_itakingdoms_armory_1", "cost": 1500}],
            {},
            existing_busy_slots=busy_new_1,
        )
        self.assertEqual(busy_new_2, {"r2:mk_bld_itakingdoms_armory_1"})
        self.assertNotIn("*:mk_bld_itakingdoms_armory_1", busy_new_2)

        # 3. memory.py keeps *:bkey suppressed for 18 turns and clears it on cleared_busy_slots
        m0 = mem.default_memory("mk_fact_scotland")
        m1 = mem.apply_memory_update(m0, None, turn=10, new_busy_slots={"*:mk_bld_itakingdoms_grain_3"})
        self.assertIn("*:mk_bld_itakingdoms_grain_3", mem.active_busy_slots(m1, 25))
        self.assertNotIn("*:mk_bld_itakingdoms_grain_3", mem.active_busy_slots(m1, 30))
        m2 = mem.apply_memory_update(m1, None, turn=12, cleared_busy_slots={"*:mk_bld_itakingdoms_grain_3"})
        self.assertNotIn("*:mk_bld_itakingdoms_grain_3", mem.active_busy_slots(m2, 12))

        # 4. briefing.py filters both *:bkey and foreign captured-region culture prefixes (ortkingdoms in itakingdoms city)
        st = _sample_state()
        st["db_buildings"] = {
            "mk_bld_itakingdoms_city_walled_2": {"chain": "mk_bch_itakingdoms_city", "level": 2, "create_cost": 3000, "create_time": 2, "upkeep_cost": 0},
            "mk_bld_itakingdoms_grain_2": {"chain": "mk_bch_itakingdoms_grain", "level": 2, "create_cost": 2000, "create_time": 2, "upkeep_cost": 0},
            "mk_bld_itakingdoms_grain_3": {"chain": "mk_bch_itakingdoms_grain", "level": 3, "create_cost": 4000, "create_time": 3, "upkeep_cost": 0},
            "mk_bld_itakingdoms_market_1": {"chain": "mk_bch_itakingdoms_market", "level": 1, "create_cost": 1500, "create_time": 1, "upkeep_cost": 0},
            "mk_bld_ortkingdoms_industry_1": {"chain": "mk_bch_ortkingdoms_industry", "level": 1, "create_cost": 1500, "create_time": 1, "upkeep_cost": 0},
        }
        reg = next(r for r in st["regions"] if r.get("owner") == "mk_fact_scotland")
        for f in st["factions"]:
            if f.get("key") == "mk_fact_scotland":
                f["treasury"] = 10000
        reg["slots"] = [
            {"type": "primary", "has_building": True, "building": {"key": "mk_bld_itakingdoms_city_walled_2", "chain": "mk_bch_itakingdoms_city"}},
            {"type": "secondary", "has_building": True, "building": {"key": "mk_bld_itakingdoms_grain_2", "chain": "mk_bch_itakingdoms_grain"}},
            {"type": "secondary", "has_building": False},
        ]
        b = br.build_briefing(st, "mk_fact_scotland", busy_slots={"*:mk_bld_itakingdoms_grain_3"})
        bkeys = [o["building_key"] for o in b["our_faction"]["regions"][0].get("build_options") or []]
        self.assertIn("mk_bld_itakingdoms_market_1", bkeys)
        self.assertNotIn("mk_bld_itakingdoms_grain_3", bkeys)
        self.assertNotIn("mk_bld_ortkingdoms_industry_1", bkeys)

    def test_deferred_muster_restoration_refreshes_preloaded_briefing(self) -> None:
        fresh = _sample_state()
        faction = "mk_fact_scotland"
        army = next(force for force in fresh["factions"][0]["forces"] if force.get("general_cqi") == 38)
        army["stance"] = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT"
        stale = copy.deepcopy(fresh)
        stale_army = next(force for force in stale["factions"][0]["forces"] if force.get("general_cqi") == 38)
        stale_army["stance"] = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_MUSTER"
        prepared = {
            "state_request_id": "before-settled",
            "restored_cai_muster": [{"cqi": 38, "after_stance": stale_army["stance"], "start_mp": 100, "mp_after": 100}],
        }
        with tempfile.TemporaryDirectory() as directory:
            state_file = Path(directory) / "state.json"
            state_file.write_text(json.dumps(stale), encoding="utf-8")
            with (
                mock.patch.object(rt, "refresh_live_state", side_effect=lambda: state_file.write_text(
                    json.dumps(fresh), encoding="utf-8"
                )) as refresh,
                mock.patch.object(rt, "load_or_probe_terrain_map", return_value=None),
                mock.patch.object(ex.sw_write, "write_command"),
                mock.patch.object(ex.sw_write, "wait_for_result", return_value={"status": "executed", "actions": []}),
            ):
                _, briefing, _ = rt._load_and_probe_briefing(
                    state_file, faction, player_faction_key="mk_fact_england",
                    incoming_offers=None, refresh_state=True,
                    prepared_briefing=prepared, preloaded_state=stale,
                )
            refresh.assert_called_once()
        restored = next(a for a in briefing["our_faction"]["armies"] if a["cqi"] == 38)
        self.assertEqual(restored["stance"], "DEFAULT")
        self.assertTrue(restored["can_move"])

    def test_open_assault_guidance_accounts_for_defending_reinforcements(self) -> None:
        prompt_root = Path(br.__file__).parent / "prompts"
        briefing = br.build_briefing(_sample_state(), "mk_fact_scotland", include_map=False)
        cue = (
            "At WINNABLE odds, stage support before a direct fight "
            "if the target lists defending armies or garrisons in reinf."
        )
        for archetype in ("trickster_schemer",):
            path = prompt_root / f"archetype_{archetype}.txt"
            if not path.is_file():
                continue
            with self.subTest(archetype=archetype):
                personality = path.read_text(encoding="utf-8")
                prompt = pl.build_turn_prompt(personality, mem.default_memory("mk_fact_scotland"), briefing)
                self.assertIn(cue, personality)
                self.assertIn(cue, prompt)
                self.assertIn("first stage supporting armies within ~5-6 tiles of the target", prompt)

    def test_siege_viable_rally_odds_and_peacetime_anti_hoarding_expansion_cues(self) -> None:
        # 1. Walled city with 2 own stacks within 35 tiles (>12 tiles apart) surfaces SIEGE_VIABLE + rally_ratio + rally_cqis
        st = json.loads(json.dumps(_sample_state()))
        units_10 = [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0} for _ in range(10)]
        st["factions"][0]["characters"] = [
            {"cqi": 11, "forename": "A", "surname": "", "x": 110, "y": 600, "region": "att_reg_eildon", "in_settlement": False, "movement_percent": 100, "force_cqi": 101},
            {"cqi": 12, "forename": "B", "surname": "", "x": 132, "y": 600, "region": "att_reg_eildon", "in_settlement": False, "movement_percent": 100, "force_cqi": 102},
        ]
        st["factions"][0]["forces"] = [
            {"force_cqi": 101, "general_cqi": 11, "is_army": True, "is_garrison": False, "is_navy": False, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": units_10},
            {"force_cqi": 102, "general_cqi": 12, "is_army": True, "is_garrison": False, "is_navy": False, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": units_10},
        ]
        # Give York walls + a 12-unit garrison so 1 solo 10-stack is ~0.7x (SIEGE_VIABLE) and 2 stacks rally to ~1.4x
        york_reg = next(r for r in st["regions"] if r.get("owner") == "mk_fact_england")
        york_reg["x"], york_reg["y"] = 120, 588
        york_reg["slots"] = [
            {"type": "primary", "has_building": True, "building": {"key": "mk_bld_weskingdoms_city_walled_2", "chain": "mk_bch_city_walled"}}
        ]
        st["factions"][1]["forces"] = [
            {"force_cqi": 201, "is_army": True, "is_garrison": True, "garrison_region": york_reg["key"], "units": [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0} for _ in range(12)]}
        ]
        st["factions"][1]["characters"] = []
        b_war = br.build_briefing(st, "mk_fact_scotland", include_map=False)
        eng_reg = next(f for f in b_war["notable_factions"] if f["key"] == "mk_fact_england")["nearby_regions"][0]
        ao = eng_reg["assault_odds"]
        self.assertEqual(ao["verdict"], "SIEGE_VIABLE")
        self.assertTrue(ao.get("can_besiege"))
        self.assertIn("rally_ratio", ao)
        self.assertEqual(set(ao.get("rally_cqis") or []), {11, 12})
        prompt_war = pl.build_turn_prompt("Expand.", mem.default_memory("mk_fact_scotland"), b_war)
        self.assertIn("/rally=", prompt_war)
        self.assertIn("(SIEGE_VIABLE)", prompt_war)

        # 2. Deleted rigid economy cues (war_chest_surplus, can_expand_forces, expansion_targets)
        #    are no longer emitted regardless of treasury or army size.
        st_peace = json.loads(json.dumps(st))
        st_peace["factions"][0]["at_war_with"] = []
        st_peace["factions"][1]["at_war_with"] = []
        st_peace["factions"][0]["treasury"] = 9500
        st_peace["factions"][0]["losing_money"] = False
        b_small = br.build_briefing(
            st_peace,
            "mk_fact_scotland",
            include_map=False,
            force_management={"army_count": 2, "army_cap": 4},
        )
        self.assertNotIn("war_chest_surplus", b_small["our_faction"])
        self.assertNotIn("can_expand_forces", b_small["our_faction"])
        self.assertNotIn("expansion_targets", b_small["our_faction"])

        units_15 = [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0} for _ in range(15)]
        st_peace["factions"][0]["forces"][0]["units"] = units_15
        st_peace["factions"][0]["forces"][1]["units"] = units_15
        b_peace = br.build_briefing(
            st_peace,
            "mk_fact_scotland",
            include_map=False,
            force_management={"army_count": 2, "army_cap": 4},
        )
        self.assertNotIn("war_chest_surplus", b_peace["our_faction"])
        self.assertNotIn("can_expand_forces", b_peace["our_faction"])
        self.assertNotIn("expansion_targets", b_peace["our_faction"])
        prompt_peace = pl.build_turn_prompt("Expand.", mem.default_memory("mk_fact_scotland"), b_peace)
        self.assertNotIn("DO NOT hoard idle gold above 8k", prompt_peace)
        self.assertIn("more cost-effective to recruit into existing armies", prompt_peace)

    def test_net_income_upkeep_pressure_and_optional_disband_army(self) -> None:
        # 1. Factual income/expenses/net_income are exposed without rigid upkeep_pressure/consolidate_hint flags.
        st = json.loads(json.dumps(_sample_state()))
        st["factions"][0]["treasury"] = 3087
        st["factions"][0]["losing_money"] = False
        st["factions"][0]["leader_cqi"] = 11
        st["factions"][0]["characters"] = [
            {"cqi": 11, "forename": "Andre", "surname": "", "x": 118, "y": 632, "region": "att_reg_eildon", "in_settlement": True, "movement_percent": 0, "force_cqi": 101},
            {"cqi": 12, "forename": "Bernard", "surname": "", "x": 120, "y": 632, "region": "att_reg_eildon", "in_settlement": False, "movement_percent": 0, "force_cqi": 102},
            {"cqi": 13, "forename": "Arnaud", "surname": "", "x": 116, "y": 632, "region": "att_reg_eildon", "in_settlement": False, "movement_percent": 0, "force_cqi": 103},
        ]
        st["factions"][0]["forces"] = [
            {"force_cqi": 101, "general_cqi": 11, "is_army": True, "is_garrison": False, "is_navy": False, "upkeep": 2074, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0}] * 11},
            {"force_cqi": 102, "general_cqi": 12, "is_army": True, "is_garrison": False, "is_navy": False, "upkeep": 438, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0}]},
            {"force_cqi": 103, "general_cqi": 13, "is_army": True, "is_garrison": False, "is_navy": False, "upkeep": 558, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0}] * 2},
        ]
        b_ok = br.build_briefing(
            st, "mk_fact_scotland", include_map=False,
            faction_finance={"income": 4000, "expenses": 3070, "net_income": 930},
        )
        self.assertEqual(b_ok["our_faction"].get("net_income"), 930)
        self.assertNotIn("upkeep_pressure", b_ok["our_faction"])
        arms = {a["cqi"]: a for a in b_ok["our_faction"]["armies"]}
        self.assertNotIn("consolidate_hint", arms[12])
        self.assertNotIn("consolidate_hint", arms[13])
        self.assertNotIn("consolidate_hint", arms[11])

        b_tight = br.build_briefing(
            st, "mk_fact_scotland", include_map=False,
            faction_finance={"income": 3200, "expenses": 3070, "net_income": 130},
        )
        self.assertEqual(b_tight["our_faction"].get("net_income"), 130)
        self.assertNotIn("upkeep_pressure", b_tight["our_faction"])

        # 2. Optional disband_army validation & batch translation
        valid, rejected = ex.validate_orders(
            [
                {"type": "disband_army", "cqi": 12},  # valid: 1-unit non-leader shell
                {"type": "disband_army", "cqi": 11},  # rejected: >2 units (and leader)
            ],
            b_ok,
        )
        self.assertEqual([v["cqi"] for v in valid], [12])
        self.assertEqual(len(rejected), 1)
        batches = ex.build_state_writer_batches(valid, "mk_fact_scotland", mid_turn=True)
        self.assertTrue(any(
            act.get("type") == "disband_army" and act.get("character_cqi") == 12
            for b in batches for act in b.get("actions", [])
        ))

        # Leader with 1 unit is still protected from disband_army
        st_leader = json.loads(json.dumps(st))
        st_leader["factions"][0]["forces"][0]["units"] = [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0}]
        b_leader = br.build_briefing(st_leader, "mk_fact_scotland", include_map=False)
        v_l, r_l = ex.validate_orders([{"type": "disband_army", "cqi": 11}], b_leader)
        self.assertEqual(v_l, [])
        self.assertIn("leader", r_l[0]["reason"])

    def test_disband_army_frees_army_cap_slot_same_turn(self) -> None:
        st = json.loads(json.dumps(_sample_state()))
        st["factions"][0]["treasury"] = 5000
        st["factions"][0]["leader_cqi"] = 11
        st["factions"][0]["characters"] = [
            {"cqi": 11, "forename": "Andre", "surname": "", "x": 118, "y": 632, "region": "att_reg_eildon", "in_settlement": True, "movement_percent": 0, "force_cqi": 101},
            {"cqi": 12, "forename": "Bernard", "surname": "", "x": 120, "y": 632, "region": "att_reg_eildon", "in_settlement": False, "movement_percent": 0, "force_cqi": 102},
            {"cqi": 13, "forename": "Arnaud", "surname": "", "x": 116, "y": 632, "region": "att_reg_eildon", "in_settlement": False, "movement_percent": 0, "force_cqi": 103},
        ]
        st["factions"][0]["forces"] = [
            {"force_cqi": 101, "general_cqi": 11, "is_army": True, "is_garrison": False, "is_navy": False, "upkeep": 2074, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0}] * 11},
            {"force_cqi": 102, "general_cqi": 12, "is_army": True, "is_garrison": False, "is_navy": False, "upkeep": 438, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0}]},
            {"force_cqi": 103, "general_cqi": 13, "is_army": True, "is_garrison": False, "is_navy": False, "upkeep": 558, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0}] * 11},
        ]
        fm = {"army_count": 3, "army_cap": 3, "can_raise_army": False, "treasury": 5000}
        b = br.build_briefing(st, "mk_fact_scotland", include_map=False, force_management=fm)

        # At the cap without a disband, raise_army is still refused.
        v0, r0 = ex.validate_orders([{"type": "raise_army", "region_key": "att_reg_eildon"}], b)
        self.assertEqual(v0, [])
        self.assertIn("army cap reached (3/3)", r0[0]["reason"])

        # The raise is listed first, but the disband is validated and dispatched first and frees the slot.
        valid, rejected = ex.validate_orders(
            [
                {"type": "raise_army", "region_key": "att_reg_eildon"},
                {"type": "disband_army", "cqi": 12},
            ],
            b,
        )
        self.assertEqual(rejected, [])
        self.assertEqual([v["type"] for v in valid], ["disband_army", "raise_army"])
        batches = ex.build_state_writer_batches(valid, "mk_fact_scotland", mid_turn=True)
        types = [act.get("type") for bt in batches for act in bt.get("actions", []) if act.get("type") in ("disband_army", "raise_army")]
        self.assertEqual(types, ["disband_army", "raise_army"])

        # One disband frees exactly one slot: 4 armies over a cap of 3 still leaves no room.
        b_over = br.build_briefing(
            st, "mk_fact_scotland", include_map=False,
            force_management={**fm, "army_count": 4},
        )
        v2, r2 = ex.validate_orders(
            [
                {"type": "disband_army", "cqi": 12},
                {"type": "raise_army", "region_key": "att_reg_eildon"},
            ],
            b_over,
        )
        self.assertEqual([v["type"] for v in v2], ["disband_army"])
        self.assertEqual(len(r2), 1)
        self.assertIn("army cap reached (3/3)", r2[0]["reason"])

    def test_interactive_popup_wait_autoclears_non_interactive_ai_siege_panel(self) -> None:
        stuck_snap = {
            "is_player_turn": False,
            "active_faction": "mk_fact_england",
            "pending_battle": {"is_active": True},
            "blocking_ui": [{
                "id": "popup_pre_battle",
                "visible": True,
                "interactive": True,
                "children": [
                    {"id": "mid", "visible": True, "interactive": True, "children": [
                        {"id": "battle_deployment", "visible": True, "interactive": True},
                    ]},
                    {"id": "allies_combatants_panel", "visible": True, "interactive": False, "children": [
                        {"id": "save_button_frame", "visible": True, "interactive": True},
                    ]},
                ],
            }],
        }
        human_battle_snap = {
            "is_player_turn": False,
            "active_faction": "mk_fact_england",
            "pending_battle": {"is_active": True},
            "blocking_ui": [{
                "id": "popup_pre_battle",
                "visible": True,
                "interactive": True,
                "children": [
                    {"id": "button_autoresolve", "visible": True, "interactive": True},
                ],
            }],
        }
        clear_snap = {"is_player_turn": False, "active_faction": "mk_fact_england", "pending_battle": {"is_active": False}, "blocking_ui": []}
        self.assertTrue(wt._is_non_interactive_ai_siege_popup(stuck_snap, "mk_fact_england"))
        self.assertFalse(wt._is_non_interactive_ai_siege_popup(human_battle_snap, "mk_fact_england"))

        probes = iter([(stuck_snap, {}), (clear_snap, {})])
        written: list[dict] = []
        with tempfile.TemporaryDirectory() as td:
            cmd_p = Path(td) / "command.json"
            res_p = Path(td) / "result.json"
            with (
                mock.patch.object(wt.sw_write, "write_command", side_effect=lambda c, _p: written.append(c)),
                mock.patch.object(wt.sw_write, "wait_for_result", return_value={"status": "executed", "actions": []}),
            ):
                cleared, final_snap, err = wt._wait_for_interactive_popup_clear(
                    stuck_snap,
                    faction_key="mk_fact_england",
                    probe_fn=lambda _t: next(probes),
                    command_path=cmd_p,
                    result_path=res_p,
                    poll_interval_s=0.1,
                    check_running=False,
                    is_running_fn=lambda: True,
                    sleep_fn=lambda _s: None,
                )
        self.assertTrue(cleared)
        self.assertIsNone(err)
        self.assertEqual(final_snap, clear_snap)
        self.assertEqual(len(written), 1)
        act_types = [a["type"] for a in written[0]["actions"]]
        self.assertEqual(act_types, ["build_siege_equipment", "maintain_siege"])
        self.assertTrue(all(a.get("faction_key") == "mk_fact_england" and a.get("only_if_besieging") for a in written[0]["actions"]))

    def test_cai_1turn_threat_map_relief_trap_and_army_danger_zone(self) -> None:
        st = json.loads(json.dumps(_sample_state()))
        # Scotland attacks England's York (145, 610) with an isolated 14-unit army at (140, 612).
        # York garrison alone is 6 units (FAVORABLE), BUT England has a 20-unit relief stack 18 tiles away at (163, 610).
        u14 = [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0}] * 14
        u20 = [{"key": "mk_eng_t1_knights", "strength_pct": 100.0}] * 20
        st.setdefault("db_units", {})["mk_eng_t1_knights"] = {"recruitment_cost": 600, "num_men": 80}
        st["factions"][0]["characters"] = [
            {"cqi": 38, "forename": "William", "surname": "", "x": 140, "y": 612, "region": "att_reg_eboracum", "in_settlement": False, "movement_percent": 0, "force_cqi": 10},
        ]
        st["factions"][0]["forces"] = [
            {"force_cqi": 10, "general_cqi": 38, "is_army": True, "is_garrison": False, "is_navy": False, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": u14},
        ]
        st["factions"][1]["characters"] = [
            {"cqi": 55, "forename": "Simon", "surname": "", "x": 163, "y": 610, "region": "att_reg_eboracum", "in_settlement": False, "movement_percent": 0, "force_cqi": 20},
        ]
        st["factions"][1]["forces"] = [
            {"force_cqi": 20, "general_cqi": 55, "is_army": True, "is_garrison": False, "is_navy": False, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": u20},
        ]
        york = next(r for r in st["regions"] if r["key"] == "att_reg_eboracum")
        york["x"], york["y"] = 145, 610
        york["garrison_unit_count"] = 6

        b = br.build_briefing(st, "mk_fact_scotland", include_map=False)
        eng_nf = next(f for f in b["notable_factions"] if f["key"] == "mk_fact_england")
        york_entry = eng_nf["nearby_regions"][0]
        ao = york_entry["assault_odds"]
        self.assertEqual(ao["verdict"], "FAVORABLE")
        self.assertEqual(ao["enemy_1turn_units"], 20)
        self.assertEqual(ao["enemy_1turn_stacks"], 1)
        self.assertLess(ao["threat_1turn_ratio"], 0.85)
        self.assertNotIn("relief_trap", ao)

        # William (14u) alone within one turn of Simon (20u > 14 * 1.25) gets enemy_1turn_threat
        w_arm = b["our_faction"]["armies"][0]
        self.assertEqual(w_arm["enemy_1turn_threat"]["units"], 20)
        prompt = pl.build_turn_prompt("Lead Scotland.", {}, b)
        self.assertIn("|1t_relief=20u@", prompt)
        self.assertIn("(hold=", prompt)
        self.assertNotIn("[TRAP]", prompt)
        self.assertIn('"threat_1t":"20u/1st@', prompt)

        peace = copy.deepcopy(st)
        own, england, other = peace["factions"]
        for faction in (own, england, other):
            faction["at_war_with"] = []
        own["trading_with"] = [england["key"]]
        other["characters"] = [
            {**england["characters"][0], "cqi": 56, "x": 162, "force_cqi": 21},
        ]
        other["forces"] = [
            {**england["forces"][0], "general_cqi": 56, "force_cqi": 21},
        ]

        def read_prewar():
            snapshot = br.build_briefing(peace, "mk_fact_scotland", include_map=False)
            england_row = next(f for f in snapshot["notable_factions"] if f["key"] == england["key"])
            return snapshot, england_row, england_row["nearby_regions"][0]

        prewar, faction, target = read_prewar()
        self.assertEqual(faction["relation"], "trading")
        self.assertEqual(prewar["our_faction"].get("at_war_with") or [], [])
        self.assertTrue(target["assault_odds"]["if_war_declared"])
        self.assertEqual(target["assault_odds"]["enemy_1turn_units"], 20)
        self.assertNotIn("enemy_1turn_threat", prewar["our_faction"]["armies"][0])
        self.assertIn("if_war_declared|", pl.build_turn_prompt("Lead Scotland.", {}, prewar))

        england["defensive_allies_with"] = [other["key"]]
        _, _, target = read_prewar()
        self.assertEqual(target["assault_odds"]["enemy_1turn_units"], 40)
        england.pop("defensive_allies_with")

        england["characters"][0]["x"] = 190
        prewar, _, target = read_prewar()
        self.assertNotIn("enemy_1turn_units", target["assault_odds"])
        self.assertNotIn("threat_1turn_ratio", target["assault_odds"])
        self.assertEqual(target["assault_odds"]["farther_relief_candidate"], {
            "cqi": 55, "name": "Simon", "unit_count": 20, "distance": 45.0,
        })
        prompt = pl.build_turn_prompt("Lead Scotland.", {}, prewar)
        self.assertIn("farther_relief=Simon:20u@45.0t(arrival_unknown)", prompt)
        strategic = pl.build_strategic_plan_prompt("Lead Scotland.", {}, prewar, state=peace)
        self.assertIn("odds_if_war:", strategic)
        self.assertIn("farther:20u@45.0t", strategic)

        revised = copy.deepcopy(prewar)
        revised_england = next(f for f in revised["notable_factions"] if f["key"] == england["key"])
        revised_england["nearby_regions"][0]["assault_odds"]["farther_relief_candidate"]["distance"] = 47.0
        speculative_war = {"orders": [{"type": "declare_war", "target_faction_key": england["key"]}]}
        self.assertNotEqual(rt.compute_turn_invalidation_fingerprint(prewar),
                            rt.compute_turn_invalidation_fingerprint(revised))
        self.assertEqual(rt.can_fast_validate_speculative_plan(prewar, revised, speculative_war),
                         (False, "enemy_state_changed"))

        england["characters"][0]["is_hidden"] = True
        _, _, target = read_prewar()
        self.assertNotIn("farther_relief_candidate", target["assault_odds"])
        own["defensive_allies_with"] = [england["key"]]
        _, _, target = read_prewar()
        self.assertNotIn("assault_odds", target)

        # Adding a second 14-unit Scottish stack adjacent (<= 6 tiles) clears William's outnumbered danger alert
        st["factions"][0]["characters"].append(
            {"cqi": 39, "forename": "Donald", "surname": "", "x": 141, "y": 612, "region": "att_reg_eboracum", "in_settlement": False, "movement_percent": 0, "force_cqi": 11},
        )
        st["factions"][0]["forces"].append(
            {"force_cqi": 11, "general_cqi": 39, "is_army": True, "is_garrison": False, "is_navy": False, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": u14},
        )
        b_convoy = br.build_briefing(st, "mk_fact_scotland", include_map=False)
        self.assertNotIn("enemy_1turn_threat", b_convoy["our_faction"]["armies"][0])

    def test_engine_verified_buildables_finance_and_only_if_besieging_followup(self) -> None:
        st = json.loads(json.dumps(_sample_state()))
        st["factions"][0]["treasury"] = 5000
        st["db_buildings"].update(
            {
                "mk_bld_west_city_2": {"chain": "mk_bch_city", "level": 2, "create_cost": 1800, "create_time": 2, "upkeep_cost": 0},
                "mk_bld_west_grain_3": {"chain": "mk_bch_grain", "level": 3, "create_cost": 2200, "create_time": 2, "upkeep_cost": 0},
                "mk_bld_west_civic_farm_generic_1": {"chain": "mk_bch_farm_gen", "level": 1, "create_cost": 900, "create_time": 1, "upkeep_cost": 0},
                "mk_bld_west_market_1": {"chain": "mk_bch_market", "level": 1, "create_cost": 1000, "create_time": 1, "upkeep_cost": 0},
            }
        )
        reg = next(r for r in st["regions"] if r.get("owner") == "mk_fact_scotland")
        rkey = reg["key"]
        reg["slots"] = [
            {"type": "primary", "has_building": True, "building": {"key": "mk_bld_west_city_1", "chain": "mk_bch_city"}},
            {"type": "secondary", "has_building": False},
        ]

        # 1. Probed buildable_by_slot is authoritative: excludes unprobed/tech-locked keys and exposes exact legal keys.
        b_probed = br.build_briefing(
            st,
            "mk_fact_scotland",
            buildable_by_slot={f"{rkey}:0": ["mk_bld_west_city_2"], f"{rkey}:1": ["mk_bld_west_market_1"]},
            faction_finance={"income": 4200, "expenses": 2900, "net_income": 1300},
            include_map=False,
        )
        opts = b_probed["our_faction"]["regions"][0]["build_options"]
        self.assertEqual([o["building_key"] for o in opts], ["mk_bld_west_city_2", "mk_bld_west_market_1"])
        self.assertEqual([o["kind"] for o in opts], ["upgrade", "new_building"])
        self.assertEqual(b_probed["our_faction"]["income"], 4200)
        self.assertEqual(b_probed["our_faction"]["expenses"], 2900)
        self.assertEqual(b_probed["our_faction"]["net_income"], 1300)

        # 2. Probed empty buildable_by_slot produces zero speculative build_options.
        b_empty = br.build_briefing(
            st,
            "mk_fact_scotland",
            buildable_by_slot={f"{rkey}:0": [], f"{rkey}:1": []},
            include_map=False,
        )
        self.assertEqual(b_empty["our_faction"]["regions"][0]["build_options"], [])

        # 3. Offline fallback (unprobed) still filters out *_generic / *_generic_1 template placeholders.
        b_offline = br.build_briefing(st, "mk_fact_scotland", include_map=False)
        off_keys = {o["building_key"] for o in b_offline["our_faction"]["regions"][0]["build_options"]}
        self.assertNotIn("mk_bld_west_civic_farm_generic_1", off_keys)

        # 4. Automatic siege follow-ups after attack_settlement carry only_if_besieging=True; explicit orders do not.
        st_wall = json.loads(json.dumps(_sample_state()))
        for r in st_wall["regions"]:
            if r["key"] == "att_reg_eboracum":
                r["x"], r["y"] = 144, 616
                r["slots"] = [{"type": "primary", "has_building": True, "building": {"key": "mk_bld_weskingdoms_castle_2"}}]
        b_wall = br.build_briefing(st_wall, "mk_fact_scotland", include_map=False)
        v_atk, rej_atk = ex.validate_orders(
            [{"type": "attack_settlement", "cqi": 38, "target_region_key": "att_reg_eboracum"}],
            b_wall,
        )
        self.assertEqual(rej_atk, [])
        batches_atk = ex.build_state_writer_batches(v_atk, "mk_fact_scotland", mid_turn=True)
        siege_acts = [a for b in batches_atk for a in b["actions"] if a["type"] in ("build_siege_equipment", "maintain_siege")]
        self.assertEqual([a["type"] for a in siege_acts], ["build_siege_equipment", "maintain_siege"])
        self.assertTrue(all(a.get("only_if_besieging") is True for a in siege_acts))

    def test_attitude_tiers_leader_profile_and_strict_diplomacy_calibration(self) -> None:
        st = json.loads(json.dumps(_sample_state()))
        scot = next(f for f in st["factions"] if f["key"] == "mk_fact_scotland")
        scot["culture"] = "mk_culture_western"
        scot["state_religion"] = "mk_rel_catholic"
        scot["attitudes"] = {"mk_fact_england": -80, "mk_fact_abbasids": 35}
        scot["characters"][0].update({
            "is_faction_leader": True,
            "age": 42,
            "rank": 6,
            "gravitas": 65,
            "loyalty": 8,
            "battles_fought": 5,
            "battles_won": 4,
            "offensive_battles_won": 3,
            "offensive_sieges_won": 2,
            "number_of_traits": 4,
        })
        b = br.build_briefing(st, "mk_fact_scotland", include_map=False)
        leader = b["our_faction"].get("leader")
        self.assertIsInstance(leader, dict)
        self.assertEqual(leader["age"], 42)
        self.assertEqual(leader["rank"], 6)
        self.assertEqual(leader["gravitas"], 65)
        self.assertIn("proven_conqueror", leader["profile_tags"])
        self.assertIn("siege_veteran", leader["profile_tags"])
        self.assertIn("commanding_authority", leader["profile_tags"])
        self.assertEqual(b["our_faction"]["culture"], "mk_culture_western")

        eng = next(f for f in b["notable_factions"] if f["key"] == "mk_fact_england")
        self.assertEqual(eng["attitude"], -80)
        self.assertEqual(eng["attitude_tier"], "bitter_enemy")
        comp = pl._compact_notable_factions_for_prompt(b["notable_factions"])
        eng_comp = next(f for f in comp["tactical"] if f["key"] == "mk_fact_england")
        self.assertEqual(eng_comp["att"], "-80(bitter_enemy)")

        standing = br.proposer_diplomatic_standing(st, "mk_fact_scotland", "mk_fact_england")
        self.assertEqual(standing["attitude"], -80)
        self.assertEqual(standing["attitude_tier"], "bitter_enemy")

        offer = {
            "request_id": "dip-att-1",
            "proposer": "mk_fact_england",
            "recipient": "mk_fact_scotland",
            "actions": "non_aggression_pact",
            "proposer_standing": standing,
        }
        dip_prompt = pl.build_diplomacy_response_prompt("You are Scotland.", {}, b, offer)
        self.assertIn("bitter_enemy", dip_prompt)
        self.assertIn("proposer_standing", dip_prompt)
        self.assertIn("default to REJECT", dip_prompt)

        # Hostile proposer (-80) bypasses routine diplomacy_policy auto_accept and asks LLM instead.
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            pf = tdp / "scot.txt"
            pf.write_text("You are Scotland.", encoding="utf-8")
            with mock.patch.object(pl, "_invoke_agent_text", return_value='{"accept":false,"reason":"Bitter enemy."}') as ask:
                res = wt.handle_pending_diplomacy_request(
                    agent="agy",
                    faction_key="mk_fact_scotland",
                    player_faction_key="mk_fact_france",
                    prompt_file=pf,
                    memory_file=tdp / "mem.json",
                    state_file=tdp / "state.json",
                    rpc_dir=tdp,
                    offer={"request_id": "dip-hostile-1", "proposer": "mk_fact_england", "recipient": "mk_fact_scotland", "actions": "trade_agreement"},
                    diplomacy_policy={"auto_accept": ["trade_agreement"]},
                    write_response_file=False,
                    cached_state=st,
                )
            ask.assert_called_once()
            self.assertFalse(res["accept"])
            self.assertIn("bitter_enemy", ask.call_args.kwargs["prompt"])

    def test_faction_lore_parser_and_include_toggle(self) -> None:
        import struct
        from ai_agent.faction_ai import faction_lore as fl

        # 1. Synthetic .loc binary parser
        def _pack_loc(entries: list[tuple[str, str]]) -> bytes:
            buf = bytearray(b"\xff\xfeLOC\x00\x01\x00\x00\x00" + struct.pack("<I", len(entries)))
            for k, v in entries:
                buf.extend(struct.pack("<H", len(k)) + k.encode("utf-16le"))
                buf.extend(struct.pack("<H", len(v)) + v.encode("utf-16le") + b"\x00")
            return bytes(buf)

        loc_parsed = fl.parse_loc_bytes(_pack_loc([
            ("start_pos_factions_description_12345", "Proud maritime republic of the Adriatic."),
        ]))
        self.assertEqual(loc_parsed["start_pos_factions_description_12345"], "Proud maritime republic of the Adriatic.")

        # 2. Synthetic CAAB startpos.esf mapping
        body = bytearray(b"\xca\xab\x00\x00" + b"\x00" * 12)
        body.extend(b"\x0f" + struct.pack("<I", 1) + b"\x13\x14\x15\x16")
        body.extend(b"\x0f" + struct.pack("<I", 2))
        node_off = len(body)
        struct.pack_into("<I", body, 12, node_off)
        body.extend(struct.pack("<H", 0))  # 0 node names
        body.extend(struct.pack("<I", 0))  # 0 utf16 strings
        asc_entries = [(1, "mk_fact_venice"), (2, "start_pos_factions_description_12345")]
        body.extend(struct.pack("<I", len(asc_entries)))
        for sid, s in asc_entries:
            body.extend(struct.pack("<H", len(s)) + s.encode("latin1") + struct.pack("<I", sid))
        esf_map = fl.extract_esf_faction_description_keys(bytes(body))
        self.assertEqual(esf_map, {"mk_fact_venice": ["start_pos_factions_description_12345"]})

        # 3. inject_faction_lore and include_faction_lore toggle
        with tempfile.TemporaryDirectory() as td:
            pf = Path(td) / "p.txt"
            pf.write_text("Base personality.", encoding="utf-8")
            with mock.patch.object(rt, "get_faction_description", return_value="Historic maritime republic."):
                with_lore = rt._load_personality_text(pf, "mk_fact_venice", include_faction_lore=True)
                without_lore = rt._load_personality_text(pf, "mk_fact_venice", include_faction_lore=False)
        self.assertIn("OFFICIAL IN-GAME FACTION BACKGROUND", with_lore)
        self.assertIn("Historic maritime republic.", with_lore)
        self.assertEqual(without_lore, "Base personality.")

    def test_homeless_crisis_siege_attrition_vassals_6tile_reinforce_and_no_human_leak(self) -> None:
        self.assertEqual(cfg.REINFORCEMENT_CANDIDATE_RADIUS, 6.0)
        st = json.loads(json.dumps(_sample_state()))
        # Mark Scotland besieged with a damaged garrison -> siege_attrition_risk + garrison_avg_strength_pct exposed
        eildon = next(r for r in st["regions"] if r["key"] == "att_reg_eildon")
        eildon["under_siege"] = True
        st["db_units"]["mk_sco_t1_pikemen"]["num_men"] = 120
        scot = next(f for f in st["factions"] if f["key"] == "mk_fact_scotland")
        scot["forces"].append({
            "force_cqi": 999,
            "is_garrison": True,
            "garrison_region": "att_reg_eildon",
            "units": [
                {"key": "mk_sco_t1_pikemen", "strength_pct": 55.0},
                {"key": "mk_sco_t1_pikemen", "strength_pct": 55.0},
            ],
        })
        # Give England a puppet state (vassal) so notable_factions surfaces vassals
        eng = next(f for f in st["factions"] if f["key"] == "mk_fact_england")
        eng["vassals"] = ["mk_fact_wales"]
        b = br.build_briefing(st, "mk_fact_scotland", player_faction_key="mk_fact_england", include_map=False)
        own_reg = b["our_faction"]["regions"][0]
        self.assertTrue(own_reg.get("siege_attrition_risk"))
        self.assertEqual(own_reg.get("garrison_avg_strength_pct"), 55)
        self.assertEqual(own_reg.get("garrison_men"), 132)
        eng_nf = next(f for f in b["notable_factions"] if f["key"] == "mk_fact_england")
        self.assertEqual(eng_nf.get("vassals"), ["mk_fact_wales"])

        # Zero human/AI leaks in turn prompt, diplomacy response prompt, and chat prompt
        turn_p = pl.build_turn_prompt("Lead Scotland.", {}, b)
        self.assertNotIn("player_faction_key", turn_p)
        self.assertNotIn("is_human_player", turn_p)
        self.assertNotIn('"human":true', turn_p)
        self.assertIn('|vassals=mk_fact_wales', turn_p)
        self.assertIn("within ~5-6 tiles of the target", turn_p)
        self.assertIn("`enter_settlement` only for a land army", turn_p)

        # Homeless non-horde faction gets homeless_survival_crisis=True in briefing, diplomacy, and chat
        st_homeless = json.loads(json.dumps(_sample_state()))
        scot_h = next(f for f in st_homeless["factions"] if f["key"] == "mk_fact_scotland")
        scot_h["regions"] = []
        scot_h["home_region"] = "att_reg_eildon"
        for r in st_homeless["regions"]:
            if r.get("owner") == "mk_fact_scotland":
                r["owner"] = "mk_fact_england"
        b_h = br.build_briefing(st_homeless, "mk_fact_scotland", player_faction_key="mk_fact_england", include_map=False)
        self.assertEqual(b_h["our_faction"]["region_count"], 0)
        self.assertTrue(b_h["our_faction"].get("homeless_survival_crisis"))
        self.assertEqual(b_h["our_faction"].get("home_region"), "att_reg_eildon")
        strat_h = pl.build_strategic_summary({}, b_h)
        self.assertEqual(strat_h["our_faction"].get("region_count"), 0)
        self.assertTrue(strat_h["our_faction"].get("homeless_survival_crisis"))
        self.assertEqual(strat_h["our_faction"].get("home_region"), "att_reg_eildon")

        dip_p = pl.build_diplomacy_response_prompt(
            "Lead Scotland.", {}, b_h, {"request_id": "d1", "proposer": "mk_fact_england", "actions": "peace", "offer_gold": 30000}
        )
        self.assertIn("homeless_survival_crisis", dip_p)
        self.assertIn("att_reg_eildon", dip_p)
        self.assertIn('"armies"', dip_p)
        self.assertNotIn("is_human_player", dip_p)

        chat_p = pl.build_player_chat_prompt(
            personality_prompt="Lead Scotland.",
            memory={},
            briefing=b_h,
            counterpart="mk_fact_england",
            conversation=[{"sender": "mk_fact_england", "text": "Take 30k gold for peace?"}],
            new_messages=[{"sender": "mk_fact_england", "text": "Take 30k gold for peace?"}],
        )
        self.assertIn("homeless_survival_crisis", chat_p)
        self.assertNotIn("HUMAN PLAYER", chat_p)
        self.assertNotIn("is_human_player", chat_p)

    def test_code_review_bugfix_regressions(self) -> None:
        from ai_agent.faction_ai import imperial as imp, terrain_map as tm

        # 1. Besieging army with can_move=False and can_assault=True (or artillery) can assault settlement.
        st = json.loads(json.dumps(_sample_state()))
        st["factions"][0]["characters"][0].update(
            movement_percent=100, is_besieging=True, region="att_reg_eboracum", x=145, y=610
        )
        st["regions"][1]["under_siege"] = True
        st["regions"][1]["can_assault"] = True
        b_siege = br.build_briefing(
            st, "mk_fact_scotland", include_map=False,
            siege_by_cqi={38: {"has_siege": True, "can_assault": True, "turns_besieged": 1}},
        )
        self.assertFalse(b_siege["our_faction"]["armies"][0]["can_move"])
        v_s, r_s = ex.validate_orders(
            [{"type": "attack_settlement", "cqi": 38, "target_region_key": "att_reg_eboracum"}], b_siege
        )
        self.assertEqual(r_s, [])
        self.assertEqual(v_s[0]["siege_action"], "assault")

        # 2. propose_deal rejects stripped invalid/duplicate treaty instead of sending a bare gold gift.
        st_dip = json.loads(json.dumps(_sample_state()))
        st_dip["factions"][0]["at_war_with"] = []
        st_dip["factions"][1]["at_war_with"] = []
        st_dip["factions"][0]["non_aggression_pacts_with"] = ["mk_fact_england"]
        b_dip = br.build_briefing(st_dip, "mk_fact_scotland", include_map=False)
        v_dup, r_dup = ex.validate_orders(
            [{"type": "propose_deal", "target_faction_key": "mk_fact_england", "actions": ["non_aggression_pact"], "offer_gold": 500}],
            b_dip,
        )
        self.assertEqual(v_dup, [])
        self.assertEqual(len(r_dup), 1)
        # Pure explicit gold gift still passes cleanly
        v_gift, r_gift = ex.validate_orders(
            [{"type": "propose_deal", "target_faction_key": "mk_fact_england", "actions": ["payments"], "offer_gold": 500}],
            b_dip,
        )
        self.assertEqual(r_gift, [])
        self.assertEqual(len(v_gift), 1)

        # 3. build_court_reply_prompt leaks zero human/player markers, and distant human faction is not forced into briefing.
        court_p = pl.build_court_reply_prompt(
            personality_prompt="Lead Scotland.",
            memory={},
            briefing=b_dip,
            counterpart="mk_fact_england",
            conversation=[{"sender": "mk_fact_england", "text": "Hail."}],
            uses_session=False,
        )
        self.assertNotIn("player_faction_key", court_p)
        self.assertNotIn("is_human_player", court_p)
        self.assertNotIn("diplomatic_player_chat", court_p)

        st_far = json.loads(json.dumps(_sample_state()))
        st_far["factions"][0]["at_war_with"] = []
        st_far["factions"][1]["at_war_with"] = []
        st_far["factions"][1]["characters"] = []
        st_far["factions"][1]["forces"] = []
        st_far["regions"][1]["x"] = 900
        st_far["regions"][1]["y"] = 100
        st_far["regions"][0]["adjacent"] = []
        st_far["regions"][1]["adjacent"] = []
        st_far["recent_events"] = [{"event": "FactionEvent", "faction": "mk_fact_england"}]
        b_far = br.build_briefing(st_far, "mk_fact_scotland", player_faction_key="mk_fact_england", include_map=False)
        self.assertEqual([f["key"] for f in b_far["notable_factions"]], [])
        self.assertEqual(b_far["recent_events"], [])

        # 4. Undefended enemy city within 16 tiles does NOT mark own city threatened=True.
        st_city = json.loads(json.dumps(_sample_state()))
        st_city["factions"][0]["characters"] = []
        st_city["factions"][0]["forces"] = []
        st_city["factions"][1]["characters"] = []
        st_city["factions"][1]["forces"] = []
        st_city["regions"][0]["x"], st_city["regions"][0]["y"] = 100, 100
        st_city["regions"][1]["x"], st_city["regions"][1]["y"] = 110, 100
        b_city = br.build_briefing(st_city, "mk_fact_scotland", include_map=False)
        self.assertFalse(b_city["our_faction"]["regions"][0].get("threatened"))

        # 5. TerrainMap: fordable river is_water=False (A* crosses it), army "name" shown, offshore navy excluded from land ZoC, Turn-0 water tile sets is_at_sea=True.
        w, h = 15, 10
        plains = tm.build_raw_tile(cgt=tm.CGT_PLAINS, land_passable=True)
        ford = tm.build_raw_tile(cgt=tm.CGT_RIVER, land_passable=True)
        river = tm.build_raw_tile(cgt=tm.CGT_RIVER, land_passable=False)
        sea = tm.build_raw_tile(cgt=tm.CGT_SEA_OCEAN, land_passable=False, is_sea=True)
        tiles = [plains] * (w * h)
        for y in range(h):
            tiles[y * w + 7] = river
        tiles[5 * w + 7] = ford
        tiles[5 * w + 13] = sea
        tmap = tm.TerrainMap(width=w, height=h, tiles=tiles)
        self.assertFalse(tmap.is_water(7, 5))
        self.assertTrue(tmap.is_water(7, 4))
        self.assertTrue(tmap.is_water(13, 5))
        path_direct = tm.find_land_path(tmap, (5, 5), (9, 5))
        self.assertEqual(path_direct, [(5, 5), (9, 5)])
        path_detour = tm.find_land_path(tmap, (5, 3), (9, 3))
        self.assertIsNotNone(path_detour)
        self.assertIn((7, 5), path_detour)

        st_sea = json.loads(json.dumps(_sample_state()))
        st_sea["factions"][0]["characters"][0].update(x=13, y=5, turns_at_sea=0, in_settlement=False, in_port=False, region="att_reg_eildon")
        b_sea = br.build_briefing(st_sea, "mk_fact_scotland", terrain_map=tmap, include_map=False)
        self.assertTrue(b_sea["our_faction"]["armies"][0].get("is_at_sea"))
        markers, _ = tm._entity_overlays(b_sea, "mk_fact_scotland")
        self.assertTrue(any("William" in lbl for _, _, lbl in markers.values()))

        b_navy_zoc = {
            "our_faction": {"key": "mk_fact_scotland", "at_war_with": ["mk_fact_england"], "regions": [], "armies": []},
            "notable_factions": [{
                "key": "mk_fact_england", "relation": "at_war", "nearby_regions": [],
                "nearby_armies": [{"cqi": 99, "name": "Fleet", "x": 13, "y": 5, "is_navy": True, "is_at_sea": True}],
            }],
        }
        blocked_n, zoc_n = tm.collect_astar_obstacles(b_navy_zoc, "mk_fact_scotland")
        self.assertEqual(blocked_n, set())
        self.assertEqual(zoc_n, set())

        # 6. Imperial Council: Governor receives allies/net_income/rally; Emperor gets 25% reserve + regions + chat; _merge_council_orders enforces treasury & transfer_units.
        b_imp = json.loads(json.dumps(b_dip))
        b_imp["our_faction"]["treasury"] = 10000
        b_imp["our_faction"]["allied_with"] = ["mk_fact_france"]
        b_imp["our_faction"]["net_income"] = 1200
        b_imp["our_faction"]["rally_opportunities"] = [{"cqi_a": 38, "cqi_b": 41, "dist": 10.0}]
        b_imp["diplomatic_inbox"] = [{"sender": "mk_fact_france", "text": "Join us."}]
        theaters = imp.cluster_empire_theaters(b_imp)
        gb = imp.build_governor_briefing(b_imp, theaters[0])
        self.assertEqual(gb["our_faction"].get("allied_with"), ["mk_fact_france"])
        self.assertEqual(gb["our_faction"].get("net_income"), 1200)
        self.assertEqual(gb["our_faction"].get("rally_opportunities"), [{"cqi_a": 38, "cqi_b": 41, "dist": 10.0}])
        emp_p = imp.build_emperor_prompt(
            "Rule.", {}, b_imp, [{"theater": theaters[0]["name"], "budget": theaters[0]["budget"], "regions": 1, "armies": 2, "report": "ok", "planned_orders": []}],
        )
        self.assertIn('"treasury":2500', emp_p)
        self.assertIn('"total_empire_treasury":10000', emp_p)
        self.assertIn('"diplomatic_inbox"', emp_p)
        self.assertIn('"att_reg_eildon"', emp_p)
        merged = imp._merge_council_orders(
            [{"region_keys": {"att_reg_eildon"}, "army_cqis": {38, 41}, "orders": [
                {"type": "move_army", "cqi": 41, "x": 120, "y": 630},
                {"type": "propose_deal", "target_faction_key": "mk_fact_wales", "actions": ["non_aggression_pact"]},
            ]}],
            {"orders": [
                {"type": "transfer_units", "cqi": 38, "target_cqi": 41, "unit_indices": [1]},
                {"type": "propose_deal", "target_faction_key": "mk_fact_england", "actions": ["non_aggression_pact"], "offer_gold": 900},
            ]},
            treasury=1000,
        )
        # Governor move on target_cqi=41 must be blocked by Emperor transfer_units
        self.assertFalse(any(o.get("type") == "move_army" and o.get("cqi") == 41 for o in merged))

    def test_phase3_rule_refinements_and_ruler_profile_gating(self) -> None:
        # 1. General spending instruction + large treasury warning only at >= 15,000 (not losing money).
        st = json.loads(json.dumps(_sample_state()))
        st["factions"][0]["treasury"] = 14999
        b_14k = br.build_briefing(st, "mk_fact_scotland", include_map=False)
        p_14k = pl.build_turn_prompt("Lead Scotland.", {}, b_14k)
        self.assertIn("Try to invest your available `treasury` purposefully each turn", p_14k)
        self.assertNotIn("Large treasury warning", p_14k)

        st["factions"][0]["treasury"] = 15000
        b_15k = br.build_briefing(st, "mk_fact_scotland", include_map=False)
        p_15k = pl.build_turn_prompt("Lead Scotland.", {}, b_15k)
        self.assertIn("Large treasury warning", p_15k)

        # 2. Peacetime-only upkeep_pressure: off during war, on at peace with tight net income.
        st_up = json.loads(json.dumps(_sample_state()))
        st_up["factions"][0]["treasury"] = 1200
        st_up["factions"][0]["at_war_with"] = ["mk_fact_england"]
        b_war_up = br.build_briefing(
            st_up, "mk_fact_scotland", include_map=False,
            faction_finance={"income": 1000, "expenses": 1150, "net_income": -150},
        )
        self.assertNotIn("upkeep_pressure", b_war_up["our_faction"])

        st_up["factions"][0]["at_war_with"] = []
        st_up["factions"][1]["at_war_with"] = []
        b_peace_up = br.build_briefing(
            st_up, "mk_fact_scotland", include_map=False,
            faction_finance={"income": 1000, "expenses": 1150, "net_income": -150},
        )
        self.assertTrue(b_peace_up["our_faction"].get("upkeep_pressure"))
        p_peace_up = pl.build_turn_prompt("Lead Scotland.", {}, b_peace_up)
        self.assertIn("Upkeep pressure", p_peace_up)
        # With 0 armies and 0 upkeep, upkeep_pressure must NOT fire
        st_no_arm = json.loads(json.dumps(st_up))
        st_no_arm["factions"][0]["characters"] = []
        st_no_arm["factions"][0]["forces"] = []
        b_no_arm = br.build_briefing(
            st_no_arm, "mk_fact_scotland", include_map=False,
            faction_finance={"income": 100, "expenses": 200, "net_income": -100},
        )
        self.assertNotIn("upkeep_pressure", b_no_arm["our_faction"])

        # 3. repair_options hides repairs more expensive than treasury.
        st_rep = json.loads(json.dumps(_sample_state()))
        st_rep["factions"][0]["treasury"] = 100
        reg_sc = next(r for r in st_rep["regions"] if r.get("owner") == "mk_fact_scotland")
        reg_sc["slots"] = [
            {"type": "primary", "has_building": True, "building": {"key": "mk_bld_west_city_1", "chain": "mk_bch_city", "health_pct": 50}},
        ]
        st_rep["db_buildings"]["mk_bld_west_city_1"] = {"chain": "mk_bch_city", "level": 1, "create_cost": 2000, "create_time": 2, "upkeep_cost": 0}
        b_rep_poor = br.build_briefing(st_rep, "mk_fact_scotland", include_map=False)
        self.assertFalse(b_rep_poor["our_faction"]["regions"][0].get("repair_options"))
        st_rep["factions"][0]["treasury"] = 1200
        b_rep_rich = br.build_briefing(st_rep, "mk_fact_scotland", include_map=False)
        self.assertTrue(b_rep_rich["our_faction"]["regions"][0].get("repair_options"))

        # 4. _estimate_combat_power handles 0.0% strength cleanly (not treated as 100%).
        self.assertEqual(br._estimate_combat_power({"unit_count": 1, "avg_strength_pct": 0.0}), 0.0)

        # 5. enemy_1turn_threat considers unit health/quality and own city garrison + walls.
        st_thr = json.loads(json.dumps(_sample_state()))
        u10_full = [{"key": "mk_sco_t1_pikemen", "strength_pct": 100.0} for _ in range(10)]
        u20_weak = [{"key": "mk_sco_t1_pikemen", "strength_pct": 15.0} for _ in range(20)]
        st_thr["factions"][0]["characters"] = [
            {"cqi": 38, "forename": "William", "surname": "", "x": 118, "y": 632, "region": "att_reg_eildon", "in_settlement": True, "movement_percent": 0, "force_cqi": 10},
        ]
        st_thr["factions"][0]["forces"] = [
            {"force_cqi": 10, "general_cqi": 38, "is_army": True, "is_garrison": False, "is_navy": False, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": u10_full},
        ]
        st_thr["factions"][1]["characters"] = [
            {"cqi": 55, "forename": "Simon", "surname": "", "x": 125, "y": 630, "region": "att_reg_eildon", "in_settlement": False, "movement_percent": 0, "force_cqi": 20},
        ]
        st_thr["factions"][1]["forces"] = [
            {"force_cqi": 20, "general_cqi": 55, "is_army": True, "is_garrison": False, "is_navy": False, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": u20_weak},
        ]
        b_thr = br.build_briefing(st_thr, "mk_fact_scotland", include_map=False)
        # 20 units at 15% HP (~3 full units power) must NOT trigger enemy_1turn_threat against 10 full units + city garrison
        self.assertNotIn("enemy_1turn_threat", b_thr["our_faction"]["armies"][0])

        # 6. disband_army is never offered in the prompt, even for a 1-unit non-leader army outside cities:
        #    a small army may be one the model is building up, so the prompt does not call it disposable.
        st_dis = json.loads(json.dumps(_sample_state()))
        st_dis["factions"][0]["leader_cqi"] = 38
        st_dis["factions"][0]["characters"] = [
            {"cqi": 38, "forename": "King", "surname": "William", "is_faction_leader": True, "age": 35, "rank": 4, "x": 118, "y": 632, "region": "att_reg_eildon", "in_settlement": False, "movement_percent": 0, "force_cqi": 10},
            {"cqi": 41, "forename": "Bruce", "surname": "", "x": 118, "y": 632, "region": "att_reg_eildon", "in_settlement": True, "movement_percent": 0, "force_cqi": 11},
        ]
        st_dis["factions"][0]["forces"] = [
            {"force_cqi": 10, "general_cqi": 38, "is_army": True, "is_garrison": False, "is_navy": False, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": u10_full},
            {"force_cqi": 11, "general_cqi": 41, "is_army": True, "is_garrison": False, "is_navy": False, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": u10_full[:1]},
        ]
        st_dis["factions"][0]["at_war_with"] = []
        st_dis["factions"][1]["at_war_with"] = []
        b_in_city = br.build_briefing(st_dis, "mk_fact_scotland", include_map=False)
        p_in_city = pl.build_turn_prompt("Lead.", {}, b_in_city)
        self.assertNotIn('"disband_army"', p_in_city)
        st_dis["factions"][0]["characters"][1]["in_settlement"] = False
        st_dis["factions"][0]["characters"][1]["x"] = 122
        b_outside = br.build_briefing(st_dis, "mk_fact_scotland", include_map=False)
        p_outside = pl.build_turn_prompt("Lead.", {}, b_outside)
        self.assertNotIn('"disband_army"', p_outside)
        self.assertNotIn("Idle shell army reminder", p_outside)

        # 7. winter_attrition_risk: NOT triggered by turns_in_enemy_regions in summer on plains; triggered on desert attrition tile.
        w, h = 20, 20
        plains = tm.build_raw_tile(cgt=tm.CGT_PLAINS, land_passable=True)
        desert = tm.build_raw_tile(cgt=tm.CGT_DESERT, land_passable=True)
        tiles = [plains] * (w * h)
        tiles[5 * w + 10] = desert
        tmap_attr = tm.TerrainMap(width=w, height=h, tiles=tiles)
        st_attr = json.loads(json.dumps(_sample_state()))
        st_attr["season"] = "summer"
        st_attr["factions"][0]["characters"][0].update(x=5, y=5, turns_in_enemy_regions=3, in_settlement=False, region="att_reg_eboracum")
        b_summer_plains = br.build_briefing(st_attr, "mk_fact_scotland", terrain_map=tmap_attr, include_map=False)
        self.assertNotIn("winter_attrition_risk", b_summer_plains["our_faction"]["armies"][0])
        st_attr["factions"][0]["characters"][0].update(x=10, y=5, turns_in_enemy_regions=0, in_settlement=False)
        b_summer_desert = br.build_briefing(st_attr, "mk_fact_scotland", terrain_map=tmap_attr, include_map=False)
        self.assertTrue(b_summer_desert["our_faction"]["armies"][0].get("winter_attrition_risk"))

        # 8. Top-of-prompt ruler profile controlled by include_leader_profile, while faction-leader disband protection stays intact when OFF.
        b_with_ruler = br.build_briefing(st_dis, "mk_fact_scotland", include_map=False, include_leader_profile=True)
        b_no_ruler = br.build_briefing(st_dis, "mk_fact_scotland", include_map=False, include_leader_profile=False)
        self.assertIn("leader", b_with_ruler["our_faction"])
        self.assertNotIn("leader", b_no_ruler["our_faction"])
        p_with_ruler = pl.build_turn_prompt("Be bold.", {}, b_with_ruler)
        p_no_ruler = pl.build_turn_prompt("Be bold.", {}, b_no_ruler)
        self.assertIn("=== CURRENT RULER PROFILE ===", p_with_ruler)
        self.assertLess(p_with_ruler.index("=== CURRENT RULER PROFILE ==="), p_with_ruler.index("=== OUTPUT FORMAT & ENGINE RULES ==="))
        self.assertNotIn("=== CURRENT RULER PROFILE ===", p_no_ruler)
        # Leader cqi 38 shrunk to 1 unit with include_leader_profile=False must STILL be protected from disband_army
        st_dis["factions"][0]["forces"][0]["units"] = u10_full[:1]
        st_dis["factions"][0]["forces"][1]["units"] = u10_full
        b_ldr_shell = br.build_briefing(st_dis, "mk_fact_scotland", include_map=False, include_leader_profile=False)
        v_dis, r_dis = ex.validate_orders([{"type": "disband_army", "cqi": 38}], b_ldr_shell)
        self.assertEqual(v_dis, [])
        self.assertEqual(len(r_dis), 1)
        self.assertIn("faction leader", r_dis[0]["reason"])

    def test_compact_notable_factions_and_strategic_summary_preserve_zero_and_fields(self) -> None:
        nfs = [
            {
                "key": "fac_distant",
                "relation": "neutral",
                "total_regions": 0,
                "distance": 0.0,
                "attitude": 0,
                "religion": "att_rel_pagan_germanic",
            },
            {
                "key": "fac_tactical",
                "relation": "at_war",
                "total_regions": 2,
                "religion": "att_rel_christ_orthodox",
                "nearby_armies": [
                    {
                        "cqi": 701,
                        "name": "Fleet",
                        "x": 10,
                        "y": 20,
                        "is_navy": True,
                        "is_at_sea": True,
                        "is_blockading": True,
                    }
                ],
            },
        ]
        comp = pl._compact_notable_factions_for_prompt(nfs)
        self.assertTrue(any("rel=att_rel_pagan_germanic" in row for row in comp["distant"]))
        tac = comp["tactical"][0]
        self.assertEqual(tac["religion"], "att_rel_christ_orthodox")
        arm = tac["armies"][0]
        self.assertTrue(arm.get("navy"))
        self.assertTrue(arm.get("at_sea"))
        self.assertTrue(arm.get("blockading"))

        briefing = {
            "turn": 5,
            "season": "summer",
            "our_faction": {
                "key": "fac_us",
                "name": "Us",
                "treasury": 0,
                "treasury_change_last_turn": 0,
                "income": 500,
                "expenses": 600,
                "net_income": -100,
                "has_food_shortage": True,
                "region_count": 0,
                "force_management": {"army_count": 1, "army_cap": 4},
                "regions": [{"key": "reg_a", "name": "Reg A", "has_port": True}],
                "armies": [{"cqi": 10, "name": "Fleet 1", "is_navy": True, "in_port": True, "is_blockading": False}],
            },
            "notable_factions": nfs,
        }
        summary = pl.build_strategic_summary({}, briefing)
        our_sum = summary["our_faction"]
        self.assertEqual(our_sum["treasury"], 0)
        self.assertEqual(our_sum["treasury_change_last_turn"], 0)
        self.assertEqual(our_sum["region_count"], 0)
        self.assertEqual(our_sum["income"], 500)
        self.assertEqual(our_sum["expenses"], 600)
        self.assertEqual(our_sum["net_income"], -100)
        self.assertTrue(our_sum["has_food_shortage"])
        self.assertEqual(our_sum["army_count"], 1)
        self.assertEqual(our_sum["army_cap"], 4)
        self.assertTrue(our_sum["regions"][0]["has_port"])
        self.assertTrue(our_sum["armies"][0]["is_navy"])
        self.assertTrue(our_sum["armies"][0]["in_port"])
        self.assertNotIn("is_blockading", our_sum["armies"][0])
        dist_sum = summary["notable_factions"][0]
        self.assertEqual(dist_sum["attitude"], 0)
        self.assertEqual(dist_sum["total_regions"], 0)
        self.assertEqual(dist_sum["distance"], 0.0)

    def test_move_army_then_muster_and_recruit_unit_same_turn(self) -> None:
        st = copy.deepcopy(_sample_state())
        # Put William (cqi 38) inside owned Edinburgh (att_reg_eildon) with recruit_options
        st["factions"][0]["treasury"] = 5000
        st["factions"][0]["characters"][0].update(
            region="att_reg_eildon", in_settlement=False, x=116, y=630, stance="MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT"
        )
        brief = br.build_briefing(
            st,
            "mk_fact_scotland",
            recruit_pools_by_cqi={
                38: [
                    {"key": "mk_sco_t1_pikemen", "cost": 400, "flags": 16384},
                    {"key": "mk_sco_t1_highlanders", "cost": 500, "flags": 16384},
                ]
            },
            include_map=False,
        )

        # 1. Valid: move_army followed by 2x recruit_unit on the same cqi (and reverse order too)
        orders = [
            {"type": "move_army", "cqi": 38, "x": 118, "y": 632},
            {"type": "recruit_unit", "cqi": 38, "unit_key": "mk_sco_t1_pikemen"},
            {"type": "recruit_unit", "cqi": 38, "unit_key": "mk_sco_t1_highlanders"},
        ]
        valid, rej = ex.validate_orders(orders, brief)
        self.assertEqual(rej, [])
        self.assertEqual([o["type"] for o in valid], ["move_army", "recruit_unit", "recruit_unit"])
        self.assertTrue(valid[1]["needs_muster"])
        self.assertTrue(valid[2]["needs_muster"])

        valid_rev, rej_rev = ex.validate_orders(list(reversed(orders)), brief)
        self.assertEqual(rej_rev, [])
        self.assertTrue(all(o["needs_muster"] for o in valid_rev if o["type"] == "recruit_unit"))

        # MARCH + recruit is incompatible. A hold is only used as a fallback.
        _, rej_march = ex.validate_orders(
            [
                {"type": "set_stance", "cqi": 38, "stance": "MARCH"},
                {"type": "move_army", "cqi": 38, "x": 118, "y": 632},
                {"type": "recruit_unit", "cqi": 38, "unit_key": "mk_sco_t1_pikemen"},
            ],
            brief,
        )
        self.assertEqual(len(rej_march), 1)
        hold = {"type": "hold", "cqi": 38}
        recruit = {"type": "recruit_unit", "cqi": 38, "unit_key": "mk_sco_t1_pikemen"}
        valid_hold, rej_hold = ex.validate_orders([hold, recruit, recruit], brief)
        self.assertEqual([order["type"] for order in valid_hold], ["recruit_unit", "recruit_unit"])
        self.assertEqual(rej_hold, [])

        fallback, rejected = ex.validate_orders([hold, {**recruit, "unit_key": "missing"}], brief)
        self.assertEqual([order["type"] for order in fallback], ["hold"])
        self.assertEqual(len(rejected), 1)

        # 2. Batch ordering (mid_turn=True): join_garrison -> post-move MUSTER -> recruit_unit + next-turn protection
        batches_mid = ex.build_state_writer_batches(valid, "mk_fact_scotland", mid_turn=True, protect_next_turn=5)
        self.assertEqual(
            [[a["type"] for a in b["actions"]] for b in batches_mid[:3]],
            [["join_garrison"], ["force_character_force_into_stance"], ["recruit_unit", "recruit_unit"]],
        )
        self.assertEqual(batches_mid[1]["actions"][0]["stance_key"], ex.STANCE_MAP["MUSTER"])
        self.assertEqual(batches_mid[3]["turn_phase"], "FactionBeginTurnPhaseNormal")
        self.assertEqual(batches_mid[3]["actions"][0]["character_cqi"], 38)

        # mid_turn=False: join_garrison at FactionTurnStart, MUSTER + recruit_unit at FactionBeginTurnPhaseNormal
        batches_pre = ex.build_state_writer_batches(valid, "mk_fact_scotland", mid_turn=False)
        by_phase = {b["turn_phase"]: [a["type"] for a in b["actions"]] for b in batches_pre}
        self.assertEqual(by_phase["FactionTurnStart"], ["join_garrison"])
        self.assertEqual(
            by_phase["FactionBeginTurnPhaseNormal"],
            ["disable_movement_for_character", "force_character_force_into_stance", "recruit_unit", "recruit_unit"],
        )

        # 3. submit_batches waits for join_garrison to settle before sending MUSTER, then waits for MUSTER before recruit_unit
        with tempfile.TemporaryDirectory() as td:
            cmd_p = Path(td) / "command.json"
            res_p = Path(td) / "result.json"
            written: list[list[str]] = []

            def fake_write(cmd, _path):
                written.append([a["type"] for a in cmd["actions"]])

            responses = [
                {"status": "executed", "actions": [{"type": "join_garrison", "ok": True}]},
                {"status": "executed", "actions": [{"type": "inspect", "ok": True, "after": {"character": {"cqi": 38, "x": 117, "y": 631, "movement_percent": 5}}}]},
                {"status": "executed", "actions": [{"type": "inspect", "ok": True, "after": {"character": {"cqi": 38, "x": 118, "y": 632, "movement_percent": 10}}}]},
                {"status": "executed", "actions": [{"type": "inspect", "ok": True, "after": {"character": {"cqi": 38, "x": 118, "y": 632, "movement_percent": 10}}}]},
                {"status": "executed", "actions": [{"type": "force_character_force_into_stance", "ok": True, "after": {"character": {"cqi": 38, "stance": ex.STANCE_MAP["MUSTER"]}}}]},
                {"status": "executed", "actions": [{"type": "recruit_unit", "ok": True}, {"type": "recruit_unit", "ok": True}]},
            ]
            with (
                mock.patch.object(ex.sw_write, "write_command", side_effect=fake_write),
                mock.patch.object(ex.sw_write, "wait_for_result", side_effect=responses),
            ):
                acks = ex.submit_batches(
                    batches_mid[:3],
                    command_path=cmd_p,
                    result_path=res_p,
                    sleep_fn=lambda _s: None,
                )
            self.assertEqual(len(acks), 3)
            self.assertEqual(
                written,
                [
                    ["join_garrison"],
                    ["inspect"],
                    ["inspect"],
                    ["inspect"],
                    ["force_character_force_into_stance"],
                    ["recruit_unit", "recruit_unit"],
                ],
            )

    def test_strategic_topology_graph_routes_army_spacing_and_fow_safety(self) -> None:
        import array
        from ai_agent.faction_ai import terrain_map as tm
        from ai_agent.faction_ai import topology as tp

        # Build a 140x60 synthetic terrain map:
        # - Mountain wall at x=25, y=8..35 forcing a northern detour between Cordoba(15,20) and Toledo(35,20)
        # - Sea channel at y=36..44 between Granada port(20,34) and Algiers port(20,48)
        w, h = 140, 60
        plain = tm.build_raw_tile(cgt=tm.CGT_PLAINS, land_passable=True)
        mountain = tm.build_raw_tile(cgt=tm.CGT_MOUNTAIN, land_passable=False)
        sea = tm.build_raw_tile(cgt=tm.CGT_SEA_OCEAN, land_passable=False, is_sea=True)
        tiles = array.array("H", [plain] * (w * h))
        for y in range(8, 36):
            tiles[y * w + 25] = mountain
        for y in range(36, 45):
            for x in range(w):
                tiles[y * w + x] = sea
        tmap = tm.TerrainMap(width=w, height=h, tiles=tiles)

        state = {
            "turn": 9,
            "season": 1,
            "player_faction": "mk_fact_castile",
            "factions": [
                {
                    "key": "mk_fact_almohads",
                    "name": "Almohads",
                    "treasury": 8500,
                    "at_war_with": ["mk_fact_castile"],
                    "regions": ["reg_cordoba", "reg_badajoz", "reg_granada"],
                    "attitudes": {"mk_fact_castile": -65, "mk_fact_aragon": -22},
                    "characters": [
                        {"cqi": 755, "forename": "Ilyas", "is_general": True, "force_cqi": 1, "x": 15, "y": 20, "region": "reg_cordoba", "in_settlement": True, "movement_percent": 0},
                        {"cqi": 644, "forename": "Fahd", "is_general": True, "force_cqi": 2, "x": 18, "y": 20, "region": "reg_cordoba", "in_settlement": False, "movement_percent": 0},
                        {"cqi": 645, "forename": "Khidr", "is_general": True, "force_cqi": 3, "x": 5, "y": 5, "region": "reg_badajoz", "in_settlement": True, "movement_percent": 0},
                    ],
                    "forces": [
                        {"force_cqi": 1, "general_cqi": 755, "is_army": True, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": [{"key": "u1", "strength_pct": 100}] * 10},
                        {"force_cqi": 2, "general_cqi": 644, "is_army": True, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_MUSTER", "units": [{"key": "u1", "strength_pct": 100}] * 7},
                        {"force_cqi": 3, "general_cqi": 645, "is_army": True, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": [{"key": "u1", "strength_pct": 100}] * 9},
                    ],
                },
                {
                    "key": "mk_fact_castile",
                    "name": "Castile",
                    "at_war_with": ["mk_fact_almohads"],
                    "regions": ["reg_toledo", "reg_burgos", "reg_algiers_enemy"],
                    "characters": [
                        # Spotted frontline army at Toledo:
                        {"cqi": 312, "forename": "Alfonso", "is_general": True, "force_cqi": 11, "x": 35, "y": 20, "region": "reg_toledo", "in_settlement": True, "movement_percent": 0},
                        # Deep Fog-of-War hidden reserve at Burgos (> 90 tiles & non-adjacent) — MUST NOT LEAK!
                        {"cqi": 999, "forename": "SecretReserve", "is_general": True, "force_cqi": 12, "x": 128, "y": 10, "region": "reg_burgos", "in_settlement": False, "movement_percent": 0},
                    ],
                    "forces": [
                        {"force_cqi": 11, "general_cqi": 312, "is_army": True, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": [{"key": "u1", "strength_pct": 100}] * 14},
                        {"force_cqi": 12, "general_cqi": 999, "is_army": True, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": [{"key": "u1", "strength_pct": 100}] * 19},
                    ],
                },
                {
                    "key": "mk_fact_aragon",
                    "name": "Aragon",
                    "allied_with": ["mk_fact_france"],
                    "regions": ["reg_valencia"],
                    "characters": [],
                    "forces": [],
                },
            ],
            "regions": [
                {
                    "key": "reg_cordoba",
                    "name": "Cordoba",
                    "owner": "mk_fact_almohads",
                    "x": 15,
                    "y": 20,
                    "public_order": 4,
                    "garrison_unit_count": 9,
                    "adjacent": ["reg_badajoz", "reg_granada", "reg_toledo"],
                    "slots": [{"type": "primary", "has_building": True, "building": {"key": "mk_bld_city_walled_2", "chain": "city_major"}}],
                },
                {
                    "key": "reg_badajoz",
                    "name": "Badajoz",
                    "owner": "mk_fact_almohads",
                    "x": 5,
                    "y": 5,
                    "public_order": -62,
                    "garrison_unit_count": 6,
                    "adjacent": ["reg_cordoba"],
                    "slots": [{"type": "primary", "has_building": True, "building": {"key": "mk_bld_city_minor_1", "chain": "city_minor"}}],
                },
                {
                    "key": "reg_granada",
                    "name": "Granada",
                    "owner": "mk_fact_almohads",
                    "x": 20,
                    "y": 34,
                    "public_order": 18,
                    "garrison_unit_count": 7,
                    "adjacent": ["reg_cordoba", "reg_valencia"],
                    "slots": [
                        {"type": "primary", "has_building": True, "building": {"key": "mk_bld_city_minor_1", "chain": "city_minor"}},
                        {"type": "port", "has_building": True, "building": {"key": "mk_bld_port_1", "chain": "port"}},
                    ],
                },
                {
                    "key": "reg_toledo",
                    "name": "Toledo",
                    "owner": "mk_fact_castile",
                    "x": 35,
                    "y": 20,
                    "garrison_unit_count": 8,
                    "adjacent": ["reg_cordoba", "reg_burgos"],
                    "slots": [{"type": "primary", "has_building": True, "building": {"key": "mk_bld_city_walled_2", "chain": "city_major"}}],
                },
                {
                    "key": "reg_burgos",
                    "name": "Burgos",
                    "owner": "mk_fact_castile",
                    "x": 128,
                    "y": 10,
                    "garrison_unit_count": 11,
                    "adjacent": ["reg_toledo"],
                    "slots": [{"type": "primary", "has_building": True, "building": {"key": "mk_bld_city_walled_2", "chain": "city_major"}}],
                },
                {
                    "key": "reg_algiers_enemy",
                    "name": "Algiers",
                    "owner": "mk_fact_castile",
                    "x": 20,
                    "y": 48,
                    "garrison_unit_count": 5,
                    "adjacent": [],
                    "slots": [
                        {"type": "primary", "has_building": True, "building": {"key": "mk_bld_city_minor_1", "chain": "city_minor"}},
                        {"type": "port", "has_building": True, "building": {"key": "mk_bld_port_1", "chain": "port"}},
                    ],
                },
                {
                    "key": "reg_valencia",
                    "name": "Valencia",
                    "owner": "mk_fact_aragon",
                    "x": 32,
                    "y": 32,
                    "garrison_unit_count": 6,
                    "adjacent": ["reg_granada"],
                    "slots": [{"type": "primary", "has_building": True, "building": {"key": "mk_bld_city_walled_2", "chain": "city_major"}}],
                },
            ],
            "db_units": {"u1": {"recruitment_cost": 400, "num_men": 120}},
            "db_buildings": {},
        }

        brief = br.build_briefing(state, "mk_fact_almohads", terrain_map=tmap)
        topo = tp.build_campaign_topology(brief, state=state, terrain_map=tmap)

        # 1. Tree-branch connections, mountain detour detection, and sea-crossing port link
        self.assertIn("[FRONTIER:WAR] Cordoba", topo)
        self.assertIn("detour)──> Toledo (reg_toledo) [WAR:mk_fact_castile | walled | gar:8u", topo)
        self.assertIn("Alfonso(cqi:312, 14u", topo)
        self.assertIn("sea 14 tiles", topo)
        self.assertIn("Algiers (reg_algiers_enemy) [WAR:mk_fact_castile | unwalled | port", topo)
        self.assertIn("NEUTRAL:mk_fact_aragon att=-22(unfriendly) coalition:1", topo)

        # 2. Army grouping vs isolation
        self.assertIn("[GROUPED <=6 tiles (cqi:644+755): 17u combined]", topo)
        self.assertIn("Khidr(cqi:645", topo)
        self.assertIn("[1-turn support:", topo)

        # 3. Deeper enemy theater geography shown WITHOUT leaking unspotted FoW army or unspotted garrison count
        self.assertIn("deeper:Burgos", topo)
        self.assertIn("Burgos (reg_burgos) [WAR:mk_fact_castile | walled]", topo)
        self.assertNotIn("SecretReserve", topo)
        self.assertNotIn("cqi:999", topo)
        self.assertNotIn("gar:11u", topo)
        self.assertNotIn("is_human_player", topo)

        # 4. Wired into build_strategic_plan_prompt WITHOUT duplicating our_faction.regions / armies in JSON
        strat_prompt = pl.build_strategic_plan_prompt(
            "You rule the Almohads.",
            mem.default_memory("mk_fact_almohads"),
            brief,
            state=state,
            terrain_map=tmap,
        )
        self.assertIn("=== CAMPAIGN TOPOLOGY (FRONTS, ROUTES & ARMY SPACING) ===", strat_prompt)
        self.assertIn("Toledo (reg_toledo)", strat_prompt)
        self.assertIn("Own links: Granada (reg_granada", strat_prompt)
        self.assertNotIn("SecretReserve", strat_prompt)
        overview_slice = strat_prompt.split("=== STRATEGIC CAMPAIGN OVERVIEW ===", 1)[1].split(
            "=== CAMPAIGN TOPOLOGY", 1
        )[0]
        self.assertNotIn('"regions":[', overview_slice)
        self.assertNotIn('"armies":[', overview_slice)
        self.assertIn("mk_fact_aragon(Aragon)|neutral|1r", overview_slice)

    def test_peacetime_vulnerability_and_concrete_strategic_directives_end_to_end(self) -> None:
        from ai_agent.faction_ai import imperial as imp
        from ai_agent.faction_ai import topology as tp

        # Peacetime state: Almohads at peace with 3 neighbors:
        # 1) Portugal: hostile (-38), NO allies, distracted in war with León, unwalled Lisbon with 0 border stacks -> VULNERABLE OPENING
        # 2) Aragon: NAP treaty-bound -> TREATY-BOUND
        # 3) Navarre: vassal of France -> COALITION RISK
        peace_state = {
            "turn": 6,
            "season": 0,
            "factions": [
                {
                    "key": "mk_fact_almohads",
                    "name": "Almohads",
                    "treasury": 7000,
                    "at_war_with": [],
                    "non_aggression_pacts_with": ["mk_fact_aragon"],
                    "regions": ["reg_cordoba", "reg_badajoz"],
                    "attitudes": {"mk_fact_portugal": -38, "mk_fact_aragon": 10, "mk_fact_navarre": -15},
                    "characters": [
                        {"cqi": 755, "forename": "Ilyas", "is_general": True, "force_cqi": 1, "x": 15, "y": 20, "region": "reg_cordoba", "in_settlement": True, "movement_percent": 0},
                        {"cqi": 645, "forename": "Khidr", "is_general": True, "force_cqi": 2, "x": 10, "y": 18, "region": "reg_badajoz", "in_settlement": True, "movement_percent": 0},
                    ],
                    "forces": [
                        {"force_cqi": 1, "general_cqi": 755, "is_army": True, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": [{"key": "u1", "strength_pct": 100}] * 14},
                        {"force_cqi": 2, "general_cqi": 645, "is_army": True, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": [{"key": "u1", "strength_pct": 100}] * 12},
                    ],
                },
                {
                    "key": "mk_fact_portugal",
                    "name": "Portugal",
                    "at_war_with": ["mk_fact_leon"],
                    "regions": ["reg_lisbon", "reg_porto"],
                    "characters": [
                        # Unspotted northern army fighting León far away — must NOT leak!
                        {"cqi": 888, "forename": "AfonsoNorth", "is_general": True, "force_cqi": 21, "x": 120, "y": 120, "region": "reg_porto", "in_settlement": False, "movement_percent": 0},
                    ],
                    "forces": [
                        {"force_cqi": 21, "general_cqi": 888, "is_army": True, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": [{"key": "u1", "strength_pct": 100}] * 16},
                    ],
                },
                {
                    "key": "mk_fact_aragon",
                    "name": "Aragon",
                    "non_aggression_pacts_with": ["mk_fact_almohads"],
                    "regions": ["reg_valencia"],
                    "characters": [],
                    "forces": [],
                },
                {
                    "key": "mk_fact_navarre",
                    "name": "Navarre",
                    "vassal_of": ["mk_fact_france"],
                    "regions": ["reg_pamplona"],
                    "characters": [],
                    "forces": [],
                },
            ],
            "regions": [
                {"key": "reg_cordoba", "name": "Cordoba", "owner": "mk_fact_almohads", "x": 15, "y": 20, "public_order": 12, "garrison_unit_count": 8, "adjacent": ["reg_badajoz", "reg_valencia", "reg_pamplona"], "slots": []},
                {"key": "reg_badajoz", "name": "Badajoz", "owner": "mk_fact_almohads", "x": 10, "y": 18, "public_order": -35, "garrison_unit_count": 7, "adjacent": ["reg_cordoba", "reg_lisbon"], "slots": []},
                {"key": "reg_lisbon", "name": "Lisbon", "owner": "mk_fact_portugal", "x": 6, "y": 18, "garrison_unit_count": 5, "adjacent": ["reg_badajoz", "reg_porto"], "slots": [{"type": "primary", "has_building": True, "building": {"key": "mk_bld_city_minor_1", "chain": "city_minor"}}]},
                {"key": "reg_porto", "name": "Porto", "owner": "mk_fact_portugal", "x": 120, "y": 120, "garrison_unit_count": 7, "adjacent": ["reg_lisbon"], "slots": []},
                {"key": "reg_valencia", "name": "Valencia", "owner": "mk_fact_aragon", "x": 24, "y": 20, "garrison_unit_count": 8, "adjacent": ["reg_cordoba"], "slots": []},
                {"key": "reg_pamplona", "name": "Pamplona", "owner": "mk_fact_navarre", "x": 20, "y": 28, "garrison_unit_count": 8, "adjacent": ["reg_cordoba"], "slots": []},
            ],
            "db_units": {"u1": {"recruitment_cost": 400, "num_men": 120}},
            "db_buildings": {},
        }

        brief = br.build_briefing(peace_state, "mk_fact_almohads")
        topo = tp.build_campaign_topology(brief, state=peace_state)
        self.assertIn("EXPANSION & NEIGHBOR VULNERABILITY (Fog-of-War respected):", topo)
        self.assertIn("[VULNERABLE OPENING] Portugal (mk_fact_portugal | NEUTRAL | att=-38(hostile) | 2 regions", topo)
        self.assertIn("NO ALLIES/OVERLORD | distracted in 1 war(s):mk_fact_leon", topo)
        lisbon = next(line for line in topo.splitlines() if "Border/coastal targets: Lisbon" in line)
        self.assertIn("Lisbon (reg_lisbon) [unwalled | gar:5u | odds_if_war:3.2x", lisbon)
        self.assertIn("-> deeper:Porto | Spotted border armies: NONE spotted on border", lisbon)
        self.assertIn("[COALITION RISK] Navarre", topo)
        self.assertIn("vassal_of:mk_fact_france", topo)
        self.assertIn("[TREATY-BOUND (break_treaty needed first)] Aragon", topo)
        self.assertNotIn("AfonsoNorth", topo)
        # Vulnerable opening appears before coalition-risk and treaty-bound entries
        self.assertLess(topo.index("[VULNERABLE OPENING] Portugal"), topo.index("[COALITION RISK] Navarre"))
        self.assertLess(topo.index("[COALITION RISK] Navarre"), topo.index("[TREATY-BOUND (break_treaty needed first)] Aragon"))

        # Concrete operational schema extraction, storage, stale-CQI pruning, and Governor theater scoping
        raw_plan = json.dumps({
            "focus": "Stage both armies at Badajoz to strike distracted Portugal while stabilizing Badajoz PO.",
            "army_directives": [
                {"cqi": "755", "role": "rally", "target_region_key": "reg_badajoz", "link_with_cqis": [645, 755], "plan": "March W to link with cqi:645 at Badajoz"},
                {"cqi": 645, "role": "attack", "target_region_key": "reg_lisbon", "link_with_cqis": ["755"], "plan": "Cross into Lisbon once cqi:755 arrives <=6 tiles"},
                {"cqi": 9999, "role": "defend", "target_region_key": "reg_cordoba", "plan": "Stale merged army that died next turn"},
            ],
            "diplomacy_moves": [
                {"target_faction_key": "mk_fact_portugal", "intent": "prepare_war", "plan": "Wait 1t until cqi:755+645 group on border, then declare_war"},
                {"target_faction_key": "mk_fact_aragon", "intent": "trade", "plan": "Keep eastern border quiet with trade"},
            ],
            "region_focus": [
                {"region_key": "reg_badajoz", "priority": "public_order", "plan": "Construct PO building to fix -35 PO"},
                {"region_key": "reg_cordoba", "priority": "economy", "plan": "Upgrade market"},
            ],
            "economy_focus": "Build both stacks to 16+ units before raising a 3rd force.",
            "avoid": "Attacking Navarre (French overlord) or declaring war on Portugal before cqi:755 links up.",
            "lessons": ["Stage stacks on border before declaring war"],
        })
        parsed_plan = pl.extract_strategic_plan(raw_plan)
        self.assertEqual(parsed_plan["army_directives"][0]["cqi"], 755)
        self.assertEqual(parsed_plan["army_directives"][0]["link_with_cqis"], [645])
        self.assertEqual(parsed_plan["diplomacy_moves"][0]["intent"], "prepare_war")
        self.assertEqual(parsed_plan["region_focus"][0]["region_key"], "reg_badajoz")

        memory = mem.default_memory("mk_fact_almohads")
        mem.record_strategic_plan(memory, parsed_plan, turn=6, trigger_reason="periodic")
        self.assertNotIn("priorities", memory["strategic_plan"])
        self.assertEqual(len(memory["strategic_plan"]["army_directives"]), 3)

        # Turn prompt prunes dead cqi:9999 while keeping live 755 & 645 intact on disk memory
        tact_prompt = pl.build_turn_prompt("You rule the Almohads.", memory, brief)
        self.assertIn('"target_region_key":"reg_lisbon"', tact_prompt)
        self.assertIn('"intent":"prepare_war"', tact_prompt)
        self.assertNotIn('"cqi":9999', tact_prompt)
        self.assertIn("Armies that no longer exist: 9999.", tact_prompt)
        self.assertEqual(len(memory["strategic_plan"]["army_directives"]), 3)

        # Governor prompt scopes directives strictly to local theater CQIs & regions and strips diplomacy_moves
        gov_brief = {
            "turn": 7,
            "our_faction": {
                "key": "mk_fact_almohads",
                "theater": "Theater_Cordoba",
                "treasury": 2500,
                "regions": [next(r for r in brief["our_faction"]["regions"] if r["key"] == "reg_cordoba")],
                "armies": [next(a for a in brief["our_faction"]["armies"] if a["cqi"] == 755)],
            },
            "notable_factions": [],
        }
        gov_prompt = imp.build_governor_prompt("You rule the Almohads.", memory, gov_brief)
        self.assertIn('"cqi":755', gov_prompt)
        self.assertNotIn('"cqi":645', gov_prompt)
        self.assertIn('"region_key":"reg_cordoba"', gov_prompt)
        self.assertNotIn('"region_key":"reg_badajoz"', gov_prompt)
        self.assertNotIn('"diplomacy_moves"', gov_prompt)

    def test_cold_diplomacy_and_chat_prompts_compact_enriched_and_attitude_aligned(self) -> None:
        st = json.loads(json.dumps(_sample_state()))
        scot = next(f for f in st["factions"] if f["key"] == "mk_fact_scotland")
        eng = next(f for f in st["factions"] if f["key"] == "mk_fact_england")
        scot["attitudes"] = {"mk_fact_england": -75, "mk_fact_france": 30}
        eng["allied_with"] = ["mk_fact_wales"]
        eng["at_war_with"] = ["mk_fact_scotland", "mk_fact_ireland"]
        st["factions"].append({
            "key": "mk_fact_france",
            "name": "France",
            "regions": ["reg_paris"],
            "characters": [{"cqi": 501, "forename": "Philip", "is_general": True, "force_cqi": 51, "x": 150, "y": 595, "region": "reg_paris", "in_settlement": True, "movement_percent": 0}],
            "forces": [{"force_cqi": 51, "general_cqi": 501, "is_army": True, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": [{"key": "mk_sco_t1_pikemen", "strength_pct": 100}] * 10}],
        })
        st["regions"].append({
            "key": "reg_paris",
            "name": "Paris",
            "owner": "mk_fact_france",
            "x": 150,
            "y": 595,
            "garrison_unit_count": 9,
            "adjacent": [],
            "slots": [],
        })

        b = br.build_briefing(st, "mk_fact_scotland", include_map=False)
        mem_noisy = mem.default_memory("mk_fact_scotland")
        mem_noisy["locked_slots"] = {"att_reg_eildon:2": "mk_bld_bad"}
        mem_noisy["last_order_results"] = [{"order_counts": {"construct_building": 1}, "succeeded": ["constructed"]}]

        # 1. Incoming diplomacy offer: compact JSON, strips locked_slots/order-ack noise, omits homeless block when settled,
        #    and enriches proposer_standing even when pre-supplied from proposer_diplomatic_standing.
        pre_standing = br.proposer_diplomatic_standing(st, "mk_fact_scotland", "mk_fact_england")
        self.assertEqual(pre_standing.get("allied_with"), ["mk_fact_wales"])
        offer = {
            "request_id": "r1",
            "proposer": "mk_fact_england",
            "actions": ["peace"],
            "offer_gold": 1200,
            "proposer_standing": pre_standing,
        }
        dip_p = pl.build_diplomacy_response_prompt("You are Scotland.", mem_noisy, b, offer)
        self.assertNotIn("HOMELESS SURVIVAL", dip_p)
        self.assertIn("CANNOT transfer or gift settlements", dip_p)
        self.assertNotIn("locked_slots", dip_p)
        self.assertNotIn("last_order_results", dip_p)
        self.assertIn('"power_rank":', dip_p)
        self.assertIn('"allied_with":["mk_fact_wales"]', dip_p)
        self.assertIn('"border_regions":', dip_p)

        # 2. Cold player chat: scopes detailed nearby_armies to counterpart + mentioned factions, compacts unmentioned third parties
        chat_unmentioned = pl.build_player_chat_prompt(
            personality_prompt="You are Scotland.",
            memory=mem_noisy,
            briefing=b,
            counterpart="mk_fact_england",
            conversation=[{"sender": "mk_fact_england", "text": "Give us peace."}],
            new_messages=[{"sender": "mk_fact_england", "text": "Give us peace."}],
            uses_session=False,
        )
        self.assertNotIn("HOMELESS SURVIVAL", chat_unmentioned)
        self.assertNotIn("locked_slots", chat_unmentioned)
        self.assertNotIn("Philip", chat_unmentioned)  # unmentioned France's army not expanded
        self.assertIn("mk_fact_france(France)|", chat_unmentioned)  # France still visible in 1-line other_factions

        chat_mentioned = pl.build_player_chat_prompt(
            personality_prompt="You are Scotland.",
            memory=mem_noisy,
            briefing=b,
            counterpart="mk_fact_england",
            conversation=[{"sender": "mk_fact_england", "text": "Join us against France!"}],
            new_messages=[{"sender": "mk_fact_england", "text": "Join us against France!"}],
            uses_session=False,
        )
        self.assertIn("Philip", chat_mentioned)  # mentioned France gets full military detail!

        # 3. Cold & warm AI-to-AI court reply prompt now carries strict attitude calibration
        court_cold = pl.build_court_reply_prompt(
            personality_prompt="You are Scotland.",
            memory=mem_noisy,
            briefing=b,
            counterpart="mk_fact_england",
            conversation=[{"sender": "mk_fact_england", "text": "Parley?"}],
            uses_session=False,
        )
        self.assertIn("bitter_enemy", court_cold)
        self.assertIn("Match your tone and willingness to deal strictly to your diplomatic `attitude`", court_cold)

        court_warm = pl.build_court_reply_prompt(
            personality_prompt="You are Scotland.",
            memory=mem_noisy,
            briefing=b,
            counterpart="mk_fact_england",
            conversation=[{"sender": "mk_fact_england", "text": "Parley?"}],
            uses_session=True,
        )
        self.assertIn('"counterpart_standing":', court_warm)
        self.assertIn("bitter_enemy", court_warm)

    def test_conditional_homeless_muster_territory_and_debiased_attitude_rules(self) -> None:
        from ai_agent.faction_ai import imperial as imp

        st = json.loads(json.dumps(_sample_state()))
        b_settled = br.build_briefing(st, "mk_fact_scotland", include_map=False)
        mem_s = mem.default_memory("mk_fact_scotland")

        # 1. Settled faction omits homeless_survival_crisis text, uses accurate owned/allied MUSTER wording,
        #    and uses balanced realpolitik attitude guidance.
        p_settled = pl.build_turn_prompt("You are Scotland.", mem_s, b_settled)
        self.assertNotIn("homeless_survival_crisis", p_settled)
        self.assertIn("`MUSTER` works in owned/allied territory", p_settled)
        self.assertNotIn("`MUSTER` works anywhere", p_settled)
        self.assertIn("Weigh `att` alongside strategic opportunity", p_settled)
        self.assertNotIn("Let `att` drive your diplomacy", p_settled)
        self.assertNotIn("Home-territory intruders", p_settled)

        # Governor & Emperor prompts also omit homeless & home_raid noise when calm
        gov_p = imp.build_governor_prompt("You are Scotland.", mem_s, {**b_settled, "our_faction": {**b_settled["our_faction"], "theater": "North"}})
        self.assertNotIn("homeless_survival_crisis", gov_p)
        self.assertNotIn("home_raid", gov_p)
        emp_p = imp.build_emperor_prompt("You are Scotland.", mem_s, b_settled, [])
        self.assertNotIn("homeless_survival_crisis", emp_p)
        self.assertNotIn("home_raid", emp_p)

        # 2. Homeless non-horde faction gets the homeless_survival_crisis rule; horde faction does NOT.
        b_homeless = json.loads(json.dumps(b_settled))
        b_homeless["our_faction"]["regions"] = []
        b_homeless["our_faction"]["region_count"] = 0
        b_homeless["our_faction"]["homeless_survival_crisis"] = True
        p_homeless = pl.build_turn_prompt("You are Scotland.", mem_s, b_homeless)
        self.assertIn("If `homeless_survival_crisis: true`", p_homeless)

        b_horde = json.loads(json.dumps(b_homeless))
        b_horde["our_faction"].pop("homeless_survival_crisis", None)
        b_horde["our_faction"]["is_horde"] = True
        p_horde = pl.build_turn_prompt("You are Huns.", mem_s, b_horde)
        self.assertNotIn("homeless_survival_crisis", p_horde)

        # 3. Executor rejects set_stance MUSTER in enemy/neutral territory (suggesting SET_CAMP),
        #    while allowing MUSTER in owned or allied territory.
        b_muster = json.loads(json.dumps(b_settled))
        b_muster["our_faction"]["armies"][0]["region_key"] = "att_reg_eboracum"  # owned by enemy England
        b_muster["our_faction"]["armies"][0]["in_settlement"] = False
        valid_e, rej_e = ex.validate_orders([{"type": "set_stance", "cqi": 38, "stance": "MUSTER"}], b_muster)
        self.assertEqual(valid_e, [])
        self.assertEqual(len(rej_e), 1)
        self.assertIn("cannot enter MUSTER", rej_e[0]["reason"])
        self.assertIn("SET_CAMP", rej_e[0]["reason"])

        b_muster["our_faction"]["allied_with"] = ["mk_fact_england"]
        valid_ally, rej_ally = ex.validate_orders([{"type": "set_stance", "cqi": 38, "stance": "MUSTER"}], b_muster)
        self.assertEqual(len(valid_ally), 1)
        self.assertEqual(rej_ally, [])

    def test_universal_build_options_need_ranking_and_chain_diversity(self) -> None:
        from ai_agent.faction_ai import imperial as imp

        # 1. Crisis city (Palma-style: PO -82, sanitation 5 < squalor 8) with 4 civic_major branches + 5 branching upgrades:
        #    - Sanitation ('water_major_1') and PO/religion ('prison_1' / 'religion_sunni_1') are surfaced first instead of
        #      being pushed off by alphabetical 'bedouin_camp_1' + 4 'civic_major_*' branches or 6 branching upgrades!
        dbb = {
            "mk_bld_mookingdoms_city_walled_2": {"chain": "mk_bch_mookingdoms_castle", "level": 2, "create_cost": 5500},
            "mk_bld_mookingdoms_bedouin_camp_1": {"chain": "mk_bch_mookingdoms_bedouin_camp", "level": 1, "create_cost": 1500},
            "mk_bld_mookingdoms_civic_major_bazaar_1": {"chain": "mk_bch_mookingdoms_civic_major", "level": 1, "create_cost": 2000},
            "mk_bld_mookingdoms_civic_major_estate_1": {"chain": "mk_bch_mookingdoms_civic_major", "level": 1, "create_cost": 2000},
            "mk_bld_mookingdoms_civic_major_madrasa_1": {"chain": "mk_bch_mookingdoms_civic_major", "level": 1, "create_cost": 2200},
            "mk_bld_mookingdoms_civic_major_prison_1": {"chain": "mk_bch_mookingdoms_civic_major", "level": 1, "create_cost": 2400},
            "mk_bld_mookingdoms_industry_major_1": {"chain": "mk_bch_mookingdoms_industry_major", "level": 1, "create_cost": 2000},
            "mk_bld_mookingdoms_religion_sunni_1": {"chain": "mk_bch_mookingdoms_religion", "level": 1, "create_cost": 3000},
            "mk_bld_mookingdoms_water_major_1": {"chain": "mk_bch_mookingdoms_water_major", "level": 1, "create_cost": 2250},
            # Occupied slot branching upgrades
            "mk_bld_mookingdoms_agriculture_sheep_2": {"chain": "mk_bch_mookingdoms_agriculture", "level": 2, "create_cost": 2800},
            "mk_bld_mookingdoms_agriculture_grain_2": {"chain": "mk_bch_mookingdoms_agriculture", "level": 2, "create_cost": 2800},
            "mk_bld_mookingdoms_agriculture_goats_2": {"chain": "mk_bch_mookingdoms_agriculture", "level": 2, "create_cost": 2800},
            "mk_bld_mookingdoms_military_barracks_2": {"chain": "mk_bch_mookingdoms_military_barracks", "level": 2, "create_cost": 3200},
            "mk_bld_mookingdoms_military_siege_2": {"chain": "mk_bch_mookingdoms_military_barracks", "level": 2, "create_cost": 3500},
        }
        reg_palma = {
            "key": "reg_palma",
            "public_order": -82,
            "sanitation": 5,
            "squalor": 8,
            "slots": [
                {"type": "primary", "has_building": True, "building": {"key": "mk_bld_mookingdoms_city_walled_1", "chain": "mk_bch_mookingdoms_castle"}},
                {"type": "secondary", "has_building": True, "building": {"key": "mk_bld_mookingdoms_agriculture_1", "chain": "mk_bch_mookingdoms_agriculture"}},
                {"type": "secondary", "has_building": True, "building": {"key": "mk_bld_mookingdoms_military_barracks_1", "chain": "mk_bch_mookingdoms_military_barracks"}},
                {"type": "secondary", "has_building": False},
            ],
        }
        probed = {
            "reg_palma:0": ["mk_bld_mookingdoms_city_walled_2"],
            "reg_palma:1": ["mk_bld_mookingdoms_agriculture_sheep_2", "mk_bld_mookingdoms_agriculture_grain_2", "mk_bld_mookingdoms_agriculture_goats_2"],
            "reg_palma:2": ["mk_bld_mookingdoms_military_barracks_2", "mk_bld_mookingdoms_military_siege_2"],
            "reg_palma:3": [
                "mk_bld_mookingdoms_bedouin_camp_1",
                "mk_bld_mookingdoms_civic_major_bazaar_1",
                "mk_bld_mookingdoms_civic_major_estate_1",
                "mk_bld_mookingdoms_civic_major_madrasa_1",
                "mk_bld_mookingdoms_civic_major_prison_1",
                "mk_bld_mookingdoms_industry_major_1",
                "mk_bld_mookingdoms_religion_sunni_1",
                "mk_bld_mookingdoms_water_major_1",
            ],
        }
        _, opts_crisis = br._build_region_slots_and_options(
            reg_palma,
            treasury=12000,
            db_buildings=dbb,
            by_chain={},
            faction_secondary_chains=[],
            non_secondary_chains=set(),
            buildable_by_slot=probed,
            max_options=6,
        )
        keys_crisis = [o["building_key"] for o in opts_crisis]
        self.assertEqual(len(keys_crisis), 6)
        # Sanitation #1 and PO/religion #2 in crisis, NOT buried alphabetically!
        self.assertEqual(keys_crisis[0], "mk_bld_mookingdoms_water_major_1")
        self.assertIn(keys_crisis[1], ("mk_bld_mookingdoms_religion_sunni_1", "mk_bld_mookingdoms_civic_major_prison_1"))
        # Pure wealth civic branches ('bazaar_1', 'estate_1') did not crowd out sanitation/PO/upgrades
        self.assertNotIn("mk_bld_mookingdoms_civic_major_bazaar_1", keys_crisis)
        self.assertNotIn("mk_bld_mookingdoms_civic_major_estate_1", keys_crisis)

        # 2. Unknown/custom mod chains (alien names with zero English keywords) still diversify 1-per-chain via round-robin!
        alien_dbb = {
            "mod_zeta_alpha_1": {"chain": "mod_chain_alpha", "level": 1, "create_cost": 1800},
            "mod_zeta_alpha_2": {"chain": "mod_chain_alpha", "level": 1, "create_cost": 1700},
            "mod_zeta_alpha_3": {"chain": "mod_chain_alpha", "level": 1, "create_cost": 1600},
            "mod_zeta_omega_1": {"chain": "mod_chain_omega", "level": 1, "create_cost": 2200},
            "mod_zeta_sigma_1": {"chain": "mod_chain_sigma", "level": 1, "create_cost": 2000},
        }
        reg_alien = {
            "key": "reg_alien",
            "public_order": 20,
            "sanitation": 6,
            "squalor": 2,
            "slots": [
                {"type": "primary", "has_building": True, "building": {"key": "mod_city_1", "chain": "mod_chain_city"}},
                {"type": "secondary", "has_building": False},
            ],
        }
        _, opts_alien = br._build_region_slots_and_options(
            reg_alien,
            treasury=10000,
            db_buildings=alien_dbb,
            by_chain={},
            faction_secondary_chains=[],
            non_secondary_chains=set(),
            buildable_by_slot={"reg_alien:0": [], "reg_alien:1": list(alien_dbb.keys())},
            max_options=3,
        )
        alien_chains = {alien_dbb[o["building_key"]]["chain"] for o in opts_alien}
        self.assertEqual(alien_chains, {"mod_chain_alpha", "mod_chain_omega", "mod_chain_sigma"})

        # 3. Imperial _prioritize_build_options on a calm rich city surfaces primary/port/gold upgrades over cheap filler!
        reg_calm = {"key": "reg_calm", "public_order": 25, "sanitation": 8, "squalor": 4, "slots": [{"slot_index": 0, "type": "primary"}, {"slot_index": 1, "type": "port"}]}
        calm_pool = [
            {"kind": "new_building", "slot_index": 3, "building_key": "mk_bld_cheap_camp_1", "cost": 1200},
            {"kind": "upgrade", "slot_index": 2, "building_key": "mk_bld_military_barracks_2", "cost": 1500},
            {"kind": "upgrade", "slot_index": 1, "building_key": "att_bld_all_resources_port_trade_2", "cost": 4200},
            {"kind": "upgrade", "slot_index": 0, "building_key": "mk_bld_city_walled_3", "cost": 6500},
        ]
        top2_calm = imp._prioritize_build_options(reg_calm, calm_pool, limit=2)
        self.assertEqual([o["building_key"] for o in top2_calm], ["mk_bld_city_walled_3", "att_bld_all_resources_port_trade_2"])

        # 4. recent_events drops PositiveDiplomaticEvent & distant char_cqi noise, enriches nearby char_cqi -> faction,
        #    strips blank str/char_type, and deduplicates twin CharacterCompletedBattle records.
        st_ev = json.loads(json.dumps(_sample_state()))
        st_ev["factions"].append({
            "key": "mk_fact_persia",
            "name": "Persia",
            "regions": ["reg_isfahan"],
            "characters": [{"cqi": 777, "forename": "Shah", "is_general": True, "x": 950, "y": 120}],
            "forces": [],
        })
        st_ev["regions"].append({"key": "reg_isfahan", "name": "Isfahan", "owner": "mk_fact_persia", "x": 950, "y": 120, "adjacent": [], "slots": []})
        eng_cqi = st_ev["factions"][1]["characters"][0]["cqi"]  # England general (relevant neighbor)
        st_ev["recent_events"] = [
            {"event": "PositiveDiplomaticEvent", "char_cqi": eng_cqi, "char_type": "general", "str": "", "turn": 4},
            {"event": "NegativeDiplomaticEvent", "char_cqi": 777, "char_type": "general", "str": "", "turn": 4},
            {"event": "FactionLeaderDeclaresWar", "char_cqi": 777, "char_type": "general", "str": "", "turn": 4},  # distant Persia -> dropped
            {"event": "FactionLeaderDeclaresWar", "char_cqi": 99999, "char_type": "general", "str": "", "turn": 4},  # unknown char_cqi -> dropped
            {"event": "FactionLeaderDeclaresWar", "char_cqi": eng_cqi, "char_type": "general", "str": "", "turn": 4},  # neighbor England -> kept & enriched!
            {"event": "CharacterCompletedBattle", "char_cqi": eng_cqi, "char_type": "general", "str": "", "turn": 4, "battle": {"contested_region": "att_reg_eboracum"}},
            {"event": "CharacterCompletedBattle", "char_cqi": 38, "char_type": "general", "str": "", "turn": 4, "battle": {"contested_region": "att_reg_eboracum"}},
            {"event": "GlobalClimateEvent", "turn": 4},
        ]
        b_ev = br.build_briefing(st_ev, "mk_fact_scotland", include_map=False)
        ev_list = b_ev["recent_events"]
        ev_names = [e["event"] for e in ev_list]
        self.assertEqual(ev_names, ["FactionLeaderDeclaresWar", "CharacterCompletedBattle", "GlobalClimateEvent"])
        war_ev = ev_list[0]
        self.assertEqual(war_ev.get("faction"), "mk_fact_england")
        self.assertNotIn("str", war_ev)
        self.assertNotIn("char_type", war_ev)
        self.assertEqual(ev_list[1].get("region"), "att_reg_eboracum")

    def test_impassable_inland_terrain_is_not_an_embark_route(self) -> None:
        width = 18
        land = tm.build_raw_tile(cgt=tm.CGT_PLAINS, land_passable=True)
        forest = tm.build_raw_tile(cgt=tm.CGT_LIGHT_FOREST, land_passable=False, pf_class=6)
        tiles = array.array("H", [land] * (width * width))
        for y in range(width):
            tiles[y * width + 6] = forest
        terrain = tm.TerrainMap(width=width, height=width, tiles=tiles)
        self.assertTrue(terrain.is_water(6, 10))
        self.assertFalse(terrain.is_open_sea(6, 10))
        self.assertIsNone(tm.find_land_path(terrain, (4, 10), (12, 10)))
        self.assertEqual(tm.check_cross_sea_embark(terrain, (4, 10), (12, 10)), (False, None))

    def test_cross_sea_attack_guard_embark_hint_and_queued_stalled_memory(self) -> None:
        import array
        from ai_agent.faction_ai.terrain_map import CGT_SEA_OCEAN as CGT_OCEAN, CGT_PLAINS, TerrainMap, build_raw_tile

        # Build a 40x30 Aegean-style map: island Rhodes around (30, 8), sea band y=11..17, mainland Smyrna around (20, 22)
        w, h = 40, 30
        sea_tile = build_raw_tile(cgt=CGT_OCEAN, land_passable=False, is_sea=True, pf_class=6)
        land_tile = build_raw_tile(cgt=CGT_PLAINS, land_passable=True, is_sea=False, pf_class=0)
        tiles = array.array("H", [sea_tile] * (w * h))
        for y in range(5, 11):
            for x in range(27, 34):
                tiles[y * w + x] = land_tile
        for y in range(18, 27):
            for x in range(14, 28):
                tiles[y * w + x] = land_tile
        tmap = TerrainMap(width=w, height=h, tiles=tiles)

        st = {
            "turn": 45,
            "season": 0,
            "factions": [
                {
                    "key": "mk_fact_venice",
                    "name": "Venice",
                    "treasury": 5000,
                    "at_war_with": ["mk_fact_nicaea"],
                    "regions": ["reg_rhodes"],
                    "characters": [
                        {"cqi": 118, "forename": "Jacopo", "is_general": True, "force_cqi": 1, "x": 30, "y": 8, "region": "reg_rhodes", "in_settlement": True, "movement_percent": 0},
                    ],
                    "forces": [
                        {"force_cqi": 1, "general_cqi": 118, "is_army": True, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": [{"key": "u_inf", "strength_pct": 100}] * 16},
                    ],
                },
                {
                    "key": "mk_fact_nicaea",
                    "name": "Nicaea",
                    "at_war_with": ["mk_fact_venice"],
                    "regions": ["reg_smyrna"],
                    "characters": [
                        {"cqi": 205, "forename": "Laskaris", "is_general": True, "force_cqi": 2, "x": 21, "y": 21, "region": "reg_smyrna", "in_settlement": False, "movement_percent": 0},
                    ],
                    "forces": [
                        {"force_cqi": 2, "general_cqi": 205, "is_army": True, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": [{"key": "u_inf", "strength_pct": 100}] * 6},
                    ],
                },
            ],
            "regions": [
                {"key": "reg_rhodes", "name": "Rhodes", "owner": "mk_fact_venice", "x": 30, "y": 8, "garrison_unit_count": 6, "adjacent": [], "slots": [{"type": "primary", "has_building": True, "building": {"key": "b_city", "chain": "city_major"}}, {"type": "port", "has_building": True, "building": {"key": "b_port", "chain": "port"}}]},
                {"key": "reg_smyrna", "name": "Smyrna", "owner": "mk_fact_nicaea", "x": 20, "y": 22, "garrison_unit_count": 6, "adjacent": [], "slots": [{"type": "primary", "has_building": True, "building": {"key": "b_city", "chain": "city_major"}}, {"type": "port", "has_building": True, "building": {"key": "b_port", "chain": "port"}}]},
            ],
            "db_units": {"u_inf": {"recruitment_cost": 450, "num_men": 120}},
            "db_buildings": {},
        }

        b = br.build_briefing(st, "mk_fact_venice", terrain_map=tmap, include_map=False)
        nic = next(f for f in b["notable_factions"] if f["key"] == "mk_fact_nicaea")
        smyrna_odds = nic["nearby_regions"][0]["assault_odds"]
        self.assertTrue(smyrna_odds.get("requires_sea_embark"))
        self.assertEqual(len(smyrna_odds.get("embark_xy") or []), 2)
        ewx, ewy = smyrna_odds["embark_xy"]
        self.assertTrue(tmap.is_water(ewx, ewy))

        p_txt = pl.build_turn_prompt("You rule Venice.", mem.default_memory("mk_fact_venice"), b)
        self.assertIn(f"|EMBARK_FIRST@{ewx},{ewy}", p_txt)

        # Unembarked attack_settlement & attack_army across sea are rejected with clickable coastal water coordinate hint!
        val1, rej1 = ex.validate_orders(
            [{"type": "attack_settlement", "cqi": 118, "target_region_key": "reg_smyrna"}],
            b,
            terrain_map=tmap,
        )
        self.assertEqual(val1, [])
        self.assertEqual(len(rej1), 1)
        self.assertIn("no land route", rej1[0]["reason"])
        self.assertIn(f"({ewx}, {ewy})", rej1[0]["reason"])

        val2, rej2 = ex.validate_orders(
            [{"type": "attack_army", "cqi": 118, "target_cqi": 205}],
            b,
            terrain_map=tmap,
        )
        self.assertEqual(val2, [])
        self.assertIn("no land route", rej2[0]["reason"])

        # Once embarked at sea, attack_settlement succeeds!
        b_sea = json.loads(json.dumps(b))
        b_sea["our_faction"]["armies"][0]["is_at_sea"] = True
        b_sea["our_faction"]["armies"][0]["in_settlement"] = False
        b_sea["our_faction"]["armies"][0]["x"] = ewx
        b_sea["our_faction"]["armies"][0]["y"] = ewy
        val_sea, rej_sea = ex.validate_orders(
            [{"type": "attack_settlement", "cqi": 118, "target_region_key": "reg_smyrna"}],
            b_sea,
            terrain_map=tmap,
        )
        self.assertEqual(rej_sea, [])
        self.assertEqual(len(val_sea), 1)

        # Memory: queued=true is NOT reported as a completed assault, and repeated stalled transit increments stalled_attempts!
        comp = mem._compact_order_results(
            [{"orders": [{"type": "attack_settlement"}], "immediate_results": [{"type": "attack", "ok": True, "message": "attacker=character_cqi:118 defender=cqi:99 queued=true"}]}],
            for_prompt=True,
        )
        self.assertIn("dispatched_queued", comp[0]["dispatched"][0])
        self.assertNotIn("queued=true", comp[0]["dispatched"][0])

        ch1 = mem._merge_combat_history(
            [],
            [{"turn": 44, "army_cqi": 118, "target_region": "reg_smyrna", "battle_result": "unconfirmed", "distance_to_target_before_after": [25.5, 25.5]}],
        )
        self.assertNotIn("stalled_attempts", ch1[0])
        ch2 = mem._merge_combat_history(
            ch1,
            [{"turn": 45, "army_cqi": 118, "target_region": "reg_smyrna", "battle_result": "unconfirmed", "distance_to_target_before_after": [25.5, 25.5]}],
        )
        self.assertEqual(ch2[0].get("stalled_attempts"), 2)
        # Advancing closer on land does NOT trigger stalled_attempts
        ch_adv = mem._merge_combat_history(
            [{"turn": 44, "army_cqi": 77, "target_region": "reg_far", "battle_result": "unconfirmed", "distance_to_target_before_after": [34.0, 22.0]}],
            [{"turn": 45, "army_cqi": 77, "target_region": "reg_far", "battle_result": "unconfirmed", "distance_to_target_before_after": [22.0, 9.0]}],
        )
        self.assertNotIn("stalled_attempts", ch_adv[0])

    def test_real_attila_set_camp_zero_mp_unlock_and_order_priority(self) -> None:
        st = json.loads(json.dumps(_sample_state()))
        scot = next(f for f in st["factions"] if f["key"] == "mk_fact_scotland")
        # Real Attila reports movement_percent=100 (movement_remaining_pct=0) while in SET_CAMP!
        scot["characters"][0]["in_settlement"] = False
        scot["characters"][0]["movement_percent"] = 100
        scot["forces"][0]["stance"] = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_SET_CAMP"

        b = br.build_briefing(st, "mk_fact_scotland", include_map=False)
        arm = b["our_faction"]["armies"][0]
        cqi = arm["cqi"]
        self.assertEqual(arm["stance"], "SET_CAMP")
        self.assertEqual(arm["movement_remaining_pct"], 0)
        self.assertFalse(arm["can_move"])
        self.assertTrue(arm.get("can_restore_move_via_default"))

        # Moving without set_stance: DEFAULT gives an explicit actionable hint
        v_fail, r_fail = ex.validate_orders([{"type": "move_army", "cqi": cqi, "x": 135, "y": 620}], b)
        self.assertEqual(v_fail, [])
        self.assertIn(f"issue set_stance DEFAULT on cqi {cqi} first", r_fail[0]["reason"])

        # Normal order: set_stance DEFAULT + move_army succeeds in the same step even with movement_remaining_pct=0!
        v_ok, r_ok = ex.validate_orders(
            [
                {"type": "set_stance", "cqi": cqi, "stance": "DEFAULT"},
                {"type": "move_army", "cqi": cqi, "x": 135, "y": 620},
            ],
            b,
        )
        self.assertEqual(r_ok, [])
        self.assertEqual([o["type"] for o in v_ok], ["set_stance", "move_army"])

        # Reversed JSON order: _order_priority runs set_stance DEFAULT before move_army so both still succeed!
        v_rev, r_rev = ex.validate_orders(
            [
                {"type": "move_army", "cqi": cqi, "x": 135, "y": 620},
                {"type": "set_stance", "cqi": cqi, "stance": "DEFAULT"},
            ],
            b,
        )
        self.assertEqual(r_rev, [])
        self.assertEqual([o["type"] for o in v_rev], ["set_stance", "move_army"])

    def test_full_slot_zero_recruit_military_deadlock_and_same_turn_dismantle_followup(self) -> None:
        from ai_agent.faction_ai import run_turn as rt

        sax_state = {
            "turn": 38,
            "season": 0,
            "factions": [
                {
                    "key": "att_fact_saxones",
                    "name": "Saxons",
                    "treasury": 57572,
                    "regions": ["att_reg_frisia_tulifurdum"],
                    "characters": [
                        {"cqi": 11, "forename": "Hengist", "is_general": True, "force_cqi": 1, "x": 20, "y": 20, "region": "att_reg_frisia_tulifurdum", "in_settlement": True, "movement_percent": 0},
                    ],
                    "forces": [
                        {"force_cqi": 1, "general_cqi": 11, "is_army": True, "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", "units": [{"key": "u_spear", "strength_pct": 100}] * 7},
                    ],
                }
            ],
            "regions": [
                {
                    "key": "att_reg_frisia_tulifurdum",
                    "name": "Tulifurdum",
                    "owner": "att_fact_saxones",
                    "x": 20,
                    "y": 20,
                    "public_order": 18,
                    "sanitation": 6,
                    "squalor": 5,
                    "garrison_unit_count": 6,
                    "adjacent": [],
                    "slots": [
                        {"type": "primary", "has_building": True, "building": {"key": "att_bld_barbarian_city_major_3", "chain": "att_bch_barbarian_city_major"}},
                        {"type": "secondary", "has_building": True, "building": {"key": "att_bld_barbarian_sanitation_water_2", "chain": "att_bch_barbarian_water"}},
                        {"type": "secondary", "has_building": True, "building": {"key": "att_bld_barbarian_farm_goats_3", "chain": "att_bch_barbarian_goats"}},
                        {"type": "secondary", "has_building": True, "building": {"key": "att_bld_barbarian_farm_chickens_2", "chain": "att_bch_barbarian_chickens"}},
                    ],
                }
            ],
            "db_units": {"u_spear": {"recruitment_cost": 350, "num_men": 120}},
            "db_buildings": {
                "att_bld_barbarian_city_major_3": {"chain": "att_bch_barbarian_city_major", "level": 3, "create_cost": 5000},
                "att_bld_barbarian_sanitation_water_2": {"chain": "att_bch_barbarian_water", "level": 2, "create_cost": 2000},
                "att_bld_barbarian_farm_goats_3": {"chain": "att_bch_barbarian_goats", "level": 3, "create_cost": 3200},
                "att_bld_barbarian_farm_chickens_2": {"chain": "att_bch_barbarian_chickens", "level": 2, "create_cost": 2100},
                "att_bld_barbarian_military_infantry_1": {"chain": "att_bch_barbarian_infantry", "level": 1, "create_cost": 1600},
            },
        }

        b = br.build_briefing(sax_state, "att_fact_saxones", recruit_pools_by_cqi={11: []}, include_map=False)
        self.assertEqual(b["our_faction"]["regions"][0]["build_options"], [])
        hint = b["our_faction"].get("redevelop_for_military_hint")
        self.assertIsInstance(hint, dict)
        # Picks the lower-level duplicate farm (slot 3: chickens_2), never primary (slot 0) or tight sanitation (slot 1)!
        self.assertEqual(hint["region_key"], "att_reg_frisia_tulifurdum")
        self.assertEqual(hint["slot_index"], 3)
        self.assertEqual(hint["current_building_key"], "att_bld_barbarian_farm_chickens_2")

        p_txt = pl.build_turn_prompt("You rule the Saxons.", mem.default_memory("att_fact_saxones"), b)
        self.assertIn("Full-slot military deadlock", p_txt)

        # Simulate Step 1 dismantle_building -> offline retry briefing & delta trigger Step 2 military construction!
        step_valid, step_rej = ex.validate_orders(
            [{"type": "dismantle_building", "region_key": "att_reg_frisia_tulifurdum", "slot_index": 3}],
            b,
        )
        self.assertEqual(step_rej, [])
        ack = {"type": "instantly_dismantle_building", "ok": True, "message": "dispatched"}
        step_acks = [{"status": "executed", "actions": [ack]}]
        self.assertEqual(rt._collect_dismantle_outcomes(step_acks, step_valid), [])
        ack["return_value"] = {"has_building": False}
        ok_dism = rt._collect_dismantle_outcomes(step_acks, step_valid)
        self.assertEqual(ok_dism, [("att_reg_frisia_tulifurdum", 3)])

        next_b = rt._prepare_offline_retry_briefing(
            sax_state,
            "att_fact_saxones",
            player_faction_key=None,
            locked_slots={},
            busy_slots=set(),
            succeeded_builds=[],
            failed_builds=[],
            executed_repairs=[],
            executed_dismantles=ok_dism,
        )
        triggers, delta = rt._assess_step_and_build_delta(
            prev_briefing=b,
            next_briefing=next_b,
            step_valid=step_valid,
            step_rejected=[],
            step_acks=step_acks,
            step_imm=[{"type": "instantly_dismantle_building", "ok": True}],
            succeeded_builds=[],
            failed_builds=[],
            failed_repairs=[],
            succeeded_dismantles=ok_dism,
            deal_outcomes=[],
            retry_failed_builds=True,
            live_refreshed=False,
        )
        self.assertIn("build_or_repair_retry", triggers)
        upd_opts = delta["updated_build_options"]["att_reg_frisia_tulifurdum"]
        self.assertTrue(any(o["building_key"] == "att_bld_barbarian_military_infantry_1" for o in upd_opts))

    def test_council_emperor_prompt_preserves_siege_attrition_and_garrison_health(self) -> None:
        from ai_agent.faction_ai import imperial as imp

        emp_brief = {
            "turn": 12,
            "season": "spring",
            "our_faction": {
                "key": "att_fact_western_roman_empire",
                "name": "Western Roman Empire",
                "treasury": 9000,
                "regions": [
                    {
                        "key": "att_reg_italia_aquileia",
                        "name": "Aquileia",
                        "x": 380,
                        "y": 440,
                        "public_order": -62,
                        "rebellion_risk": "high",
                        "under_siege": True,
                        "siege_attrition_risk": True,
                        "garrison_avg_strength_pct": 43.5,
                        "garrison_men": 310,
                        "siege": {"turns_under_siege": 3, "besieger_cqi": 901},
                        "threatened": True,
                    }
                ],
                "armies": [],
            },
            "notable_factions": [],
            "incoming_offers": [],
            "recent_events": [],
        }
        emp_p = imp.build_emperor_prompt(
            "You are Emperor Honorius.",
            mem.default_memory("att_fact_western_roman_empire"),
            emp_brief,
            governor_summaries=[],
        )
        self.assertIn('"siege_attrition_risk":true', emp_p)
        self.assertIn('"garrison_avg_strength_pct":43.5', emp_p)
        self.assertIn('"garrison_men":310', emp_p)
        self.assertIn('"rebellion_risk":"high"', emp_p)
        self.assertIn('"turns_under_siege":3', emp_p)

    def test_speculative_validation_ignores_trade_options_changes(self) -> None:
        spec_b = {
            "turn": 6,
            "our_faction": {
                "key": "mk_fact_hungary",
                "treasury": 2000,
                "verified_trade_partners": [],
            },
            "notable_factions": [],
        }
        live_b = copy.deepcopy(spec_b)
        live_b["our_faction"]["verified_trade_partners"] = ["mk_fact_venice", "mk_fact_poland"]
        live_b["our_faction"]["trade_eligibility_status"] = "checked"
        ok, reason = rt.can_fast_validate_speculative_plan(spec_b, live_b, {"orders": []})
        self.assertEqual((ok, reason), (True, "validated_hit"))

        # Even when BOTH briefings were probed and verified trade partners differ,
        # do not invalidate the speculative cache — live validation handles any stale trade order.
        spec_probed = copy.deepcopy(live_b)
        spec_probed["our_faction"]["verified_trade_partners"] = ["mk_fact_venice"]
        ok2, reason2 = rt.can_fast_validate_speculative_plan(spec_probed, live_b, {"orders": []})
        self.assertEqual((ok2, reason2), (True, "validated_hit"))

    def test_speculative_validation_allows_army_healing_but_catches_heavy_losses(self) -> None:
        spec_b = {
            "turn": 8,
            "our_faction": {
                "key": "mk_fact_england",
                "treasury": 2000,
                "armies": [{
                    "cqi": 10, "x": 100, "y": 200, "can_move": True, "stance": "DEFAULT",
                    "unit_count": 15, "men": 1200, "avg_strength_pct": 80.0,
                    "in_settlement": True, "is_at_sea": False, "is_besieging": False, "siege": None,
                }],
            },
            "notable_factions": [],
        }
        healed = copy.deepcopy(spec_b)
        healed["our_faction"]["armies"][0]["men"] = 1320
        healed["our_faction"]["armies"][0]["avg_strength_pct"] = 88.0
        self.assertEqual(
            rt.can_fast_validate_speculative_plan(spec_b, healed, {"orders": []}),
            (True, "validated_hit"),
        )
        minor_attrition = copy.deepcopy(spec_b)
        minor_attrition["our_faction"]["armies"][0]["men"] = 1140  # -5%
        minor_attrition["our_faction"]["armies"][0]["avg_strength_pct"] = 76.0  # -4 pts
        self.assertEqual(
            rt.can_fast_validate_speculative_plan(spec_b, minor_attrition, {"orders": []}),
            (True, "validated_hit"),
        )
        heavy_loss = copy.deepcopy(spec_b)
        heavy_loss["our_faction"]["armies"][0]["men"] = 1000  # -16.7%
        self.assertEqual(
            rt.can_fast_validate_speculative_plan(spec_b, heavy_loss, {"orders": []}),
            (False, "own_army_changed:10:men"),
        )
        pct_drop = copy.deepcopy(spec_b)
        pct_drop["our_faction"]["armies"][0]["avg_strength_pct"] = 65.0  # -15 pts
        self.assertEqual(
            rt.can_fast_validate_speculative_plan(spec_b, pct_drop, {"orders": []}),
            (False, "own_army_changed:10:avg_strength_pct"),
        )

    def test_dismantle_downgrade_to_generic_counts_as_confirmed_success(self) -> None:
        downgrade_act = {
            "type": "instantly_dismantle_building",
            "ok": False,
            "message": "att_reg_gallaecia_bracara:1 has_building=true",
            "before": {
                "slot": {
                    "slot_name": "att_reg_gallaecia_bracara:1",
                    "has_building": True,
                    "building_key": "mk_bld_ibekingdoms_civic_major_estate_1",
                }
            },
            "after": {
                "slot": {
                    "slot_name": "att_reg_gallaecia_bracara:1",
                    "has_building": True,
                    "building_key": "mk_bld_ibekingdoms_civic_major_generic",
                }
            },
            "return_value": {"slot_name": "att_reg_gallaecia_bracara:1", "has_building": True},
        }
        self.assertTrue(rt._confirmed_writer_effect(downgrade_act))
        acks = [{"status": "executed", "actions": [downgrade_act]}]
        imm = rt._extract_immediate_results(acks)
        self.assertEqual(len(imm), 1)
        self.assertTrue(imm[0]["ok"])
        self.assertTrue(imm[0]["confirmed"])
        dismantles = rt._collect_dismantle_outcomes(
            acks,
            [{"type": "dismantle_building", "region_key": "att_reg_gallaecia_bracara", "slot_index": 1}],
        )
        self.assertEqual(dismantles, [("att_reg_gallaecia_bracara", 1)])

        unchanged_act = copy.deepcopy(downgrade_act)
        unchanged_act["after"]["slot"]["building_key"] = "mk_bld_ibekingdoms_civic_major_estate_1"
        self.assertFalse(rt._confirmed_writer_effect(unchanged_act))
        imm_fail = rt._extract_immediate_results([{"status": "executed", "actions": [unchanged_act]}])
        self.assertFalse(imm_fail[0]["ok"])


if __name__ == "__main__":
    unittest.main()
