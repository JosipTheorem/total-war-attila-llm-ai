import unittest

from ai_agent.battle_ai.orders import to_commands
from ai_agent.battle_ai.run_battle import build_prompt, summarize, update_last_seen


def _u(uid, x, z, men=160, **kw):
    return {"id": uid, "type": "att_rom_comitatensis_spears", "pos": {"x": x, "z": z}, "men": men,
            "men_start": 160, "bearing": 0, **kw}


STATE = {
    "tick": 12, "phase": "Deployed",
    "alliances": [
        {"index": 1, "armies": [{"index": 1, "units": [_u("1.1.1", 0, -250), _u("1.1.2", 30, -250),
                                                       _u("1.1.3", 60, -250, men=0)]}]},
        {"index": 2, "armies": [{"index": 1, "units": [_u("2.1.1", 0, 250, seen_by=[1]),
                                                       _u("2.1.2", 40, 250, cav=True, seen_by=[1]),
                                                       _u("2.1.3", 900, 900, seen_by=[])]}]},
    ],
}


class OrderValidationTests(unittest.TestCase):
    def test_valid_orders_become_bridge_commands(self):
        reply = {"orders": [
            {"units": ["1.1.1", "1.1.2"], "action": "move", "x": 10, "z": -100, "run": True},
            {"units": "all", "action": "formation", "formation": "column"},
            {"units": ["1.1.2"], "action": "attack", "target": "2.1.2"},
            {"units": "1.1.1", "action": "fire_at_will", "on": False},
            {"units": ["1.1.1"], "action": "halt"},
        ]}
        cmds, rejected = to_commands(reply, STATE)
        self.assertEqual(rejected, [])
        self.assertEqual(cmds, [
            ("move", "1.1.1+1.1.2", "10", "-100", "1"),
            ("formation", "1.1.*", "column"),
            ("attack", "1.1.2", "2.1.2", "0"),
            ("fire_at_will", "1.1.1", "0"),
            ("halt", "1.1.1"),
        ])

    def test_rejects_bad_orders(self):
        reply = {"orders": [
            {"units": ["2.1.1"], "action": "move", "x": 0, "z": 0},          # enemy unit
            {"units": ["1.1.3"], "action": "halt"},                           # dead unit
            {"units": ["1.1.1"], "action": "attack", "target": "1.1.2"},      # own target
            {"units": ["1.1.1"], "action": "move", "x": 5000, "z": 0},        # out of map
            {"units": ["1.1.1"], "action": "move", "x": float("nan"), "z": 0},
            {"units": ["1.1.1"], "action": "formation", "formation": "os.exit"},
            {"units": ["1.1.1"], "action": "lua", "code": "x"},
            {"units": ["1.1.1; rm"], "action": "halt"},
            {"units": ["1.1.1"], "action": "attack", "target": "2.1.3"},  # not visible
            "junk",
        ]}
        cmds, rejected = to_commands(reply, STATE)
        self.assertEqual(cmds, [])
        self.assertEqual(len(rejected), 10)

    def test_malformed_model_fields_do_not_drop_valid_orders(self):
        cmds, rejected = to_commands({"orders": [
            {"units": "all", "action": []},
            {"units": "all", "action": "formation", "formation": {}},
            {"units": "all", "action": "rotate", "degrees": 10**400},
            {"units": ["1.1.2", "1.1.1", "1.1.2"], "action": "halt"},
        ]}, STATE)
        self.assertEqual(len(rejected), 3)
        self.assertEqual(cmds, [("halt", "1.1.2+1.1.1")])

    def test_no_orders_list(self):
        cmds, rejected = to_commands({"plan": "x"}, STATE)
        self.assertEqual(cmds, [])
        self.assertEqual(len(rejected), 1)


class BriefingTests(unittest.TestCase):
    def test_summary_lists_living_units_and_prompt_has_rules_once(self):
        text = summarize(STATE)
        self.assertIn("1.1.1 comitatensis_spears", text)
        self.assertNotIn("1.1.3", text)  # dead
        self.assertIn("ENEMY units visible to us (2 of 3", text)
        self.assertNotIn("2.1.3", text)  # hidden by fog of war
        p1 = build_prompt(STATE, 1, None, None)
        p2 = build_prompt(STATE, 2, "hold the line", "2/2 orders accepted by the game")
        self.assertIn('"orders"', p1)
        self.assertNotIn("Actions:", p2)
        self.assertIn("hold the line", p2)

    def test_last_seen_memory_reports_hidden_enemy(self):
        memory = {}
        update_last_seen(STATE, 1, memory)
        self.assertEqual(set(memory), {"2.1.1", "2.1.2"})
        later = {**STATE, "tick": 40, "alliances": [STATE["alliances"][0], {"index": 2, "armies": [{"index": 1, "units": [
            _u("2.1.1", 5, 200, seen_by=[]), _u("2.1.2", 40, 250, seen_by=[1])]}]}]}
        text = summarize(later, 1, memory)
        self.assertIn("2.1.1 comitatensis_spears at (0,250) 28s ago", text)
        self.assertNotIn("(5,200)", text)  # true hidden position is not leaked


if __name__ == "__main__":
    unittest.main()


ALLY_STATE = {
    "tick": 5, "phase": "Deployed",
    "alliances": [
        {"index": 1, "armies": [
            {"index": 1, "units": [_u("1.1.1", -800, -800)]},
            {"index": 2, "units": [_u("1.2.1", 0, -250), _u("1.2.2", 30, -250)]}]},
        {"index": 2, "armies": [{"index": 1, "units": [_u("2.1.1", 0, 250, seen_by=[1])]}]},
    ],
}


class PerArmyTests(unittest.TestCase):
    def test_own_army_limits_commandable_units(self):
        reply = {"orders": [
            {"units": "all", "action": "move", "x": 0, "z": 0},
            {"units": ["1.1.1"], "action": "halt"},  # the player general belongs to army 1
            {"units": ["1.2.1"], "action": "attack", "target": "2.1.1"},
        ]}
        cmds, rejected = to_commands(reply, ALLY_STATE, own_alliance=1, own_army=2)
        self.assertEqual(cmds, [("move", "1.2.*", "0", "0", "0"), ("attack", "1.2.1", "2.1.1", "0")])
        self.assertEqual(len(rejected), 1)

    def test_summary_lists_other_armies_as_allies(self):
        text = summarize(ALLY_STATE, 1, None, own_army=2)
        self.assertIn("ALLIED units (not yours to command): 1.1.1", text)
        self.assertIn("OUR units (2 alive", text)
        p = build_prompt(ALLY_STATE, 1, None, None, 1, None, own_army=2)
        self.assertIn('"1.2.1","1.2.2"', p)
