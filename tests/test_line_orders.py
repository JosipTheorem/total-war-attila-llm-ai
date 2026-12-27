import json
import math
import tempfile
import unittest
from pathlib import Path

from ai_agent.battle_ai.battle_prompt import BattleView
from ai_agent.battle_ai.line_orders import parse
from battle_bridge import client
from tests.test_battle_prompt import CLASSES, field_state


def _view(numbered=False):
    state = field_state()  # raiders b visible, raiders c hidden
    view = BattleView(1, 2, CLASSES, numbered=numbered)
    view.prompt(state)
    return view, state


class LineOrderTests(unittest.TestCase):
    def test_move_directions_keep_group_shape(self):
        view, state = _view()
        res = parse("A,B move N 100\nC run E 50", view, state)
        cmds, bad = res["cmds"], res["bad"]
        self.assertEqual(bad, [])
        self.assertEqual(cmds["1.2.1"], ("move", "1.2.1", "-40", "-100", "1"))  # every move runs
        self.assertEqual(cmds["1.2.2"], ("move", "1.2.2", "0", "-100", "1"))
        self.assertEqual(cmds["1.2.3"], ("move", "1.2.3", "90", "-200", "1"))

    def test_cells_attack_halt_and_first_order_counts(self):
        view, state = _view(numbered=True)
        x, z = view.cell_center(3, 4)
        res = parse("```\nPLAN: pin d, flank with cavalry\nD to 03,04 run\nA,B attack d\nA to 05,05\nE attack c\nZ attack d\n"
                    "D to 99,01\nhold the line\nwait\n```", view, state)
        cmds, bad = res["cmds"], res["bad"]
        self.assertEqual(res["plan"], "pin d, flank with cavalry")
        self.assertEqual(cmds["1.2.4"], ("move", "1.2.4", f"{x:.0f}", f"{z:.0f}", "1"))
        self.assertEqual(cmds["1.2.1"], ("attack", "1.2.1", "2.1.4", "1"))  # attack then move: the first counts
        self.assertEqual(cmds["1.2.2"], ("attack", "1.2.2", "2.1.4", "1"))
        self.assertNotIn("1.2.5", cmds)
        self.assertTrue(any("A already ordered, kept the first" in b for b in bad))
        self.assertTrue(any("'D to 99,01' (D already ordered" in b for b in bad))
        bad = [b for b in bad if "already ordered" not in b]
        self.assertEqual(len(bad), 3)
        self.assertTrue(any("c is not a visible enemy" in b for b in bad))
        self.assertTrue(any("no unit of yours called Z" in b for b in bad))
        self.assertTrue(any("not an order" in b for b in bad))
        off = parse("F to 99,01", view, state)["bad"]
        self.assertEqual(off, ["'F to 99,01' (cell 99,01 is not on the map)"])

    def test_all_and_ally_are_not_commandable(self):
        view, state = _view()
        res = parse("all move N 10\n1 move N 10", view, state)
        cmds, bad = res["cmds"], res["bad"]
        self.assertEqual(sorted(cmds), [f"1.2.{i}" for i in range(1, 7)])
        self.assertEqual(len(bad), 1)

    def test_repeated_orders_are_not_resent_and_routing_units_refuse(self):
        view, state = _view(numbered=True)
        first = parse("A attack d\nB to 10,10\nC to 12,12\nD walk N 50\nE hold position\nF halt", view, state)
        self.assertEqual(sorted(first["cmds"]), ["1.2.1", "1.2.2", "1.2.3", "1.2.4"])
        self.assertEqual(sum("not an order" in b for b in first["bad"]), 2)  # halt/hold are not orders
        self.assertEqual(first["cmds"]["1.2.4"][-1], "1")  # walk is ignored: every move runs
        view.remember(first["cmds"], [{"ok": True}] * len(first["cmds"]), state, first["plan"])
        again = parse("A attack d\nB to 10,10\nC to 12,12\nB attack e", view, state)
        self.assertEqual(again["cmds"], {})  # all three repeat the current order; B's second order is refused
        self.assertEqual(again["unchanged"], 3)
        self.assertTrue(any("B already ordered" in b for b in again["bad"]))
        changed = parse("A attack e\nB to 10,10 run", view, state)
        self.assertEqual(sorted(changed["cmds"]), ["1.2.1"])  # new target; "run" changes nothing
        state["alliances"][0]["armies"][1]["units"][2]["routing"] = True  # C routs
        rout = parse("C attack d\nall attack d", view, state)
        self.assertTrue(any("C routing, cannot take orders" in b for b in rout["bad"]))
        self.assertNotIn("1.2.3", rout["cmds"])
        self.assertEqual(len(rout["bad"]), 1)  # "all" skips the routing unit silently

    def test_prompt_shows_current_orders_and_plan(self):
        from ai_agent.battle_ai.battle_prompt import FIXED_CELL

        state = field_state()
        view = BattleView(1, 2, CLASSES, numbered=True, cell=FIXED_CELL)
        view.prompt(state)
        res = parse("PLAN: hold and shoot\nA attack d\nD to 20,12", view, state)
        view.remember(res["cmds"], [{"ok": True}] * len(res["cmds"]), state, res["plan"])
        text = view.prompt(state)
        self.assertIn("YOUR PLAN: hold and shoot", text)
        self.assertRegex(text, r"\nA .*\| order: attack d")
        self.assertRegex(text, r"\nD .*\| order: to 20,12, \d+m to go")
        self.assertRegex(text, r"\nE .*\| order: none")
        self.assertIn("the field is columns 00-39, rows 00-23; only the part with units is drawn", text)
        self.assertRegex(text, r"\n1 +palatina guards .*\(off map, \d+m SW of your army\)")  # parked general

    def test_drawn_formation_places_letters_and_is_not_resent(self):
        view, state = _view(numbered=True)
        draw = "form 10,10 {} gap 30\nC . A\n B\nD attack d"
        first = parse(draw.format("N"), view, state)
        self.assertEqual(first["bad"], [])
        cx, cz = view.cell_center(10, 10)
        at = {u: (float(first["cmds"][u][2]) - cx, float(first["cmds"][u][3]) - cz) for u in ("1.2.1", "1.2.2", "1.2.3")}
        self.assertEqual(at, {"1.2.3": (-30, 0), "1.2.1": (30, 0), "1.2.2": (0, -30)})  # short row centred, behind
        self.assertEqual(first["cmds"]["1.2.4"][0], "attack")  # the line after the drawing is a normal order
        south = parse(draw.format("S"), view, state)["cmds"]
        self.assertEqual(float(south["1.2.3"][2]) - cx, 30)  # facing south, left is east
        self.assertEqual(float(south["1.2.2"][3]) - cz, 30)
        view.remember(first["cmds"], [{"ok": True}] * len(first["cmds"]), state, None)
        self.assertEqual(parse(draw.format("N"), view, state)["unchanged"], 4)

    def test_standing_formation_is_shown_with_its_true_gap(self):
        view, state = _view(numbered=True)
        res = parse("form 10,10 N gap 24\nA B C", view, state)
        view.remember(res["cmds"], [{"ok": True}] * 3, state, None, res["forms"])
        self.assertRegex(view.prompt(state), r"YOUR FORMATION, neighbours 24 m apart .*\nA B C\n")
        c = view.orders["a1_r2_u3"]  # turning in place keeps the spot, another place gives it up
        view.orders["a1_r2_u3"] = {**c, "face": 90.0}
        self.assertIn("\nA B C\n", view.prompt(state))
        view.remember({"1.2.3": ("move", "1.2.3", "400", "400", "1")}, [{"ok": True}], state)
        self.assertIn("\nA B .\n", view.prompt(state))

    def test_to_cell_may_carry_a_facing(self):
        view, state = _view(numbered=True)
        for text in ("A to 10,10 facing E", "A to 10,10 face E"):
            cmd = parse(text, view, state)["cmds"]["1.2.1"]
            self.assertEqual((cmd[0], cmd[4]), ("place", "90"))

    def test_drawing_skips_letters_that_cannot_take_part(self):
        view, state = _view(numbered=True)
        res = parse("A to 10,10\nform N\n```\nA B Z\nB C\n```", view, state)
        self.assertEqual(sorted(res["cmds"]), ["1.2.1", "1.2.2", "1.2.3"])
        self.assertEqual(res["cmds"]["1.2.1"][0], "move")
        self.assertIn("A already ordered, Z no such unit, B drawn twice; the rest done", res["bad"][0])
        x = [float(res["cmds"][u][2]) for u in ("1.2.2", "1.2.3")]
        self.assertAlmostEqual(sum(x) / 2, sum(u["pos"]["x"] for u in state["alliances"][0]["armies"][1]["units"][1:3]) / 2,
                               delta=1)  # without a cell: around their own centre
        for wrong in ("form 10,10 N", "form 99,99 N\nA B", "form 10,10 N\nA attack d"):
            self.assertEqual(len(parse(wrong, view, state)["bad"]), 1, wrong)

    def _with_abilities(self):
        base = {"recharge": -1.0, "uses": -1, "first": 0.0, "static": False, "enemies": False, "range": 0.0, "itself": False,
                "text": "T.", "active": -1.0, "form": None, "toggle": False}
        cat = {"p": {**base, "name": "pike wall", "form": "pike_phalanx_formation", "toggle": True},
               "s": {**base, "name": "square", "form": "x", "toggle": True, "static": True},
               "f": {**base, "name": "frenzy", "active": 30.0, "recharge": 210.0},
               "w": {**base, "name": "war cry", "active": 10.0, "recharge": 0.0, "uses": 1, "enemies": True, "range": 9999.0}}
        view, state = _view(numbered=True)
        for u, has in (("u1", ["p", "s", "f"]), ("u2", ["w"])):
            view.abilities.cat = cat
            view.abilities.set_unit(f"a1_r2_{u}", has)
        return view, state

    def _do(self, view, state, reply, ok=True):
        res = parse(reply, view, state)
        view.remember(res["cmds"], [{"ok": ok}] * len(res["cmds"]), state)
        return res

    def test_formations_are_tracked_toggles_beside_the_other_order(self):
        view, state = self._with_abilities()
        self.assertIn("pike wall on, square off, frenzy ready", view.prompt(state))  # pikes start in the wall
        self.assertEqual(parse("A pikewall on", view, state)["cmds"], {})  # sending the toggle would end it
        res = self._do(view, state, "A pike wall off\nA face E")
        self.assertEqual([c[0] for c in res["cmds"].values()], ["ability", "place"])
        self.assertIn("pike wall off, square off", view.prompt(state))
        self.assertEqual(len(parse("D pike wall on", view, state)["bad"]), 1)  # does not have it
        self.assertEqual(parse("A,B hold the line", view, state)["bad"], ["'A,B hold the line' (not an order)"])
        self.assertEqual([c[0] for c in parse("A to 10,10\nA square on", view, state)["cmds"].values()], ["move"])
        self._do(view, state, "A square on")
        self.assertIn("pike wall off, square on", view.prompt(state))
        res = self._do(view, state, "A to 10,10")  # static: left first, by itself
        self.assertEqual(list(res["cmds"].values())[0], ("ability", "1.2.1", "s"))
        self.assertIsNone(view.abilities.formation["a1_r2_u1"])

    def test_ability_names_ignore_accents_and_punctuation(self):
        from ai_agent.battle_ai.abilities import plain

        self.assertEqual(plain("Nazgûl Screech!"), plain("nazgul  screech"))

    def test_timed_abilities_recharge_run_out_and_leave_the_prompt(self):
        view, state = self._with_abilities()
        view.prompt(state)
        self.assertIn("frenzy: 30s, again after 210s", view.ability_lines())
        res = self._do(view, state, "all use frenzy\nB use war cry")
        self.assertEqual((len(res["cmds"]), res["bad"]), (2, []))
        text = view.prompt(state)
        self.assertIn("frenzy active 30s more", text)
        self.assertNotIn("war cry", text)  # once per battle
        self.assertNotIn("frenzy", view.ability_lines())
        self.assertIn("ready in 210s", parse("A use frenzy", view, state)["bad"][0])
        state["tick"] = (state.get("tick") or 0) + 211
        view.prompt(state)
        for _ in range(2):  # the game keeps refusing: stop offering it
            self._do(view, state, "A use frenzy", ok=False)
        self.assertNotIn("frenzy", view.prompt(state))

    def test_formation_runs_and_units_wait_until_in_place(self):
        from ai_agent.battle_ai.battle_prompt import FIXED_CELL

        state = field_state()
        d = state["alliances"][1]["armies"][0]["units"][3]
        d["pos"]["z"] += 60  # out of melee range of A and B
        view = BattleView(1, 2, CLASSES, numbered=True, cell=FIXED_CELL)
        view.prompt(state)
        res = parse("form 10,10 N\nA B", view, state)
        self.assertTrue(all(c[-1] == "1" for c in res["cmds"].values()))
        view.remember(res["cmds"], [{"ok": True}] * len(res["cmds"]), state, None, res["forms"])
        text = view.prompt(state)
        self.assertRegex(text, r"\nA .*\| order: forming, to \d\d,10 facing N, \d+m to go")
        busy = parse("A attack d\nall move N 50", view, state)
        self.assertTrue(any("A still forming" in b for b in busy["bad"]))
        self.assertNotIn("1.2.1", busy["cmds"])
        self.assertNotIn("1.2.2", busy["cmds"])  # "all" skips forming units silently
        self.assertIn("1.2.3", busy["cmds"])
        a, b = state["alliances"][0]["armies"][1]["units"][:2]
        o = view.orders[view.key(a)]
        a["pos"] = {"x": o["x"], "y": 0, "z": o["z"]}  # A arrives first: free, B still forming
        view.prompt(state)
        self.assertEqual(view.forming(), {view.key(b)})
        o = view.orders[view.key(b)]
        b["pos"] = {"x": o["x"], "y": 0, "z": o["z"]}
        view.prompt(state)
        self.assertEqual(view.forming(), set())
        self.assertIn("1.2.1", parse("A attack d", view, state)["cmds"])

    def test_enemy_in_melee_range_frees_a_forming_unit(self):
        from ai_agent.battle_ai.battle_prompt import FIXED_CELL

        state = field_state()
        d = state["alliances"][1]["armies"][0]["units"][3]
        d["pos"]["z"] += 60
        view = BattleView(1, 2, CLASSES, numbered=True, cell=FIXED_CELL)
        view.prompt(state)
        res = parse("form 10,10 N\nA B", view, state)
        view.remember(res["cmds"], [{"ok": True}] * len(res["cmds"]), state, None, res["forms"])
        view.prompt(state)
        a, b = state["alliances"][0]["armies"][1]["units"][:2]
        self.assertEqual(view.forming(), {view.key(a), view.key(b)})
        d["pos"] = {"x": a["pos"]["x"] - 10, "y": 0, "z": a["pos"]["z"]}  # d reaches A (B is 50 m from it)
        view.prompt(state)
        self.assertEqual(view.forming(), {view.key(b)})
        self.assertIn("1.2.1", parse("A attack d", view, state)["cmds"])

    def test_charge_is_its_own_order(self):
        view, state = _view(numbered=True)
        view.remember(parse("D attack d", view, state)["cmds"], [{"ok": True}], state)
        res = parse("D charge d", view, state)
        self.assertEqual(res["cmds"], {"1.2.4": ("charge", "1.2.4", "2.1.4", "1")})  # not a repeat of attack d
        view.remember(res["cmds"], [{"ok": True}], state)
        self.assertEqual(parse("D charge d", view, state)["unchanged"], 1)
        self.assertEqual(parse("D attack d", view, state)["cmds"]["1.2.4"][0], "attack")  # back to shooting
        d = state["alliances"][0]["armies"][1]["units"][3]
        self.assertIn("order: charge d", view.order_text(d))

    def test_attack_via_goes_around_first(self):
        view, state = _view(numbered=True)
        x, z = view.cell_center(3, 4)
        res = parse("A attack d via 03,04\nB charge d via 03,04\nC attack d via 99,04", view, state)
        self.assertEqual(res["cmds"]["1.2.1"], ("attack_via", "1.2.1", "2.1.4", f"{x:.0f}", f"{z:.0f}", "1", "0"))
        self.assertEqual(res["cmds"]["1.2.2"][-1], "1")
        self.assertTrue(any("cell 99,04 is not on the map" in b for b in res["bad"]))
        view.remember(res["cmds"], [{"ok": True}] * 2, state)
        a = state["alliances"][0]["armies"][1]["units"][0]
        a["via"] = True  # game readback: on the first leg
        self.assertRegex(view.order_text(a), r"order: attack d via 03,04 \(\d+m to that point, since")
        self.assertEqual(parse("A attack d via 03,04", view, state)["unchanged"], 1)
        self.assertIn("1.2.1", parse("A attack d", view, state)["cmds"])  # go straight at it now
        a["via"] = False  # second leg: already attacking
        self.assertEqual(parse("A attack d", view, state)["unchanged"], 1)
        self.assertEqual(parse("A attack d via 03,04", view, state)["unchanged"], 1)

    def test_face_turns_units_where_they_stand(self):
        view, state = _view(numbered=True)
        res = parse("A,B face E", view, state)
        a = state["alliances"][0]["armies"][1]["units"][0]
        self.assertEqual(res["cmds"]["1.2.1"], ("place", "1.2.1", f"{a['pos']['x']:.0f}", f"{a['pos']['z']:.0f}", "90", ".", "1"))
        view.remember(res["cmds"], [{"ok": True}] * 2, state, None)
        self.assertEqual(parse("A,B face E", view, state)["unchanged"], 2)
        self.assertEqual(len(parse("A face S", view, state)["cmds"]), 1)

    def test_send_many_queues_all_lines_in_one_write(self):
        with tempfile.TemporaryDirectory() as d:
            rt = Path(d)
            res = client.send_many([("halt", "1.1.1"), ("move", "1.1.2", "10", "-20", "1")], runtime_dir=rt, wait_s=0.3)
            lines = (rt / "command.txt").read_text().splitlines()
            self.assertEqual([l.split()[1:] for l in lines], [["halt", "1.1.1"], ["move", "1.1.2", "10", "-20", "1"]])
            self.assertEqual([r["ok"] for r in res], [False, False])  # no bridge: timeouts
            (rt / "results.txt").write_text("".join(json.dumps({"id": l.split()[0], "ok": True}) + "\n" for l in lines))
            self.assertEqual(client.send_many([], runtime_dir=rt), [])


if __name__ == "__main__":
    unittest.main()
