import unittest
from unittest import mock

from ai_agent.battle_ai import run_ascii
from ai_agent.battle_ai.battle_prompt import FIXED_CELL, BattleView, live_system_prompt, planner_system_prompt
from ai_agent.battle_ai.line_orders import parse
from tests.test_battle_prompt import CLASSES, field_state


class PlannerTests(unittest.TestCase):
    def test_starts_when_half_the_enemies_are_seen_then_every_period_and_once_at_contact(self):
        view = BattleView(1, 2, CLASSES, numbered=True, cell=FIXED_CELL)
        state = field_state()
        prompt = view.prompt(state)
        p = run_ascii.Planner("sonnet", "medium", 40.0, "attacker")
        enemies = [u for r in state["alliances"][1]["armies"] for u in r["units"]]
        half = (len(enemies) + 1) // 2
        for i, u in enumerate(enemies):
            u["seen_by"] = [1] if i < half - 1 else []
        view.prompt(state)
        self.assertFalse(view.half_visible)
        self.assertFalse(p.due(view, 10.0))
        enemies[half - 1]["seen_by"] = [1]
        view.prompt(state)
        self.assertTrue(view.half_visible)
        self.assertTrue(p.due(view, 10.0))
        for u in enemies:
            u["seen_by"] = [1]
        prompt = view.prompt(state)
        self.assertTrue(p.due(view, 10.0))
        fake = {"reply": "PLAN: pin the centre, flank right\nA,B: hold 10,10\nE: charge d's rear", "api_s": 4.0}
        with mock.patch.object(run_ascii, "ask_model", return_value=fake) as ask:
            p.start(view, prompt, 10.0)
            p.thread.join(5)
        system, text = ask.call_args[0][:2]
        self.assertIn("You are the general", system)
        self.assertTrue(text.endswith("Your plan:"))
        self.assertNotIn("Your orders:", text)
        p.replanned_at_contact = False  # the fixture is already in contact: replan right away once
        self.assertTrue(p.due(view, 12.0))
        p.replanned_at_contact = True
        self.assertFalse(p.due(view, 30.0))
        self.assertTrue(p.due(view, 50.0))
        state["alliances"][1]["armies"][0]["units"][1]["routing"] = True  # an enemy unit starts routing
        view.prompt(state)
        self.assertTrue(p.due(view, 31.0))
        p.routing_known = set(view.routing)
        self.assertFalse(p.due(view, 32.0))
        rec = p.take()
        self.assertEqual(rec["asked_tick"], 10.0)
        self.assertIsNone(p.take())

    def test_planner_orders_are_sent_and_shown_to_the_officer(self):
        view = BattleView(1, 2, CLASSES, numbered=True, cell=FIXED_CELL)
        state = field_state()
        view.prompt(state)
        grid = view.grid
        rec = {"reply": "PLAN: pin d with A,B, flank with E\nA,B attack d\nE to 10,10\nZ attack q", "asked_tick": 90.0,
               "grid": (grid[0] - 2 * grid[2], *grid[1:])}  # planned on a map two columns further west
        with mock.patch.object(run_ascii.client, "send_many", side_effect=lambda cmds, **kw: [{"ok": True}] * len(cmds)) as send:
            out = run_ascii.apply_plan(view, rec, state)
        sent = {c[1]: c for c in send.call_args[0][0]}
        self.assertEqual(sent["1.2.1"][:3], ("attack", "1.2.1", "2.1.4"))
        x, z = view.cell_center(8, 10)  # 10,10 on the planner's map = 08,10 on this one
        self.assertEqual(sent["1.2.5"][2:4], (f"{x:.0f}", f"{z:.0f}"))
        self.assertEqual(len(out["bad"]), 1)
        state["tick"] = 105.0
        state["alliances"][1]["armies"][0]["units"][3]["pos"]["z"] += 40  # d walked 40 m away (north) from A
        text = view.prompt(state)
        self.assertIn("GENERAL'S PLAN (made 15s ago):\nPLAN: pin d with A,B, flank with E\n"
                      "Orders given: A,B attack d; E to 08,10", text)
        self.assertRegex(text, r"\nA .*\| order: attack d \(since 9s, d was 32m away, now 68m\)")
        self.assertNotIn("YOUR PLAN", text)

    def test_plan_keeps_officer_orders_given_while_the_general_was_thinking(self):
        view = BattleView(1, 2, CLASSES, numbered=True, cell=FIXED_CELL)
        state = field_state(tick=100.0)
        view.prompt(state)
        with mock.patch.object(run_ascii.client, "send_many", side_effect=lambda cmds, **kw: [{"ok": True}] * len(cmds)):
            view.remember(parse("A to 10,10", view, state)["cmds"], [{"ok": True}], state)
            state["tick"] = 95.0  # the same picture the general was asked with
            view.remember(parse("B to 12,10", view, state)["cmds"], [{"ok": True}], state)
            state["tick"] = 105.0
            out = run_ascii.apply_plan(view, {"reply": "PLAN: x\nA,B attack d", "asked_tick": 95.0, "grid": view.grid}, state)
        self.assertEqual([c[1] for c in out["cmds"]], ["1.2.2"])  # B: same picture, the general wins; A: newer picture
        self.assertEqual(list(out["kept_officer_orders"]), ["A"])
        self.assertIn("ordered by you meanwhile: A", view.general_plan)
        self.assertEqual(view.orders["a1_r2_u1"]["verb"], "move")

    def test_order_prompt_follows_the_plan_and_keeps_the_general_plan(self):
        follow = live_system_prompt("attacker", contact=True, follow_plan=True)
        self.assertIn("the general's orders are already given", follow)
        self.assertIn('reply "wait"', follow)
        self.assertIn("Change an order only where the situation changed", follow)
        self.assertNotIn('"PLAN:', follow)
        self.assertIn("A,B attack c", planner_system_prompt("attacker"))
        view = BattleView(1, 2, CLASSES, numbered=True, cell=FIXED_CELL)
        state = field_state()
        view.prompt(state)
        view.general_plan = "PLAN: hold"
        res = parse("PLAN: something else\nA attack d", view, state)
        view.remember(res["cmds"], [{"ok": True}] * len(res["cmds"]), state, res["plan"])
        self.assertEqual(view.general_plan, "PLAN: hold")
        self.assertIsNone(view.plan)


if __name__ == "__main__":
    unittest.main()
