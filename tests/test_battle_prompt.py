import unittest

from ai_agent.battle_ai.battle_prompt import SYSTEM_PROMPT, MAX_COLS, MAX_ROWS, BattleView, direction, role, short_name

CLASSES = {
    "att_rom_palatina_guards": "melee_inf_roman", "att_rom_legio_comitatenses": "melee_inf_roman",
    "att_rom_western_auxilia_palatina": "spear_inf", "att_rom_ballistarii": "missile_inf",
    "att_rom_scout_equites": "missile_cav", "att_ger_vandal_warlord": "cav_melee",
    "att_ger_vandal_raiders": "cav_melee", "att_ger_vandal_berserkers": "melee_inf_barb",
    "att_ger_light_moorish_cavalry": "missile_cav", "att_rom_sagittarii": "missile_inf",
}


def unit(uid, utype, x, z, men=160, start=160, bearing=0.0, seen=True, **kw):
    a = int(uid.split(".")[0])
    return {"id": uid, "name": "a%s_r%s_u%s" % tuple(uid.split(".")), "type": utype,
            "pos": {"x": x, "y": 10.0, "z": z}, "men": men, "men_start": start, "bearing": bearing,
            "seen_by": [2 if a == 1 else 1] if seen else [], "idle": True, "moving": False, **kw}


def field_state(tick=96.0, raiders_visible=True):
    """Versus spec layout (versus_ally_vs_enemy.json) mid-battle: the WRE army 1.2 holds a line,
    the Vandals close in; the player general 1.1.1 waits in a corner."""
    return {
        "tick": tick, "phase": "Deployed",
        "alliances": [
            {"index": 1, "armies": [
                {"index": 1, "units": [unit("1.1.1", "att_rom_palatina_guards", -420, -540, bearing=45)]},
                {"index": 2, "units": [
                    unit("1.2.1", "att_rom_legio_comitatenses", -40, -200, ammo=320, idle=False),
                    unit("1.2.2", "att_rom_legio_comitatenses", 0, -200, men=141, ammo=320, idle=False),
                    unit("1.2.3", "att_rom_western_auxilia_palatina", 40, -200, men=158),
                    unit("1.2.4", "att_rom_ballistarii", 0, -250, ammo=410, range=150.0, idle=False),
                    unit("1.2.5", "att_rom_scout_equites", -150, -180, men=48, start=60, bearing=315,
                         moving=True, idle=False, ammo=300),
                    unit("1.2.6", "att_rom_scout_equites", 160, -170, men=60, start=60, bearing=45, ammo=300),
                ]},
            ]},
            {"index": 2, "armies": [{"index": 1, "units": [
                unit("2.1.1", "att_ger_vandal_warlord", 0, 40, men=60, start=60, bearing=180),
                unit("2.1.2", "att_ger_vandal_raiders", -260, -80, men=55, start=80, bearing=135, moving=True,
                     idle=False, seen=raiders_visible),
                unit("2.1.3", "att_ger_vandal_raiders", 220, 30, men=80, start=80, bearing=200, seen=False),
                unit("2.1.4", "att_ger_vandal_berserkers", -20, -175, men=112, bearing=180, idle=False, ammo=40),
                unit("2.1.5", "att_ger_vandal_berserkers", 30, -120, men=150, bearing=180, moving=True, idle=False),
                unit("2.1.6", "att_ger_light_moorish_cavalry", 140, -60, men=70, start=80, bearing=210,
                     moving=True, idle=False, ammo=200),
            ]}]},
        ],
    }


class PromptTests(unittest.TestCase):
    def test_field_battle_prompt(self):
        view = BattleView(1, 2, CLASSES)
        text = view.prompt(field_state())
        self.assertIn("YOUR UNITS", text)
        self.assertIn("ALLIED UNITS", text)
        self.assertIn("1 cell = ", text)
        # own army 1.2 = A..F, player general 1.1.1 = ally "1", enemies a..f in roster order
        self.assertEqual(view.ids["A"], "1.2.1")
        self.assertEqual(view.ids["1"], "1.1.1")
        self.assertEqual(view.ids["d"], "2.1.4")
        # hidden enemy never seen: not on the map, counted only
        self.assertIn("1 enemy units never seen yet", text)
        self.assertNotIn("\nc ", text)
        # roles from class, not from ammo: javelin legionaries are melee, berserkers too
        self.assertRegex(text, r"A +legio comitatenses +melee inf")
        self.assertRegex(text, r"d +vandal berserkers +melee inf")
        self.assertRegex(text, r"D +ballistarii +missile .* ammo 410 range 150m")
        self.assertNotRegex(text, r"A .*ammo")
        # B is in contact with berserkers d (~32 m)
        self.assertRegex(text, r"B .*fighting .*nearest enemy d 32m NW")
        self.assertLess(len(text) + len(SYSTEM_PROMPT), 6000)
        # the parked player general is far outside the fight: listed, not drawn (not clamped to the edge)
        body = "".join(l for l in text.splitlines() if l.startswith("|"))
        self.assertNotIn("1", body)
        self.assertRegex(text, r"\n1 +palatina guards")

    def test_last_seen_and_stable_labels(self):
        view = BattleView(1, 2, CLASSES)
        view.prompt(field_state(tick=90))
        later = field_state(tick=99, raiders_visible=False)
        # unit 1.2.1 died and left: ids shift down, labels must follow the unit, not the slot
        own = later["alliances"][0]["armies"][1]["units"]
        del own[0]
        for i, u in enumerate(own, 1):
            u["id"] = f"1.2.{i}"
        text = view.prompt(later)
        self.assertEqual(view.ids["B"], "1.2.1")
        self.assertNotIn("A", view.ids)
        self.assertRegex(text, r"b vandal raiders last seen 9s ago \d+m (W|NW|SW) of your army")

    def test_map_is_bounded_and_every_unit_drawn(self):
        st = field_state()
        units = st["alliances"][1]["armies"][0]["units"]
        units.append(unit("2.1.7", "att_ger_vandal_raiders", 900, 900))  # far corner widens the map
        view = BattleView(1, 2, CLASSES)
        text = view.prompt(st)
        grid = [l for l in text.splitlines() if l.startswith("|")]
        self.assertLessEqual(len(grid), MAX_ROWS)
        self.assertLessEqual(max(len(l) for l in grid), MAX_COLS * 2 + 2)
        body = "".join(grid)
        for lab in "ABCDEFabdefg":
            self.assertIn(lab, body)


    def test_crowded_units_shift_to_a_neighbour_cell(self):
        st = field_state()
        for u in st["alliances"][0]["armies"][1]["units"]:
            u["pos"] = {"x": 0.0, "y": 0, "z": -200.0}  # all six in one spot
        text = BattleView(1, 2, CLASSES).prompt(st)
        body = "".join(l for l in text.splitlines() if l.startswith("|"))
        for lab in "ABCDEF":
            self.assertIn(lab, body)

    def test_enemy_view_of_the_same_battle(self):
        text = BattleView(2, None, CLASSES).prompt(field_state())
        self.assertRegex(text, r"\nA +vandal warlord +cavalry")
        self.assertIn("ENEMY UNITS (visible)", text)
        self.assertNotIn("ALLIED", text)

    def test_generals_are_marked_from_the_battle_xml(self):
        from ai_agent.battle_ai.run_ascii import generals_in_xml

        xml = ('<unit script_name="a1_r1_u1"><unit_type>x</unit_type><general><name>1</name></general></unit>'
               '<unit script_name="a1_r1_u2"><unit_type>y</unit_type></unit>')
        self.assertEqual(generals_in_xml(xml), {"a1_r1_u1"})
        state = field_state()
        key = BattleView.key(state["alliances"][0]["armies"][1]["units"][0])
        text = BattleView(1, 2, CLASSES, generals={key}).prompt(state)
        self.assertRegex(text, r"\nA  legio comitatenses \(GENERAL\)")

    def test_attacker_waits_line_is_dropped_after_first_contact(self):
        from ai_agent.battle_ai.battle_prompt import live_system_prompt

        self.assertIn("nothing happens until you attack", live_system_prompt("attacker"))
        self.assertNotIn("nothing happens until you attack", live_system_prompt("attacker", contact=True))
        self.assertNotIn("nothing happens until you attack", live_system_prompt("defender"))
        self.assertIn("The attacker comes to you", live_system_prompt("defender"))
        self.assertNotIn("The attacker comes to you", live_system_prompt("defender", contact=True))
        view = BattleView(1, 2, CLASSES)
        view.prompt(field_state())  # the fixture has units in melee
        self.assertTrue(view.contact)

    def test_rows_show_cell_and_20s_losses_and_kills(self):
        from ai_agent.battle_ai.battle_prompt import FIXED_CELL

        state = field_state()
        view = BattleView(1, 2, CLASSES, numbered=True, cell=FIXED_CELL)
        view.prompt(state)
        a = state["alliances"][0]["armies"][1]["units"][0]
        a["men"], a["kills"] = a["men"] - 24, 3
        state["tick"] = 116.0
        text = view.prompt(state)
        col, row = view.cell_of(a["pos"]["x"], a["pos"]["z"])
        self.assertRegex(text, rf"\nA  legio comitatenses .* at {col:02d},{row:02d} .*\(-24 men, \+3 kills in 20s\)")
        self.assertNotRegex(text, r"\nB  .*kills in \d")  # nothing changed for B

    def test_routing_units_do_not_move_the_map_and_plan_cells_follow_the_ground(self):
        from ai_agent.battle_ai.battle_prompt import FIXED_CELL

        state = field_state()
        view = BattleView(1, 2, CLASSES, numbered=True, cell=FIXED_CELL)
        view.prompt(state)
        grid = view.grid
        h = state["alliances"][0]["armies"][1]["units"][5]
        h["routing"], h["pos"] = True, {"x": 2000, "y": 0, "z": 0}  # flees far east
        view.prompt(state)
        self.assertEqual(view.grid, grid)
        x, z = view.cell_center(10, 10)
        view.general_plan, view.general_plan_grid = "A: hold 10,10, then 99,99", grid
        view.grid = (grid[0] - 2 * grid[2], *grid[1:])  # the map moved two columns west
        text = view._header(state, {"own": [], "ally": [], "enemy": [], "hidden": []})
        self.assertIn("A: hold 12,10, then 99,99", text)

    def test_no_enemy_visible_says_where_it_deployed(self):
        state = field_state()
        for r in state["alliances"][1]["armies"]:
            for u in r["units"]:
                u["seen_by"] = []
        text = BattleView(1, 2, CLASSES).prompt(state)
        self.assertRegex(text, r"ENEMY UNITS: none visible\. Enemy army deployed about \d+ m (N|NE|E|SE|S|SW|W|NW) of your army\.")

    def test_live_system_prompt_states_goal_and_role(self):
        from ai_agent.battle_ai.battle_prompt import live_system_prompt

        att, dfn = live_system_prompt("attacker"), live_system_prompt("defender")
        self.assertIn("GOAL: kill or rout the enemy army. You are the attacker in this battle, the enemy is the defender.", att)
        self.assertIn("GOAL: kill or rout the enemy army. You are the defender in this battle, the enemy is the attacker.", dfn)
        self.assertNotIn("halt", att)

    def test_own_units_show_their_total_kills(self):
        st = field_state()
        st["alliances"][0]["armies"][1]["units"][0]["kills"] = 118
        st["alliances"][1]["armies"][0]["units"][0]["kills"] = 77
        text = BattleView(1, 2, CLASSES, numbered=True).prompt(st)
        self.assertRegex(text, r"\nA  legio comitatenses .*/160 +118 kills in total")
        self.assertNotIn("77 kills", text)

    def test_orders_are_shown_only_when_usable(self):
        from ai_agent.battle_ai.battle_prompt import live_system_prompt

        view, st = BattleView(1, 2, CLASSES, numbered=True), field_state()
        text = view.prompt(st)
        view.general_plan, view.contact = "PLAN: hold", False
        self.assertIn("form 12,05 N", live_system_prompt("defender", show=view.show()))
        view.contact = True
        officer = live_system_prompt("defender", show=view.show())
        self.assertNotIn("form 12,05", officer)
        self.assertNotIn("pikes", officer)
        self.assertIn("form", view.show(general=True))
        view.visible = []
        self.assertNotIn("attack c", live_system_prompt("defender", show=view.show()))
        self.assertNotIn("ROUTING, take no orders", text)
        st["alliances"][0]["armies"][1]["units"][0]["routing"] = True
        self.assertRegex(view.prompt(st), r"ROUTING, take no orders: A legio comitatenses \d+ men")

    def test_live_map_fits_both_armies_and_stays_put(self):
        from ai_agent.battle_ai.battle_prompt import FIXED_CELL

        st = field_state()
        enemy = st["alliances"][1]["armies"][0]["units"]
        for u in enemy:
            u["pos"] = {"x": u["pos"]["x"], "y": 10, "z": u["pos"]["z"] + 530}  # armies ~550 m apart
        view = BattleView(1, 2, CLASSES, numbered=True, cell=FIXED_CELL)
        far = view.prompt(st)
        self.assertIn("1 cell = 40 m", far)
        body = "".join(l for l in far.splitlines() if l[:2].isdigit())
        for lab in "ABCDEFabdef":
            self.assertIn(lab, body)
        for u in enemy:  # contact: everything fits in 20 m cells again
            u["pos"]["z"] -= 450
        self.assertIn("1 cell = 20 m", view.prompt(st))
        centre = view.center
        st["alliances"][0]["armies"][1]["units"][0]["pos"]["x"] += 20  # a small move does not move the map
        view.prompt(st)
        self.assertEqual(view.center, centre)

    def test_fighting_lists_and_coming_enemies(self):
        st = field_state(tick=90)
        view = BattleView(1, 2, CLASSES)
        first = view.prompt(st)
        self.assertRegex(first, r"\nA .*fighting d 32m ")  # d is 32 m from A and B
        self.assertRegex(first, r"(?m)^d .*fighting A 32m, B 32m$")
        self.assertNotIn("coming:", first)  # no earlier picture yet
        later = field_state(tick=100)
        moorish = later["alliances"][1]["armies"][0]["units"][5]  # f, 140,-60 -> 149,-109: straight at F (160,-170)
        moorish["pos"] = {"x": 149.0, "y": 10.0, "z": -109.0}
        text = view.prompt(later)
        self.assertRegex(text, r"\nF .*\| coming: f 62m")
        self.assertEqual(text.count("coming:"), 1)  # only the unit it heads for

    def test_in_the_way_lists_enemies_on_the_line_of_an_order(self):
        from ai_agent.battle_ai.battle_prompt import FIXED_CELL

        st = field_state()
        st["alliances"][1]["armies"][0]["units"][4]["pos"]["x"] = 10.0  # e at 10,-120: on B's line to a
        view = BattleView(1, 2, CLASSES, numbered=True, cell=FIXED_CELL)
        view.prompt(st)
        view.remember({"B": ("attack", "1.2.2", "2.1.1")}, [{"ok": True}], st)  # B (0,-200) -> warlord a (0,40)
        text = view.prompt(st)
        self.assertRegex(text, r"(?m)^B .*\| order: attack a .*\| in the way: e 80m ahead$")  # d is in melee, f off the line
        self.assertEqual(text.count("in the way:"), 1)  # units without such an order show nothing

    def test_helpers(self):
        self.assertEqual(direction(0, 10), "N")
        self.assertEqual(direction(10, 10), "NE")
        self.assertEqual(direction(-10, 0), "W")
        self.assertEqual(direction(-10, -10), "SW")
        self.assertEqual(short_name("att_rom_legio_comitatenses"), "legio comitatenses")
        self.assertEqual(role({"type": "x", "cav": True}, {}), "cavalry")
        self.assertEqual(role({"type": "att_shp_dromon"}, {}), "ship")


if __name__ == "__main__":
    unittest.main()
