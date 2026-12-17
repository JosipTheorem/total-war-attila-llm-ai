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
    local function mkunit(n,x) return {name=function() return n end, type=function() return "t_"..n end,
      position=function() return V(x,-250) end, number_of_men_alive=function() return 100 end} end
    local function coll(t) return {count=function() return #t end, item=function(_,i) return t[i] end} end
    local u1, u2 = mkunit("a1_u1",0), mkunit("a1_u2",32)
    local army = {units=function() return coll({u1, u2}) end,
      create_unit_controller=function() local uc={}
         function uc:add_units(u) self.u=u end function uc:take_control() end
         function uc:goto_location(v,run) orders[#orders+1]="goto "..self.u:name().." "..v.x.." "..v.z end
         function uc:halt() orders[#orders+1]="halt "..self.u:name() end
         return uc end}
    local al = {armies=function() return coll({army}) end}
    empire_battle = {new=function() return {alliances=function() return coll({al}) end,
       register_battle_phase_handler=function() end, register_repeating_timer=function() end,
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
            (rt / "command.txt").write_text("c1 move 1.1.2 10 -100 1\nc2 halt 1.1.1\nc3 bogus 1.1.1\nc4 move 9.9.9 0 0\n")
            L.execute("llm_battle_tick(); llm_battle_tick()")
            self.assertEqual(list(L.globals().orders.values()), ["goto a1_u2 10 -100", "halt a1_u1"])
            results = {r["id"]: r for r in client.read_results(rt)}
            self.assertTrue(results["c1"]["ok"])
            self.assertFalse(results["c3"]["ok"])
            self.assertFalse(results["c4"]["ok"])
            state = client.read_state(rt)
            self.assertEqual(state["tick"], 2)
            self.assertEqual(client.units(state)[1]["id"], "1.1.2")


if __name__ == "__main__":
    unittest.main()
