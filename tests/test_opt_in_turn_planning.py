"""Regression tests for the opt-in split turn and named army destinations."""

from array import array
from concurrent.futures import Future
from copy import deepcopy
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai_agent.faction_ai import briefing, config, directed_movement, executor, movement, planner, run_turn, split_turn, terrain_map, watch_turns
from ai_agent.faction_ai.imperial import build_emperor_prompt
from ai_agent.faction_ai.telemetry import TurnTiming
from campaign_data.launcher import profiles
from test_faction_ai import _sample_state


def _hold(faction, turn):
    return {"active_faction": faction, "turn_number": turn, "active_phase": "FactionAboutToEndTurn",
            "is_player_turn": False, "pending_battle": {"is_active": False}}


def _deal(target, term):
    return {"type": "propose_deal", "target_faction_key": target, "actions": [term]}


class OptInPlanningTests(unittest.TestCase):
    def test_existing_profiles_keep_current_modes(self):
        raw = profiles.builtin_profile("custom")
        del raw["turn_planning"], raw["directed_movement"]
        current = profiles.resolve_profile(raw)
        self.assertEqual(current.turn_planning, "current")
        self.assertTrue(current.directed_movement)
        new = profiles.resolve_profile({**raw, "turn_planning": "split_turn", "directed_movement": False})
        self.assertEqual(new.turn_planning, "split_turn")
        self.assertFalse(new.directed_movement)

    def test_early_deals_defer_open_negotiation_war_peace_and_watched_courts(self):
        board = {
            "our_faction": {"key": "scotland", "at_war_with": ["enemy"]},
            "incoming_offers": [{"proposer": "negotiating"}],
            "notable_factions": [
                {"key": key, "relation": "neutral", "attitude_tier": "friendly"}
                for key in ("trader", "partner", "enemy", "negotiating", "watched", "planned_target")
            ],
        }
        memory = {"strategic_plan": {"objective": {"requires_war_with": "planned_target"}}}
        selected, deferred = split_turn.choose_early_deals([
            _deal("trader", "trade_agreement"), _deal("partner", "military_access"), _deal("enemy", "peace"),
            _deal("negotiating", "non_aggression_pact"), _deal("watched", "non_aggression_pact"),
            _deal("planned_target", "non_aggression_pact"),
        ], board, memory, deferred_targets={"watched"}, turn=4)
        self.assertEqual([o["actions"] for o in selected], [["trade_agreement"], ["military_access"]])
        self.assertEqual([o["target_faction_key"] for o in deferred], ["enemy", "negotiating", "watched", "planned_target"])

    def test_construction_advice_is_a_fresh_prompt_only_shortlist(self):
        options = [{"slot_index": i, "building_key": f"building_{i}", "cost": 100 + i} for i in range(5)]
        calm = {"key": "town", "build_options": options}
        urgent = {"key": "front", "under_siege": True, "build_options": options, "repair_options": [{"slot_index": 1}]}
        original = {"our_faction": {"regions": [calm, urgent]}}
        short = split_turn.shortlist_buildings(original, [
            {"region_key": "town", "slot_index": 4, "building_key": "building_4", "reason": "Granary"},
            {"region_key": "town", "slot_index": 5, "building_key": "old_option", "reason": "Stale"},
        ])
        self.assertEqual(len(short["our_faction"]["regions"][0]["build_options"]), 3)
        self.assertEqual(short["our_faction"]["regions"][0]["build_options"][0]["recommended_reason"], "Granary")
        self.assertEqual(short["our_faction"]["regions"][1], urgent)
        self.assertEqual(len(calm["build_options"]), 5)

    def test_verified_early_deal_runs_before_tactical_and_refreshes_context(self):
        faction = config.FACTION_KEY
        target = "mk_fact_danes"
        state = _sample_state()
        state["is_player_turn"] = False
        turn = state["turn"]
        base = briefing.build_briefing(state, faction)
        base["notable_factions"].append({"key": target, "relation": "neutral"})
        for army in base["our_faction"]["armies"]:
            army["stance"] = "DEFAULT"
        fresh = deepcopy(base)
        fresh["our_faction"]["non_aggression_pacts_with"] = [target]
        prepared = {"buildable_by_slot": {"town:2": ["mill"]}, "constructing_slots": {"town:1": True},
                    "state_request_id": "initial-dump", "early_diplomacy_held_guard": True,
                    "world_vassals": {target: {"vassals": ["subject"]}}}
        proposal = _deal(target, "non_aggression_pact")
        malformed = {**proposal, "offer_gold": "free"}
        aliased = {k: v for k, v in proposal.items() if k != "actions"} | {"treaty": "NAP"}
        calls = []

        def send(batches, **kwargs):
            calls.append("dispatch")
            deal = batches[0]["actions"][0]
            self.assertEqual(deal["expected_held_turn"], turn)
            return [{"command_id": batches[0]["command_id"], "status": "executed", "after": _hold(faction, turn),
                     "actions": [{"type": "propose_deal", "ok": True, "message": "accepted=true",
                                  "return_value": {"target_faction_key": target}}]}]

        def reload_snapshot(*args, **kwargs):
            calls.append("refresh")
            self.assertEqual(kwargs["prepared_briefing"]["buildable_by_slot"], prepared["buildable_by_slot"])
            self.assertNotIn("state_request_id", kwargs["prepared_briefing"])
            return state, fresh, True

        def tactical(prompt, **kwargs):
            calls.append("tactical")
            self.assertIn('"status":"accepted"', prompt)
            self.assertIn("vassals=subject", prompt)
            return json.dumps({"orders": [aliased, malformed]})

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(run_turn, "submit_batches", side_effect=send) as submitted,
            patch.object(run_turn, "_load_and_probe_briefing", side_effect=reload_snapshot),
            patch.object(run_turn, "load_or_probe_terrain_map", return_value=None),
            patch.object(planner, "send_codex_message", side_effect=tactical),
        ):
            result = run_turn.run_faction_turn(
                agent="codex", faction_key=faction, max_steps=1, strategic_review=False, include_faction_lore=False,
                memory_file=Path(tmp) / "memory.json", execute=True, refresh_state=True, mid_turn=True,
                preloaded_state_briefing=(state, base, True), prepared_briefing=prepared,
                turn_preparation={"orders": [proposal]}, preparation_hold=_hold(faction, turn), building_shortlist=True,
            )
            submitted.assert_called_once()
        self.assertEqual(calls, ["dispatch", "refresh", "tactical"])
        reasons = [o["reason"] for o in result["rejected_orders"]]
        self.assertTrue(any("non-negative integers" in r for r in reasons))
        self.assertTrue(any("already attempted diplomacy" in r for r in reasons))

    def test_watcher_uses_ready_peer_plan_and_never_waits_for_late_peer(self):
        names = (config.FACTION_KEY, "mk_fact_wales", "mk_fact_france")
        state = _sample_state()
        state.update(request_id="peer-dump", is_player_turn=False)
        ready, late = Future(), Future()
        plan = {"plan": {"orders": []}, "seconds": 1.0, "usage": {"input_tokens": 25}}
        ready.set_result(plan)
        late.set_running_or_notify_cancel()
        futures = {names[1]: ready, names[2]: late}
        dispatch_order = iter(names)
        calls, audit = {}, []

        def wait_phase(actor, **kwargs):
            prepared = {"state_request_id": "peer-dump"}
            if actor == names[0]:
                prepared["peers"] = {key: {} for key in names[1:]}
            return {"status": "ready", "snapshot": _hold(actor, state["turn"]), "prepared": prepared}

        def tactical(**kwargs):
            actor = kwargs["faction_key"]
            calls[actor] = kwargs
            if actor == names[2]:
                late.set_result(plan)
            return {"turn": state["turn"], "faction_key": actor, "valid_orders": [], "rejected_orders": []}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dump = root / "state.json"
            dump.write_text(json.dumps(state), encoding="utf-8")
            roster = {actor: (root / f"{actor}.txt", root / f"{actor}.json") for actor in names}
            for prompt, _ in roster.values():
                prompt.write_text("test", encoding="utf-8")
            prompt, memory = roster.pop(names[0])
            with (
                patch.object(watch_turns, "run_faction_turn", tactical),
                patch.object(watch_turns, "ThreadPoolExecutor") as pool,
                patch.object(watch_turns.sw_write, "write_command"),
                patch.object(watch_turns.sw_write, "wait_for_result", return_value={"status": "executed"}),
            ):
                pool.return_value.submit.side_effect = lambda function, **kw: futures[kw["faction_key"]]
                result = watch_turns.watch_turns(
                    faction_key=names[0], prompt_file=prompt, memory_file=memory, additional_factions=roster,
                    ai_settings_by_faction={actor: config.AISettings("codex", None, None) for actor in names},
                    state_file=dump, max_turns=3, turn_planning="split_turn", check_running=False, sleep_fn=lambda _: None,
                    command_path=root / "command.json", result_path=root / "results",
                    arm_fn=lambda fk, **kw: ({"command_id": f"hold-{fk}"}, {}),
                    wait_any_hold_fn=lambda *args, **kw: {
                        "status": "held", "faction_key": next(dispatch_order), "hold_result": {"after": {"turn_number": 4}},
                    },
                    wait_phase_fn=wait_phase, release_fn=lambda *a, **kw: {"status": "released"},
                    probe_fn=lambda *a, **kw: ({"turn_number": 4, "is_player_turn": False, "blocking_ui": []}, {}),
                    run_turn_fn=tactical, lock_native_diplomacy=False, on_audit_fn=audit.append,
                )
        self.assertEqual(result["status"], "completed")
        self.assertNotIn("turn_preparation", calls[names[0]])
        self.assertEqual(calls[names[1]]["turn_preparation"], plan["plan"])
        self.assertEqual(calls[names[1]]["preparation_hold"], _hold(names[1], 4))
        self.assertEqual(calls[names[1]]["watched_factions"], set(names))
        self.assertNotIn("turn_preparation", calls[names[2]])
        self.assertTrue(any(row["event"] == "split_planning_late_completion" and row["usage"] == plan["usage"] for row in audit))

    def test_wrong_actor_does_not_get_early_orders(self):
        state = _sample_state()
        state["is_player_turn"] = False
        faction = config.FACTION_KEY
        base = briefing.build_briefing(state, faction)
        for army in base["our_faction"]["armies"]:
            army["stance"] = "DEFAULT"
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch.object(run_turn, "submit_batches") as submit,
                patch.object(run_turn, "load_or_probe_terrain_map", return_value=None),
                patch.object(planner, "send_codex_message", return_value='{"orders": []}'),
            ):
                run_turn.run_faction_turn(
                    agent="codex", faction_key=faction, max_steps=1, strategic_review=False, include_faction_lore=False,
                    memory_file=Path(tmp) / "memory.json", execute=True, refresh_state=True, mid_turn=True,
                    preloaded_state_briefing=(state, base, True), turn_preparation={"orders": [_deal("neutral", "military_access")]},
                    prepared_briefing={"early_diplomacy_held_guard": True},
                    preparation_hold=_hold("wrong_actor", state["turn"]),
                )
                submit.assert_not_called()
        prompt = build_emperor_prompt("emperor", {}, {**base, "early_diplomacy": {"attempted": []}}, [])
        self.assertIn('"early_diplomacy":{"attempted":[]}', prompt)

    def test_split_prep_accepts_omitted_type_and_skips_untradable(self):
        board = {
            "our_faction": {"key": "denmark", "at_war_with": []},
            "notable_factions": [
                {"key": "lorraine", "relation": "neutral", "attitude_tier": "neutral", "can_trade": False},
                {"key": "trier", "relation": "neutral", "attitude_tier": "friendly", "can_trade": True},
                {"key": "poland", "relation": "neutral", "attitude_tier": "neutral"},
            ],
        }
        selected, deferred = split_turn.choose_early_deals([
            {"target_faction_key": "lorraine", "actions": ["trade_agreement"]},
            {"target_faction_key": "trier", "actions": ["trade_agreement"]},
            {"target_faction_key": "poland", "actions": ["non_aggression_pact"]},
        ], board, {}, deferred_targets=set(), turn=24)
        self.assertEqual([(o["type"], o["target_faction_key"], o["actions"]) for o in selected], [
            ("propose_deal", "trier", ["trade_agreement"]),
            ("propose_deal", "poland", ["non_aggression_pact"]),
        ])
        self.assertEqual(deferred, [])
        prep_prompt = split_turn.build_preparation_prompt(
            "Act wisely.", {}, {"turn": 24, "our_faction": {"key": "denmark", "regions": []}, "notable_factions": []},
        )
        self.assertIn('"type":"propose_deal"', prep_prompt)
        self.assertIn("can_trade: true", prep_prompt)

    def test_tactical_split_briefing_keeps_only_recommended_builds_and_war_peace_diplomacy(self):
        board = {
            "turn": 24,
            "verified_trade_partners": ["trier"],
            "trade_eligibility_status": "complete",
            "our_faction": {
                "key": "denmark", "treasury": 19000, "at_war_with": ["hansa"],
                "trade_route_limit_reached": False,
                "regions": [
                    {
                        "key": "wittenberg",
                        "repair_options": [{"slot_index": 2, "cost": 300}],
                        "slots": [{"index": 1, "building": "mill"}],
                        "build_options": [
                            {"slot_index": 1, "building_key": "farm_2", "cost": 3000},
                            {"slot_index": 3, "building_key": "garrison_2", "cost": 4500},
                            {"slot_index": 4, "building_key": "church_2", "cost": 7500},
                        ],
                    },
                    {
                        "key": "roskilde",
                        "build_options": [{"slot_index": 2, "building_key": "market_1", "cost": 4500}],
                    },
                ],
                "armies": [],
            },
            "notable_factions": [
                {"key": "hansa", "relation": "at_war", "allies": ["bremen"]},
                {"key": "border_neighbor", "relation": "neutral", "nearby_regions": [{"key": "r1"}], "can_trade": True},
                {"key": "distant_trader", "relation": "neutral", "distance": 200, "can_trade": True},
            ],
        }
        lean = split_turn.build_tactical_split_briefing(board, [
            {"region_key": "wittenberg", "slot_index": 3, "building_key": "garrison_2", "reason": "Stabilize PO"},
            {"region_key": "wittenberg", "slot_index": 9, "building_key": "stale_build", "reason": "Gone"},
        ])
        self.assertEqual([o["building_key"] for o in lean["our_faction"]["regions"][0]["build_options"]], ["garrison_2"])
        self.assertEqual(lean["our_faction"]["regions"][0]["repair_options"], [{"slot_index": 2, "cost": 300}])
        self.assertEqual(lean["our_faction"]["regions"][1]["build_options"], [])
        self.assertEqual([f["key"] for f in lean["notable_factions"]], ["hansa", "border_neighbor"])
        self.assertNotIn("can_trade", lean["notable_factions"][1])
        self.assertNotIn("verified_trade_partners", lean)

        full_prompt = planner.build_turn_prompt("Be bold.", {}, board)
        lean_prompt = planner.build_turn_prompt("Be bold.", {}, lean)
        self.assertLess(len(lean_prompt), len(full_prompt))
        self.assertNotIn('"type":"propose_deal"', lean_prompt)
        self.assertNotIn('"diplomacy_policy"', lean_prompt)
        self.assertIn('"type":"declare_war"', lean_prompt)
        self.assertIn('"type":"offer_peace"', lean_prompt)
        self.assertIn('"type":"dismantle_building"', lean_prompt)
        self.assertIn('"type":"repair_building"', lean_prompt)
        self.assertNotIn("distant_trader", lean_prompt)
        self.assertNotIn("split_tactical_mode", lean_prompt)

    def test_speculative_ap_projection_neutral_radius_and_treasury_validation(self):
        board = {
            "turn": 24,
            "our_faction": {
                "key": "venice", "treasury": 10000, "at_war_with": ["milan"],
                "regions": [
                    {"key": "venice", "under_siege": False, "build_options": [
                        {"slot_index": 4, "building_key": "distillery_2", "cost": 4500},
                    ]},
                    {"key": "besieged_town", "under_siege": True},
                ],
                "armies": [
                    {"cqi": 1304, "stance": "DEFAULT", "movement_remaining_pct": 0, "can_move": False, "x": 10, "y": 10},
                    {"cqi": 1305, "stance": "MUSTER", "movement_remaining_pct": 0, "can_move": False, "x": 12, "y": 12},
                    {"cqi": 1306, "stance": "DEFAULT", "movement_remaining_pct": 0, "can_move": False, "is_besieging": True, "x": 14, "y": 14},
                    {"cqi": 1307, "stance": "DEFAULT", "movement_remaining_pct": 0, "can_move": False, "in_settlement": True, "region": "besieged_town", "x": 16, "y": 16},
                ],
            },
            "notable_factions": [
                {"key": "neutral_mid", "relation": "neutral", "nearby_armies": [{"cqi": 901, "x": 40, "y": 40, "unit_count": 5, "distance": 30.0}]},
                {"key": "neutral_near", "relation": "neutral", "nearby_armies": [{"cqi": 902, "x": 20, "y": 20, "unit_count": 5, "distance": 15.0}]},
            ],
        }
        run_turn._project_speculative_turn_start_ap(board)
        by_cqi = {a["cqi"]: a for a in board["our_faction"]["armies"]}
        self.assertEqual((by_cqi[1304]["can_move"], by_cqi[1304]["movement_remaining_pct"]), (True, 100))
        self.assertFalse(by_cqi[1305]["can_move"])
        self.assertFalse(by_cqi[1306]["can_move"])
        self.assertFalse(by_cqi[1307]["can_move"])

        plan_hold = {"orders": [{"type": "hold", "cqi": 1304}]}
        live_mid_move = deepcopy(board)
        live_mid_move["notable_factions"][0]["nearby_armies"][0]["x"] = 44
        live_mid_move["our_faction"]["treasury"] = 7000  # treasury shift does not invalidate valid hold plan
        self.assertEqual(run_turn.can_fast_validate_speculative_plan(board, live_mid_move, plan_hold), (True, "validated_hit"))

        live_near_move = deepcopy(board)
        live_near_move["notable_factions"][1]["nearby_armies"][0]["x"] = 22
        self.assertEqual(run_turn.can_fast_validate_speculative_plan(board, live_near_move, plan_hold), (False, "enemy_state_changed"))

        # Treasury drop that makes a planned building unaffordable still invalidates via live order validation
        plan_build = {"orders": [{"type": "construct_building", "region_key": "venice", "slot_index": 4, "building_key": "distillery_2"}]}
        live_poor = deepcopy(board)
        live_poor["our_faction"]["treasury"] = 2000
        self.assertEqual(run_turn.can_fast_validate_speculative_plan(board, live_poor, plan_build), (False, "order_validation_changed"))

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
