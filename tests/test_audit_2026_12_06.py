"""Tests for the 6 Dec 2026 audit changes: city exposure signal, automatic paid-peace fallback, deal-only
follow-up skip. (Watcher/End Turn pending-battle tests live in test_faction_ai.py / test_game_controler.py.)"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ai_agent.faction_ai import briefing as br  # noqa: E402
from ai_agent.faction_ai import config as cfg  # noqa: E402
from ai_agent.faction_ai import memory as mem  # noqa: E402
from ai_agent.faction_ai import planner as pl  # noqa: E402
from ai_agent.faction_ai import run_turn as rt  # noqa: E402


def _city(gar=20):
    return [{"key": "venice", "x": 330, "y": 446, "garrison_unit_count": gar}]


def _holder():
    return [{"cqi": 727, "x": 330, "y": 446, "unit_count": 20, "region_key": "venice", "in_settlement": True}]


class CityExposureTests(unittest.TestCase):
    def test_flags_city_held_only_by_field_army_and_names_the_army(self) -> None:
        regs, arms = _city(), _holder()
        enemies = [{"cqi": 1, "name": "Leone", "x": 355, "y": 446, "unit_count": 20},
                   {"cqi": 2, "name": "Lazzaro", "x": 356, "y": 449, "unit_count": 6}]
        br._annotate_city_exposure(regs, arms, enemies, {"venice": {"unit_count": 20}}, {"venice": {}})
        exp = regs[0]["exposure_1t"]
        self.assertEqual(exp["enemy_units"], 26)
        self.assertEqual(exp["held_by"], [727])
        self.assertEqual(arms[0]["holds_city"]["region_key"], "venice")

    def test_no_flag_when_garrison_alone_can_hold_or_enemy_out_of_reach(self) -> None:
        for enemies in ([{"cqi": 1, "x": 350, "y": 446, "unit_count": 8}],     # small raider
                        [{"cqi": 1, "x": 380, "y": 446, "unit_count": 26}]):   # beyond one turn
            regs, arms = _city(), _holder()
            br._annotate_city_exposure(regs, arms, enemies, {"venice": {"unit_count": 20}}, {"venice": {}})
            self.assertNotIn("exposure_1t", regs[0])
            self.assertNotIn("holds_city", arms[0])

    def test_rule_text_only_appears_when_a_city_is_exposed_and_is_not_an_order(self) -> None:
        brief = {"turn": 3, "our_faction": {"key": "f", "regions": [{"key": "venice"}], "armies": []}}
        self.assertNotIn("City exposure", pl.build_turn_prompt("p", {}, brief))
        brief["our_faction"]["regions"][0]["exposure_1t"] = {"enemy_units": 26, "garrison_units": 20, "held_by": [727]}
        text = pl.build_turn_prompt("p", {}, brief)
        self.assertIn("City exposure", text)
        self.assertIn("information, not an order", text)
        self.assertIn("attacking the threatening army itself", text)


def _deal(target, actions=("peace",), gold=0, rejected=True):
    return {"target": target, "actions": list(actions), "offer_gold": gold, "demand_gold": 0,
            "accepted": not rejected, "rejected_by_target": rejected, "unavailable": False}


class AutoPeaceFallbackTests(unittest.TestCase):
    def _orders(self, deals, treasury=5000, memory=None, valid=(), tried=None):
        acks = [{"after": {"faction": {"treasury": treasury}}}]
        return rt._auto_peace_fallback_orders(deals, acks, list(valid), {"our_faction": {"treasury": treasury}},
                                              memory or {}, 10, tried if tried is not None else set())

    def test_refused_free_peace_gets_one_paid_offer(self) -> None:
        orders = self._orders([_deal("mk_fact_verona")])
        self.assertEqual(len(orders), 1)
        o = orders[0]
        self.assertEqual((o["target_faction_key"], o["actions"], o["offer_gold"]),
                         ("mk_fact_verona", ["peace", "payments"], cfg.AUTO_PEACE_FALLBACK_GOLD))
        self.assertTrue(o["auto_fallback"])

    def test_guards(self) -> None:
        self.assertEqual(self._orders([_deal("a")], treasury=1200), [])                       # reserve
        self.assertEqual(self._orders([_deal("a", gold=500)]), [])                            # model already paid
        self.assertEqual(self._orders([_deal("a", actions=("non_aggression_pact",))]), [])    # not peace
        self.assertEqual(self._orders([_deal("a", rejected=False)]), [])                      # accepted
        paid = [{"type": "propose_deal", "target_faction_key": "a", "offer_gold": 800}]
        self.assertEqual(self._orders([_deal("a")], valid=paid), [])                          # paid this turn
        recent = {"declined_deals": {"a:peace,payments": {"last_turn": 9, "max_gold": 1000, "fails": 1}}}
        self.assertEqual(self._orders([_deal("a")], memory=recent), [])                       # cooldown
        for key in ("a:payments,peace", "a:peace"):                                       # any action order
            other = {"declined_deals": {key: {"last_turn": 9, "max_gold": 2000, "fails": 1}}}
            self.assertEqual(self._orders([_deal("a")], memory=other), [], key)
        earlier_step = [{"type": "propose_deal", "target_faction_key": "a", "actions": ["peace", "payments"], "offer_gold": 1500}]
        self.assertEqual(self._orders([_deal("a")], valid=earlier_step), [])                  # paid in an earlier step
        tried = {"a"}
        self.assertEqual(self._orders([_deal("a")], tried=tried), [])                         # once per turn
        many = self._orders([_deal(t) for t in ("a", "b", "c", "d")], treasury=20000)
        self.assertEqual(len(many), cfg.AUTO_PEACE_FALLBACK_MAX_PER_TURN)

    def test_refused_automatic_offer_is_explicit_in_memory(self) -> None:
        outcome = {**_deal("mk_fact_verona", actions=("peace", "payments"), gold=1000), "auto_fallback": True}
        updated = mem.apply_memory_update({}, {}, turn=12, deal_outcomes=[outcome])
        rec = updated["declined_deals"]["mk_fact_verona:peace,payments"]
        self.assertEqual(rec["max_gold"], 1000)
        self.assertIn("automatic 1000-gold peace offer", rec["note"])
        self.assertIn("declined_deals", mem.memory_for_prompt(updated))

    def test_collect_deal_outcomes_marks_auto_fallback(self) -> None:
        valid = [{"type": "propose_deal", "target_faction_key": "a", "actions": ["peace", "payments"],
                  "offer_gold": 1000, "demand_gold": 0, "auto_fallback": True}]
        acks = [{"status": "executed", "actions": [{"type": "propose_deal", "ok": False,
                                                     "message": "ai_evaluated outcome=2 accepted=false actions=peace,payments"}]}]
        out = rt._collect_deal_outcomes(acks, valid)
        self.assertTrue(out[0]["rejected_by_target"])
        self.assertTrue(out[0]["auto_fallback"])


class DealOnlyFollowupTests(unittest.TestCase):
    def _assess(self, deal_outcomes, rejected=()):
        old = {"our_faction": {"armies": [], "regions": []}, "notable_factions": []}
        return rt._assess_step_and_build_delta(
            prev_briefing=old, next_briefing=old, step_valid=[], step_rejected=list(rejected), step_acks=[],
            step_imm=[], succeeded_builds=[], failed_builds=[], failed_repairs=[], deal_outcomes=deal_outcomes,
            retry_failed_builds=True, live_refreshed=True,
        )

    def test_deal_only_trigger_is_skipped_by_default(self) -> None:
        triggers, _ = self._assess([_deal("a")])
        self.assertEqual(triggers, [])

    def test_deal_trigger_kept_when_switched_off(self) -> None:
        with mock.patch.object(cfg, "SKIP_DEAL_ONLY_FOLLOWUP", False):
            triggers, _ = self._assess([_deal("a")])
        self.assertEqual(triggers, ["deal_followup"])


if __name__ == "__main__":
    unittest.main()
