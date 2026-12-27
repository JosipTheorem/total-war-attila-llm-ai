"""Tests for old profiles, offers answered by rules, and named army destinations."""

from array import array
from concurrent.futures import Future
from copy import deepcopy
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai_agent.faction_ai import briefing, config, directed_movement, executor, movement, planner, run_turn, terrain_map, watch_turns
from ai_agent.faction_ai.imperial import build_emperor_prompt
from ai_agent.faction_ai.telemetry import TurnTiming
from campaign_data.launcher import profiles
from test_faction_ai import _sample_state


class ProfileAndPolicyTests(unittest.TestCase):
    def test_profiles_with_removed_settings_still_load(self):
        raw = profiles.builtin_profile("custom")
        del raw["directed_movement"]
        old = profiles.resolve_profile({**raw, "turn_planning": "split_turn", "parallel_fanout": True})
        self.assertTrue(old.directed_movement)
        self.assertFalse(profiles.resolve_profile({**raw, "directed_movement": False}).directed_movement)

    def test_native_ai_policy_only_rpc_respects_planned_wars_and_never_calls_llm(self):
        state = {
            "turn": 24,
            "factions": [{"key": "mk_fact_venice", "at_war_with": ["mk_fact_milan"], "attitudes": {"mk_fact_pisa": 20, "mk_fact_hungary": -10, "mk_fact_croatia": 5}}],
            "regions": [{"key": "att_reg_dalmatia_siscia", "owner": "mk_fact_croatia"}],
        }
        mem_data = {
            "faction_key": "mk_fact_venice",
            "last_turn": 24,
            "strategic_plan": {
                "objective": {"requires_war_with": "mk_fact_bologna"},
                "army_directives": [{"role": "attack", "target_region_key": "att_reg_dalmatia_siscia"}],
            },
        }
        policy = {"auto_accept": ["trade_agreement", "non_aggression_pact"], "auto_reject": ["military_access"]}

        def fail_if_called(**_kw):
            raise AssertionError("policy_only offer must never invoke LLM")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mem_path = root / "venice.json"
            mem_path.write_text(json.dumps(mem_data), encoding="utf-8")
            prompt_path = root / "venice.txt"
            prompt_path.write_text("Venice.", encoding="utf-8")
            common = dict(
                agent="codex", faction_key="mk_fact_venice", player_faction_key="mk_fact_sicily",
                prompt_file=prompt_path, memory_file=mem_path, state_file=root / "state.json",
                rpc_dir=root, respond_fn=fail_if_called, diplomacy_policy=policy,
                write_response_file=False, defer_memory_write=True, cached_state=state,
            )
            # 1. Friendly non-target trade -> auto-accepted immediately
            r_ok = watch_turns.handle_pending_diplomacy_request(
                offer={"request_id": "p1", "proposer": "mk_fact_pisa", "recipient": "mk_fact_venice",
                       "actions": "trade_agreement", "offer_gold": 0, "demand_gold": 0, "policy_only": True},
                **common,
            )
            self.assertIsNotNone(r_ok)
            self.assertTrue(r_ok["accept"])

            # 2. Auto-rejected military_access -> declined immediately
            r_rej = watch_turns.handle_pending_diplomacy_request(
                offer={"request_id": "p2", "proposer": "mk_fact_pisa", "recipient": "mk_fact_venice",
                       "actions": "military_access", "offer_gold": 0, "demand_gold": 0, "policy_only": True},
                **common,
            )
            self.assertIsNotNone(r_rej)
            self.assertFalse(r_rej["accept"])

            # 3. Planned war target (from strategic_plan objective or army_directives region owner) -> None (fall back to incoming_offers)
            for target in ("mk_fact_bologna", "mk_fact_croatia"):
                r_war = watch_turns.handle_pending_diplomacy_request(
                    offer={"request_id": f"w-{target}", "proposer": target, "recipient": "mk_fact_venice",
                           "actions": "non_aggression_pact", "offer_gold": 0, "demand_gold": 0, "policy_only": True},
                    **common,
                )
                self.assertIsNone(r_war)

            # 4. Negative attitude NAP (att=-10) -> None (not auto-accepted; falls back to LLM turn)
            r_neg = watch_turns.handle_pending_diplomacy_request(
                offer={"request_id": "p4", "proposer": "mk_fact_hungary", "recipient": "mk_fact_venice",
                       "actions": "non_aggression_pact", "offer_gold": 0, "demand_gold": 0, "policy_only": True},
                **common,
            )
            self.assertIsNone(r_neg)

            # 5. No diplomacy_policy -> None without calling LLM
            r_none = watch_turns.handle_pending_diplomacy_request(
                offer={"request_id": "p5", "proposer": "mk_fact_pisa", "recipient": "mk_fact_venice",
                       "actions": "trade_agreement", "offer_gold": 0, "demand_gold": 0, "policy_only": True},
                **{**common, "diplomacy_policy": None},
            )
            self.assertIsNone(r_none)


class DirectedMovementTests(unittest.TestCase):
    def setUp(self):
        self.map = terrain_map.TerrainMap(30, 30, array("H", [
            terrain_map.build_raw_tile(cgt=terrain_map.CGT_GRASSLAND, land_passable=True)
        ] * 900))
        self.army = {"cqi": 11, "force_cqi": 111, "x": 2, "y": 2, "stance": "DEFAULT", "can_move": True,
                     "movement_remaining_pct": 100}
        self.lead = {"cqi": 12, "force_cqi": 112, "x": 13, "y": 9, "stance": "DEFAULT", "can_move": True}
        self.board = {"our_faction": {"key": "own", "at_war_with": ["enemy"], "armies": [self.army, self.lead]}}
        self.move = {"type": "move_army", "cqi": 11, "x": 4, "y": 2,
                     "requested_xy": [9, 9], "waypoints": [[4, 2]]}
        self.goal = {"type": "rally_with", "cqi": 11, "force_cqi": 111, "target_cqi": 12,
                     "target_force_cqi": 112, "staging_xy": [9, 9]}

    def test_completed_waypoint_continues_to_unsent_goal_with_ap(self):
        batches = executor.build_state_writer_batches([self.move], "own", mid_turn=True)

        def receipt(commands):
            return [{"command_id": b["command_id"], "status": "executed",
                     "actions": [{"type": a["type"], "ok": True} for a in b["actions"]]} for b in commands]

        after = {"x": 4, "y": 2, "force_cqi": 111, "movement_percent": 20, "in_settlement": False,
                 "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT"}
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(run_turn, "read_move_positions", side_effect=[({11: after}, "read1"), ({11: {**after, "x": 9, "y": 9}}, "read2")]),
            patch.object(run_turn, "submit_batches", side_effect=lambda commands, **kw: receipt(commands)) as submit,
            patch.object(directed_movement, "route_move_waypoints", return_value=[(9, 9)]),
        ):
            results, blocker = run_turn._read_and_recover_moves(
                faction_key="own", turn=4, step=1, briefing=self.board, orders=[self.move], batches=batches,
                acks=receipt(batches), memory_path=Path(tmp) / "memory.json", terrain_map=self.map, retries_used=set(),
                attempted_moves={(11, 4, 2), (11, 9, 9)}, timing=TurnTiming(), before_order_write=None,
                after_execute_fn=None, check_cancel=None, movement_goals={11: self.goal},
            )
            submit.assert_called_once()
        self.assertIsNone(blocker)
        self.assertEqual(results[0]["to_xy"], (9, 9))
        self.assertEqual(results[0]["retry_method"], "next_waypoint")

    def test_rally_is_never_refused_for_winter_terrain(self):
        # Live 2 Dec 2026: England's Caernarvon staging was refused all winter; staging now goes ahead.
        rally = {"type": "rally_with", "cqi": 11, "target_cqi": 12}
        with (
            patch.object(directed_movement, "route_move_waypoints", return_value=[(4, 2), (9, 9)]),
            patch.object(directed_movement, "exposed_move_tile", return_value=True),
        ):
            valid, rejected, _ = directed_movement.resolve_orders([rally], self.board, self.map, {}, resume=False)
        self.assertEqual(rejected, [])
        self.assertEqual(valid[0]["type"], "move_army")

    def test_staging_prefers_a_dry_tile_when_one_exists(self):
        rally = {"type": "rally_with", "cqi": 11, "target_cqi": 12}
        with patch.object(directed_movement, "exposed_move_tile", side_effect=lambda terrain, board, p: p[1] < 9):
            valid, rejected, _ = directed_movement.resolve_orders([rally], self.board, self.map, {}, resume=False)
        self.assertEqual(rejected, [])
        self.assertGreaterEqual(valid[0]["y"], 9)

    def test_goal_without_cached_path_goes_to_engine_as_raw_destination(self):
        # Live 1 Dec 2026: the terrain cache lacks river crossings the engine uses (Pál -> Pecs).
        self.board["our_faction"]["regions"] = [{"key": "home", "x": 20, "y": 20}]
        order = {"type": "enter_settlement", "cqi": 11, "target_region_key": "home"}
        with patch.object(executor, "route_move_waypoints", return_value=None):
            valid, rejected = executor.validate_orders([order], self.board, terrain_map=self.map, directed_goal_cqis={11})
        self.assertEqual(rejected, [])
        self.assertEqual((valid[0]["x"], valid[0]["y"], valid[0]["target_region_key"]), (20, 20, "home"))
        self.assertNotIn("waypoints", valid[0])

    def test_land_army_to_open_sea_needs_embark_flag(self):
        sea = terrain_map.build_raw_tile(is_sea=True, land_passable=False)
        self.map.tiles[10 * 30 + 10] = sea
        self.assertTrue(self.map.is_open_sea(10, 10))
        move = {"type": "move_army", "cqi": 11, "x": 10, "y": 10}
        valid, rejected = executor.validate_orders([move], self.board, terrain_map=self.map)
        self.assertEqual(valid, [])
        self.assertIn("open sea", rejected[0]["reason"])
        self.assertIn("nearest land tile", rejected[0]["reason"])
        valid, rejected = executor.validate_orders([{**move, "embark": True}], self.board, terrain_map=self.map)
        self.assertEqual(rejected, [])
        self.assertEqual((valid[0]["x"], valid[0]["y"]), (10, 10))

    def test_hostile_city_staging_and_support_use_the_reachable_ring(self):
        # Start close, then exercise the wider fallback used after a refusal.
        self.board["notable_factions"] = [
            {"key": "enemy", "relation": "at_war", "nearby_regions": [{"key": "fort", "x": 20, "y": 20}]}
        ]
        stage = {"type": "stage_near_settlement", "cqi": 11, "target_region_key": "fort"}
        orders, rejected, goals = directed_movement.resolve_orders([stage], self.board, self.map, {}, resume=False)
        self.assertEqual(rejected, [])
        distance = math.dist((orders[0]["x"], orders[0]["y"]), (20, 20))
        self.assertTrue(5.10 <= distance <= 5.80, distance)
        campaign = self.board.get("campaign_name")
        self.addCleanup(config.reset_hostile_staging_ring, campaign)
        config.promote_hostile_staging_ring(campaign)
        orders, rejected, _ = directed_movement.resolve_orders([stage], self.board, self.map, {}, resume=False)
        self.assertEqual(rejected, [])
        distance = math.dist((orders[0]["x"], orders[0]["y"]), (20, 20))
        self.assertTrue(7.28 <= distance <= 7.62, distance)

        attack = {"type": "attack_settlement", "cqi": 12, "target_region_key": "fort", "support_cqis": [11]}
        self.army.update(x=27, y=22)  # 7.3 tiles from the city
        self.assertIsNone(executor._attack_support_error(attack, {11: self.army}, self.lead, (20, 20),
                                                         config.active_settlement_support_radius(campaign)))
        self.army.update(x=30, y=20)  # 10 tiles
        error = executor._attack_support_error(attack, {11: self.army}, self.lead, (20, 20), config.active_settlement_support_radius(campaign))
        self.assertIn("10.0 tiles from the target and must be within 7.6", error)

    def test_spent_reading_after_a_move_still_allows_one_continuation(self):
        after = {"x": 4, "y": 2, "movement_percent": 100, "in_settlement": False,
                 "stance": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT"}
        observed = movement.move_readback(self.move, {"x": 2, "y": 2, "movement_remaining_pct": 100, "stance": "DEFAULT"},
                                          after, dispatched=True, sent=[(4, 2)])
        self.assertEqual((observed["movement_left_pct"], observed["movement_left_unreliable"]), (0, True))
        with patch.object(directed_movement, "route_move_waypoints", return_value=[(9, 9)]):
            leg = directed_movement.next_goal_leg(self.move, self.army, observed, self.board, self.map, avoid=set())
        self.assertEqual((leg[0]["x"], leg[0]["y"], leg[1]), (9, 9, "next_waypoint"))
        unmoved = movement.move_readback(self.move, {"x": 4, "y": 2, "movement_remaining_pct": 0, "stance": "DEFAULT"},
                                         after, dispatched=True, sent=[(9, 9)])
        self.assertNotIn("movement_left_unreliable", unmoved)

    def test_moved_army_gets_distance_estimate_and_exhaustion_is_not_stuck(self):
        walked, per_turn, exhausted = {}, {}, set()
        hop = {"cqi": 11, "from_xy": (2, 2), "to_xy": (14, 2), "movement_per_turn": 3168, "writer_acknowledged": True}
        run_turn._record_walked([hop], self.board, walked, per_turn, exhausted)
        refreshed = {"our_faction": {"armies": [{**self.army, "x": 14, "movement_remaining_pct": 0, "can_move": False}]}}
        run_turn._apply_movement_estimates(refreshed, walked, per_turn, exhausted)
        army = refreshed["our_faction"]["armies"][0]
        self.assertEqual((army["movement_remaining_pct"], army["can_move"], army["movement_estimated"]), (67, True, True))

        # The estimate was wrong: the next move did not budge the army. It is out of movement, not stuck.
        failed = {"cqi": 11, "from_xy": (14, 2), "to_xy": (14, 2), "status": "blocked", "writer_acknowledged": True}
        run_turn._record_walked([failed], refreshed, walked, per_turn, exhausted)
        self.assertIn(11, exhausted)
        again = {"our_faction": {"armies": [{**self.army, "x": 14, "movement_remaining_pct": 0, "can_move": False}]}}
        run_turn._apply_movement_estimates(again, walked, per_turn, exhausted)
        self.assertFalse(again["our_faction"]["armies"][0]["can_move"])

        # A long march leaves nothing worth estimating.
        walked2 = {11: 37.5}
        long_march = {"our_faction": {"armies": [{**self.army, "movement_remaining_pct": 0, "can_move": False}]}}
        run_turn._apply_movement_estimates(long_march, walked2, {11: 3168.0}, set())
        self.assertNotIn("movement_estimated", long_march["our_faction"]["armies"][0])

    def test_refused_hostile_staging_steps_one_ring_outward(self):
        # Live: Eblana allowed 9.06 tiles but refused 8.06; Philippopolis allowed 7.28.
        self.board["notable_factions"] = [
            {"key": "enemy", "relation": "at_war", "nearby_regions": [{"key": "fort", "x": 20, "y": 20}]}
        ]
        goal = {"type": "stage_near_settlement", "cqi": 11, "target_region_key": "fort", "target_owner": "enemy"}
        order = {"type": "move_army", "cqi": 11, "x": 13, "y": 18}
        observed = {"status": "blocked", "to_xy": (5, 15), "movement_left_pct": 100}
        retry, method = directed_movement.outer_staging_retry(order, observed, goal, self.board, self.map, avoid=set())
        distance = math.dist((retry["x"], retry["y"]), (20, 20))
        self.assertEqual(method, "outer_staging_ring")
        self.assertTrue(math.dist((13, 18), (20, 20)) + 1.2 <= distance <= math.dist((13, 18), (20, 20)) + 3.0)
        # Out of movement or an own city: no outward retry.
        self.assertIsNone(directed_movement.outer_staging_retry(
            order, {**observed, "movement_left_pct": 0}, goal, self.board, self.map, avoid=set()))
        self.assertIsNone(directed_movement.outer_staging_retry(
            order, observed, {**goal, "target_owner": "own"}, self.board, self.map, avoid=set()))

    def test_staging_near_a_city_before_war_is_allowed(self):
        # Live 2 Dec 2026: England and Hungary tried to stage outside a target before declaring war.
        self.board["notable_factions"] = [
            {"key": "neighbour", "relation": "neutral", "nearby_regions": [{"key": "town", "x": 20, "y": 20}]}
        ]
        stage = {"type": "stage_near_settlement", "cqi": 11, "target_region_key": "town"}
        orders, rejected, goals = directed_movement.resolve_orders([stage], self.board, self.map, {}, resume=False)
        self.assertEqual(rejected, [])
        low, high = config.HOSTILE_SETTLEMENT_STAGING_RING
        self.assertTrue(low <= math.dist((orders[0]["x"], orders[0]["y"]), (20, 20)) <= high)
        self.assertEqual(goals[11]["target_owner"], "neighbour")
        # An unknown city is still rejected.
        _, rejected, _ = directed_movement.resolve_orders(
            [{**stage, "target_region_key": "nowhere"}], self.board, self.map, {}, resume=False)
        self.assertEqual(len(rejected), 1)

    def test_trade_probe_result_is_reused_for_a_few_unchanged_turns(self):
        own = {"key": "own", "regions": [{"key": "r1"}], "at_war_with": ["enemy"], "trading_with": []}
        memory: dict = {}
        run_turn._store_trade_probe(memory, own, 10, ["partner"], "checked")
        self.assertEqual(run_turn._cached_trade_probe(memory, own, 10), (["partner"], "checked"))
        self.assertEqual(run_turn._cached_trade_probe(memory, own, 10 + config.TRADE_PROBE_INTERVAL_TURNS - 1),
                         (["partner"], "checked"))
        # Too old, an earlier save, or a changed trade situation: probe again.
        self.assertIsNone(run_turn._cached_trade_probe(memory, own, 10 + config.TRADE_PROBE_INTERVAL_TURNS))
        self.assertIsNone(run_turn._cached_trade_probe(memory, own, 9))
        # The briefing omits empty lists and a false route limit; that is the same situation.
        briefing_shape = {"key": "own", "regions": [{"key": "r1"}], "at_war_with": ["enemy"]}
        self.assertEqual(run_turn._cached_trade_probe(memory, briefing_shape, 11), (["partner"], "checked"))
        for changed in ({"trading_with": ["partner"]}, {"at_war_with": []}, {"regions": [{"key": "r1"}, {"key": "r2"}]}):
            self.assertIsNone(run_turn._cached_trade_probe(memory, {**own, **changed}, 11))
        # A partial or failed probe is never cached.
        run_turn._store_trade_probe(memory, own, 11, [], "partial")
        self.assertNotIn("_trade_probe", memory)

    def _wall_map(self, gap_x: int) -> terrain_map.TerrainMap:
        grass = terrain_map.build_raw_tile(cgt=terrain_map.CGT_GRASSLAND, land_passable=True)
        rock = terrain_map.build_raw_tile(cgt=terrain_map.CGT_GRASSLAND, land_passable=False)
        tiles = array("H", [grass] * 900)
        for x in range(30):
            if x != gap_x:
                tiles[10 * 30 + x] = rock
        return terrain_map.TerrainMap(30, 30, tiles)

    def test_cached_detour_sends_raw_destination(self):
        # Live T4 Portugal: the cache lacked a Guadiana crossing, so a 16-tile hop became a 105-tile
        # route and the first corner marched the army away from Badajoz.
        self.army.update(x=2, y=5)
        order = {"type": "move_army", "cqi": 11, "x": 2, "y": 15}
        far_gap = self._wall_map(gap_x=28)
        self.assertIsNone(terrain_map.route_move_waypoints(far_gap, self.board, "own", (2, 5), (2, 15)))
        valid, rejected = executor.validate_orders([order], self.board, terrain_map=far_gap)
        self.assertEqual(rejected, [])
        self.assertEqual((valid[0]["x"], valid[0]["y"]), (2, 15))
        self.assertNotIn("waypoints", valid[0])
        # A normal detour around a nearby obstacle keeps its cached corners.
        near_gap = self._wall_map(gap_x=5)
        self.assertIsNotNone(terrain_map.route_move_waypoints(near_gap, self.board, "own", (2, 5), (2, 15)))
        valid, _ = executor.validate_orders([order], self.board, terrain_map=near_gap)
        self.assertIn("waypoints", valid[0])

    def test_move_inside_enemy_city_ring_stages_on_the_ring(self):
        self.board["notable_factions"] = [
            {"key": "enemy", "relation": "at_war", "nearby_regions": [{"key": "fort", "x": 20, "y": 20}]},
            {"key": "friend", "relation": "trading", "nearby_regions": [{"key": "town", "x": 5, "y": 25}]},
        ]
        order = {"type": "move_army", "cqi": 11, "x": 17, "y": 18}
        valid, rejected = executor.validate_orders([order], self.board, terrain_map=self.map)
        self.assertEqual(rejected, [])
        low, high = config.HOSTILE_SETTLEMENT_STAGING_RING
        self.assertTrue(low <= math.dist((valid[0]["x"], valid[0]["y"]), (20, 20)) <= high)
        self.assertEqual(valid[0]["ring_snapped_from"], [17, 18])
        # An army already staged on the ring is refused instead of bouncing along it.
        self.army.update(x=valid[0]["x"], y=valid[0]["y"])
        valid2, rejected2 = executor.validate_orders([order], self.board, terrain_map=self.map)
        self.assertEqual(valid2, [])
        self.assertIn("already staged", rejected2[0]["reason"])
        # Outside the ring, near a city we are not at war with, or already closer than the ring: unchanged.
        for x, y, start in ((10, 10, (2, 2)), (5, 22, (2, 2)), (18, 19, (17, 17))):
            self.army.update(x=start[0], y=start[1])
            valid, _ = executor.validate_orders(
                [{"type": "move_army", "cqi": 11, "x": x, "y": y}], self.board, terrain_map=self.map,
            )
            self.assertEqual((valid[0]["x"], valid[0]["y"]), (x, y))
            self.assertNotIn("ring_snapped_from", valid[0])

    def test_route_skips_a_corner_next_to_the_army(self):
        with (
            patch.object(terrain_map, "find_land_path", return_value=[(2, 2), (3, 3), (12, 3)]),
            patch.object(terrain_map, "smooth_waypoints", return_value=[(3, 3), (12, 3), (25, 3)]),
        ):
            wps = terrain_map.route_move_waypoints(self.map, self.board, "own", (2, 2), (25, 3))
        self.assertEqual(wps, [(12, 3), (25, 3)])

    def test_support_moves_only_when_outside_attack_range(self):
        self.board["notable_factions"] = [
            {"key": "enemy", "relation": "at_war", "nearby_regions": [{"key": "fort", "x": 14, "y": 9}]}
        ]
        attack = {"type": "attack_settlement", "cqi": 12, "target_region_key": "fort", "support_cqis": [11]}
        stage = {"type": "stage_near_settlement", "cqi": 11, "target_region_key": "fort"}
        orders, rejected, _ = directed_movement.resolve_orders([attack, stage], self.board, self.map, {}, resume=False)
        self.assertEqual(len(rejected), 0)
        valid, rejected = executor.validate_orders(orders, self.board, terrain_map=self.map)
        self.assertEqual([o["type"] for o in valid], ["move_army"])
        self.assertIn("not verified within reinforcement range", rejected[0]["reason"])

        self.army.update(x=10, y=8)
        withdraw = {"type": "move_army", "cqi": 11, "x": 3, "y": 3}
        disband = {"type": "disband_army", "cqi": 11}
        orders, rejected, _ = directed_movement.resolve_orders(
            [attack, withdraw, disband], self.board, self.map, {}, resume=False,
        )
        self.assertEqual(orders, [attack])
        self.assertEqual([r["order"] for r in rejected], [withdraw, disband])

    def test_no_continuation_when_movement_is_spent(self):
        observed = {
            "requested_xy": (9, 9), "dispatched_xy": [(4, 2)], "from_xy": (2, 2), "to_xy": (4, 2),
            "writer_acknowledged": True, "movement_left_pct": 0, "stance_after": "DEFAULT",
        }
        self.assertIsNone(directed_movement.next_goal_leg(
            self.move, self.army, observed, self.board, self.map, avoid=set(),
        ))

    def test_partial_arrival_can_place_the_army_in_support_range(self):
        self.army.update(x=9, y=8)
        evidence = {"cqi": 11, "writer_acknowledged": True, "status": "waypoint_reached", "to_xy": (9, 8)}
        ready = directed_movement.support_staged([evidence], {11: self.goal}, self.board, set())
        self.assertEqual(ready[0]["observed_support_xy"], (9, 8))
        self.assertEqual(ready[0]["nearby_mobile_armies"][0]["cqi"], 12)
        self.assertEqual(directed_movement.support_staged([evidence], {11: self.goal}, self.board, {12}), [])
