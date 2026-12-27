import json
import tempfile
import unittest
from pathlib import Path

from battle_bridge import client
from battle_bridge.battle_builder import build_battle_xml, load_spec

REPO = Path(__file__).resolve().parent.parent
SPEC = REPO / "battle_bridge" / "specs" / "romans_vs_vandals.json"


class BattleBuilderTests(unittest.TestCase):
    def test_spec_builds_both_alliances_with_victory_conditions(self):
        xml = build_battle_xml(load_spec(SPEC))
        self.assertEqual(xml.count("<alliance id="), 2)
        # Missing victory_condition crashes Attila on load (live-verified 2026-12-14).
        self.assertEqual(xml.count("<kill_or_rout_enemy>"), 2)
        self.assertIn("<battle_script", xml)
        self.assertIn("llm_battle.lua", xml)
        self.assertIn("<skip_deployment>", xml)
        self.assertEqual(xml.count("<unit script_name="), 11)

    def test_multiple_armies_per_alliance(self):
        spec = load_spec(SPEC)
        ally = {"faction": "att_fact_western_roman_empire", "units": ["att_rom_legio_comitatenses"] * 2}
        spec["alliances"][0] = {"armies": [spec["alliances"][0], ally]}
        xml = build_battle_xml(spec)
        self.assertEqual(xml.count("<army>"), 3)
        self.assertIn('script_name="a1_r2_u1"', xml)
        self.assertIn('<centre x="360.00"', xml)

    def test_rejects_bad_keys_and_paths(self):
        spec = load_spec(SPEC)
        spec["alliances"][0]["faction"] = 'x"/><evil'
        with self.assertRaises(ValueError):
            build_battle_xml(spec)
        spec = load_spec(SPEC)
        spec["map"] = "../../etc/"
        with self.assertRaises(ValueError):
            build_battle_xml(spec)
        spec = load_spec(SPEC)
        spec["alliances"][1]["units"] = []
        with self.assertRaises(ValueError):
            build_battle_xml(spec)


class BattleClientTests(unittest.TestCase):
    def test_send_validates_verbs_and_tokens(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                client.send("lua_exec", "x", runtime_dir=Path(d))
            with self.assertRaises(ValueError):
                client.send("move", "1.1.1", "0;os.exit()", "0", runtime_dir=Path(d))

    def test_latest_record_ignores_partial_lines_and_restarts(self):
        with tempfile.TemporaryDirectory() as d:
            rt = Path(d)
            log = rt / "results.txt"
            rows = [{"id": "a", "tick": 1}, {"id": "a", "tick": 2}, {"id": "aa", "detail": "a"}]
            log.write_text("\n".join(map(json.dumps, rows)) + '\n{"id":"a",')
            self.assertEqual(client.record("a", rt), rows[1])
            self.assertEqual(client.read_results(rt), rows)
            log.write_text(r'{"id":"\u0061","tick":3}')
            self.assertEqual(client.record("a", rt)["tick"], 3)
            log.write_text("")
            self.assertIsNone(client.record("a", rt))

    def test_send_reads_matching_result(self):
        with tempfile.TemporaryDirectory() as d:
            rt = Path(d)
            res = client.send("ping", runtime_dir=rt, wait_s=0.3)
            self.assertFalse(res["ok"])  # nothing answered
            line = (rt / "command.txt").read_text().strip().split()
            self.assertEqual(line[1], "ping")
            (rt / "results.txt").write_text(json.dumps({"id": "abc", "ok": True}) + "\n")
            self.assertEqual(client.read_results(rt)[0]["id"], "abc")


try:
    import lupa  # optional, Lua unit tests only
except ImportError:  # pragma: no cover
    lupa = None


@unittest.skipIf(lupa is None, "lupa not installed")
class BattleScriptLuaTests(unittest.TestCase):
    MOCK = r"""
    system = {ClearRequiredFiles=function() end}
    math.huge = nil  -- Attila's Lua has no math.huge
    local function V(x,z) return {get_x=function() return x end, get_z=function() return z end} end
    battle_vector = {new=function() local v={}; function v:set(x,y,z) self.x=x self.z=z end; return v end}
    orders = {}
    seen = true
    local function mkunit(n,x) return {name=function() return n end, type=function() return "t_"..n end,
      position=function() return V(x,-250) end, number_of_men_alive=function() return 100 end,
      is_visible_to_alliance=function() return seen end} end
    local function coll(t) return {count=function() return #t end, item=function(_,i) return t[i] end} end
    local u1, u2 = mkunit("a1_u1",0), mkunit("a1_u2",32)
    local army = {units=function() return coll({u1, u2}) end,
      create_unit_controller=function() local uc={}
         uc.us = {}
         function uc:add_units(u) self.us[#self.us+1]=u:name() end function uc:take_control() end
         function uc:goto_location(v,run) orders[#orders+1]="goto "..table.concat(self.us,",").." "..v.x.." "..v.z end
         function uc:attack_building(b,piece,run)
            orders[#orders+1]=b:name().." "..piece.." "..tostring(run)
         end
         function uc:melee(on) orders[#orders+1]="melee "..tostring(on) end
         function uc:attack_unit(u) orders[#orders+1]="attack "..table.concat(self.us,",").." "..u:name() end
         function uc:halt() orders[#orders+1]="halt "..table.concat(self.us,",") end
         function uc:change_group_formation(f) orders[#orders+1]="formation "..table.concat(self.us,",").." "..f end
         function uc:release_control() orders[#orders+1]="release "..table.concat(self.us,",") end
         function uc:goto_location_angle_width(v,deg,w,run) orders[#orders+1]="place "..table.concat(self.us,",").." "..v.x.." "..v.z.." "..deg end
         function uc:morale_behavior_rout() orders[#orders+1]="rout "..table.concat(self.us,",") end
         return uc end}
    local al = {armies=function() return coll({army}) end}
    empire_battle = {new=function() return {alliances=function() return coll({al}) end,
       buildings=function() return coll({{name=function() return "fort_gate" end,
           position=function() return V(310,-305) end, central_position=function() return V(310,-293) end}}) end,
       register_battle_phase_handler=function() end, register_repeating_timer=function() end,
       register_command_handler=function() end,
       out=function() end, modify_battle_speed=function() end} end}
    """

    def test_state_and_commands_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            rt = Path(d)
            src = (REPO / "battle_bridge" / "battle_script.lua").read_text(encoding="utf-8")
            L = lupa.LuaRuntime()
            L.execute("print = function() end")
            L.execute(self.MOCK)
            L.execute(src.replace("__LLM_BATTLE_DIR__", rt.as_posix()))
            (rt / "command.txt").write_text(
                "c1 move 1.1.2 10 -100 1\nc2 halt 1.1.1\nc3 bogus 1.1.1\nc4 move 9.9.9 0 0\n"
                "c8 attack_building 1.1.1 1 0 2\nc9 attack_building 1.1.2 1 1\nc10 attack_building 1.1.2 1 0 0\n"
                "c5 formation 1.1.* column\nc6 move 1.1.1+1.1.2 5 5\nc7 move 1.1.1 abc 0\n"
            )
            L.execute("llm_battle_tick(); llm_battle_tick()")
            self.assertEqual(
                list(L.globals().orders.values()),
                ["goto a1_u2 10 -100", "halt a1_u1", "fort_gate 2 false", "fort_gate 1 true",
                 "formation a1_u1,a1_u2 column", "goto a1_u1,a1_u2 5 5"],
            )
            results = {r["id"]: r for r in client.read_results(rt)}
            self.assertTrue(results["c1"]["ok"])
            self.assertFalse(results["c3"]["ok"])
            self.assertFalse(results["c4"]["ok"])
            self.assertTrue(results["c5"]["ok"])
            self.assertFalse(results["c7"]["ok"])  # bad coordinates
            state = client.read_state(rt)
            self.assertFalse(results["c10"]["ok"])
            self.assertEqual(state["buildings"][0]["anchor"]["z"], -305)
            self.assertEqual(state["buildings"][0]["pos"]["z"], -293)
            self.assertEqual(state["tick"], 2)
            self.assertEqual(client.units(state)[1]["id"], "1.1.2")


    def test_charge_turns_melee_mode_on_and_the_next_order_ends_it(self):
        with tempfile.TemporaryDirectory() as d:
            rt = Path(d)
            src = (REPO / "battle_bridge" / "battle_script.lua").read_text(encoding="utf-8")
            L = lupa.LuaRuntime()
            L.execute("print = function() end")
            L.execute(self.MOCK)
            L.execute(src.replace("__LLM_BATTLE_DIR__", rt.as_posix()))
            (rt / "command.txt").write_text("c1 charge 1.1.1 1.1.2 1\nc2 halt 1.1.2\nc3 attack 1.1.1 1.1.2 1\nc4 halt 1.1.1\n")
            L.execute("llm_battle_tick()")
            self.assertEqual(list(L.globals().orders.values()),
                             ["melee true", "attack a1_u1 a1_u2", "halt a1_u2", "melee false", "attack a1_u1 a1_u2",
                              "halt a1_u1"])


    def test_attack_via_attacks_at_the_point_once_the_target_is_seen(self):
        with tempfile.TemporaryDirectory() as d:
            rt = Path(d)
            src = (REPO / "battle_bridge" / "battle_script.lua").read_text(encoding="utf-8")
            L = lupa.LuaRuntime()
            L.execute("print = function() end")
            L.execute(self.MOCK)
            L.execute(src.replace("__LLM_BATTLE_DIR__", rt.as_posix()))
            L.execute("seen = false")
            (rt / "command.txt").write_text("c1 attack_via 1.1.1 1.1.2 10 -250 1 1\nc2 attack_via 1.1.2 1.1.1 500 0 1 0\n")
            L.execute("llm_battle_tick()")
            orders = lambda: list(L.globals().orders.values())
            self.assertEqual(orders(), ["goto a1_u1 10 -250", "goto a1_u2 500 0"])
            self.assertEqual([u["via"] for u in client.units(client.read_state(rt))], [True, True])
            L.execute("seen = true; llm_battle_tick()")  # u1 is at its point, u2 still far from its own
            self.assertEqual(orders()[2:], ["melee true", "attack a1_u1 a1_u2"])
            self.assertEqual([u["via"] for u in client.units(client.read_state(rt))], [False, True])
            with (rt / "command.txt").open("a") as fh:
                fh.write("c3 fire_at_will 1.1.2 1\nc4 halt 1.1.2\n")
            L.execute("llm_battle_tick(); llm_battle_tick()")
            self.assertEqual(orders()[4:], ["halt a1_u2"])  # a new order drops the rest of attack_via
            self.assertEqual([u["via"] for u in client.units(client.read_state(rt))], [False, False])


class SiegeEvidenceTests(unittest.TestCase):
    def test_breach_requires_repeated_close_hits_and_no_shooting(self):
        from battle_bridge.live_tests import ram_breach
        hits = [{"distance": 7.83, "drop": d} for d in (0.02, 0.08, 0.08, 0.08, 0.04)]
        self.assertTrue(ram_breach(0, hits, True))
        self.assertFalse(ram_breach(0.92, hits, True))
        self.assertFalse(ram_breach(0, hits[:1], True))
        self.assertFalse(ram_breach(0, hits, False))
        hits[0]["distance"] = 34
        self.assertFalse(ram_breach(0, hits, True))

    def test_ravenna_ram_damage_differs_from_alexandria(self):
        from battle_bridge.live_tests import ram_breach
        hits = [{"distance": 6.33, "drop": d} for d in [0.14] * 7 + [0.02]]
        self.assertFalse(ram_breach(0, hits, True))
        self.assertTrue(ram_breach(0, hits, True, hit_size=0.14))

    def test_wall_needs_officer_at_parapet(self):
        from battle_bridge.live_tests import wall_contact
        wall = {"x": 400, "z": -291.75}
        self.assertFalse(wall_contact({"pos": wall}, wall))
        for y, expected in [(1.14, False), (10.94, False), (9.142, True)]:
            self.assertEqual(wall_contact({"officer": dict(wall, y=y)}, wall), expected)


if __name__ == "__main__":
    unittest.main()


class BattleBuilderOptionTests(unittest.TestCase):
    def test_unit_capabilities_general_placement_and_equipment(self):
        spec = load_spec(SPEC)
        spec["alliances"][0]["units"][0] = {"type": "att_rom_palatina_guards", "general": {"stars": 5},
                                            "abilities": ["com_war_cry"], "shot_type": "small_arm_flaming",
                                            "x": -800, "z": -800}
        spec["alliances"][1]["assault_equipment"] = [{"name": "battering_ram_heavy", "x": 10, "z": 300}]
        xml = build_battle_xml(spec)
        self.assertIn("<special_ability>com_war_cry</special_ability>", xml)
        self.assertIn("<shot_type>small_arm_flaming</shot_type>", xml)
        self.assertIn('<star_rating level="5"/>', xml)
        self.assertIn('<position x="-800.00" y="-800.00"/>', xml)
        self.assertIn('equipment_name="battering_ram_heavy"', xml)

    def test_reinforcement_army_is_refused(self):
        spec = load_spec(SPEC)
        spec["alliances"][1]["reinforcement"] = True  # crashes Attila (live, 18 Dec)
        with self.assertRaises(ValueError):
            build_battle_xml(spec)

    def test_bad_ability_key_rejected(self):
        spec = load_spec(SPEC)
        spec["alliances"][0]["units"][0] = {"type": "att_rom_palatina_guards", "abilities": ["x</special_ability>"]}
        with self.assertRaises(ValueError):
            build_battle_xml(spec)


class ShippedXmlTests(unittest.TestCase):
    def test_script_swap(self):
        from battle_bridge.packs import with_bridge_script

        xml = '<battle><battle_description><battle_script prepare_for_fade_in="true">AD_Start.lua</battle_script>' \
              "</battle_description></battle>"
        out = with_bridge_script(xml)
        self.assertIn('<battle_script prepare_for_fade_in="false">llm_battle.lua</battle_script>', out)
        with self.assertRaises(ValueError):
            with_bridge_script("<battle></battle>")


@unittest.skipIf(lupa is None, "lupa not installed")
class ReleaseSharedControllerTests(BattleScriptLuaTests):
    def test_release_frees_every_controller_holding_the_unit(self):
        with tempfile.TemporaryDirectory() as d:
            rt = Path(d)
            src = (REPO / "battle_bridge" / "battle_script.lua").read_text(encoding="utf-8")
            L = lupa.LuaRuntime()
            L.execute("print = function() end")
            L.execute(self.MOCK)
            L.execute(src.replace("__LLM_BATTLE_DIR__", rt.as_posix()))
            (rt / "command.txt").write_text("c1 formation 1.1.* column\nc2 halt 1.1.1\nc3 halt 1.1.2\nc4 release 1.1.1\n")
            L.execute("llm_battle_tick()")
            orders = list(L.globals().orders.values())
            # the group controller (1.1.*) and the single 1.1.1 controller are released; 1.1.2's is not
            self.assertIn("release a1_u1,a1_u2", orders)
            self.assertIn("release a1_u1", orders)
            self.assertNotIn("release a1_u2", orders)
            res = {r["id"]: r for r in client.read_results(rt)}
            self.assertIn("(2 controllers)", res["c4"]["detail"])

    def test_state_and_commands_round_trip(self):  # inherited test runs once, in the base class
        pass


@unittest.skipIf(lupa is None, "lupa not installed")
class RosterShiftTests(BattleScriptLuaTests):
    """Unit ids are slot indices: when a unit leaves, cached controllers must not keep ordering it."""

    def run_lua(self, rt, first, second):
        src = (REPO / "battle_bridge" / "battle_script.lua").read_text(encoding="utf-8")
        mock = self.MOCK.replace("local army = {units=function() return coll({u1, u2}) end,",
                                 "roster = {u1, u2}\n    local army = {units=function() return coll(roster) end,")
        L = lupa.LuaRuntime()
        L.execute("print = function() end")
        L.execute(mock)
        L.execute(src.replace("__LLM_BATTLE_DIR__", rt.as_posix()))
        (rt / "command.txt").write_text(first)
        L.execute("llm_battle_tick()")
        L.execute("table.remove(roster, 1)")            # unit 1 leaves: old 1.1.2 is now 1.1.1
        with (rt / "command.txt").open("a") as fh:
            fh.write(second)
        L.execute("llm_battle_tick()")
        return L, list(L.globals().orders.values())

    def test_cached_controller_rebuilt_after_roster_change(self):
        with tempfile.TemporaryDirectory() as d:
            L, orders = self.run_lua(Path(d), "c1 move 1.1.1 1 1\n", "c2 move 1.1.1 2 2\nc3 release 1.1.*\n")
            self.assertEqual(orders[:2], ["goto a1_u1 1 1", "goto a1_u2 2 2"])
            self.assertIn("release a1_u1", orders)       # the stale controller is freed with its army
            self.assertIn("release a1_u2", orders)

    def test_ability_state_and_typed_try(self):
        with tempfile.TemporaryDirectory() as d:
            rt = Path(d)
            src = (REPO / "battle_bridge" / "battle_script.lua").read_text(encoding="utf-8")
            L = lupa.LuaRuntime()
            L.execute("print = function() end")
            L.execute(self.MOCK)
            L.execute(src.replace("__LLM_BATTLE_DIR__", rt.as_posix()))
            (rt / "command.txt").write_text("c1 ability_state 1.1.1 com_rally+form_x\nc2 try 1.1.1 goto_location p:5:-7 t\n")
            L.execute("llm_battle_tick()")
            res = {r["id"]: r for r in client.read_results(rt)}
            self.assertEqual(res["c1"]["detail"], "com_rally=err,form_x=err;current=nil")  # mock unit lacks the getters
            self.assertIn("goto a1_u1 5 -7", list(L.globals().orders.values()))

    def test_state_and_commands_round_trip(self):
        pass


class ResetRuntimeTests(unittest.TestCase):
    def test_reset_clears_one_shot_flags(self):
        from battle_bridge.launch_battle import reset_runtime

        with tempfile.TemporaryDirectory() as d:
            rt = Path(d)
            for name in ("results_click.txt", "campaign_fight.txt", "command.txt"):
                (rt / name).write_text("x")
            reset_runtime(rt)
            self.assertFalse(any((rt / n).exists() for n in ("results_click.txt", "campaign_fight.txt", "command.txt")))


@unittest.skipIf(lupa is None, "lupa not installed")
class PlaceAndMoraleTests(BattleScriptLuaTests):
    def test_place_keeps_position_with_dot_and_morale_rout(self):
        with tempfile.TemporaryDirectory() as d:
            rt = Path(d)
            src = (REPO / "battle_bridge" / "battle_script.lua").read_text(encoding="utf-8")
            L = lupa.LuaRuntime()
            L.execute("print = function() end")
            L.execute(self.MOCK)
            L.execute(src.replace("__LLM_BATTLE_DIR__", rt.as_posix()))
            (rt / "command.txt").write_text("c1 place 1.1.2 . . 90\nc2 morale 1.1.1 rout\nc3 morale 1.1.1 panic\n")
            L.execute("llm_battle_tick()")
            orders = list(L.globals().orders.values())
            self.assertIn("place a1_u2 32 -250 90", orders)  # "." = stay where the unit is
            self.assertIn("rout a1_u1", orders)
            self.assertFalse({r["id"]: r for r in client.read_results(rt)}["c3"]["ok"])

    def test_state_and_commands_round_trip(self):
        pass


class FormationAndFlowTests(unittest.TestCase):
    def test_formation_slots(self):
        line = client.formation_slots(3, "line", 0, -100, 0, spacing=30)
        self.assertEqual([(round(x), round(z)) for x, z in line], [(-30, -100), (0, -100), (30, -100)])
        col = client.formation_slots(3, "column", 0, 0, 90, depth=40)  # facing +x: the file trails towards -x
        self.assertEqual([(round(x), round(z)) for x, z in col], [(0, 0), (-40, 0), (-80, 0)])
        wedge = client.formation_slots(3, "wedge", 0, 0, 0, spacing=30, depth=40)
        self.assertEqual([(round(x), round(z)) for x, z in wedge], [(0, 0), (30, -40), (-30, -40)])

    def test_standing_and_decided(self):
        def u(men, routing=False):
            return {"men": men, "routing": routing}
        st = {"phase": "Deployed", "alliances": [{"index": 1, "armies": [{"units": [u(100), u(50, True)]}]},
                                                 {"index": 2, "armies": [{"units": [u(80, True)]}]}]}
        self.assertEqual(client.standing(st), {1: 100, 2: 0})
        self.assertTrue(client.decided(st))
        st["alliances"][1]["armies"][0]["units"][0]["routing"] = False
        self.assertFalse(client.decided(st))


class PackAndSpecTests(unittest.TestCase):
    def test_db_strings_take_exact_length_prefixed_keys(self):
        import struct
        from battle_bridge import packs

        data = b"\x00" + struct.pack("<H", 16) + b"att_fact_vandali" + b"6?\x01" + struct.pack("<H", 3) + b"abc"
        found = set()
        for m in packs._KEY_START.finditer(data):
            n = struct.unpack_from("<H", data, m.start() - 2)[0] if m.start() >= 2 else 0
            w = data[m.start():m.start() + n]
            if 3 <= n and len(w) == n and packs._KEY_FULL.fullmatch(w):
                found.add(w.decode())
        self.assertEqual(found, {"att_fact_vandali", "abc"})  # not "att_fact_vandali6"

    def test_spec_keys_and_builder_options(self):
        from battle_bridge.battle_builder import spec_keys

        spec = load_spec(SPEC)
        spec["alliances"][0]["deployment"] = "map"
        spec["precipitation"] = "snow"
        xml = build_battle_xml(spec)
        self.assertIn("<boundary type='standard additive'>", xml)
        self.assertIn("<precipitation_type>snow</precipitation_type>", xml)
        keys = spec_keys(spec)
        self.assertIn("att_fact_vandali", keys["factions"])
        self.assertIn("att_rom_sagittarii", keys["units"])
