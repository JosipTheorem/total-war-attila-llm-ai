"""Offline tests for battle_bridge.siege (crew binding, automatic gate/wall targeting), unit_data and
the breach_gate / assault_wall order validation. Capture replays run only where the ignored runtime
captures exist (runtime/alex_probe_18.jsonl, runtime/ravenna_enemy_18.jsonl); they are offline evidence."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from battle_bridge import siege

REPO = Path(__file__).resolve().parents[1]
RT = REPO / "battle_bridge" / "runtime"
ALEX = RT / "alex_probe_18.jsonl"
RAVENNA = RT / "ravenna_enemy_18.jsonl"


def unit(uid, x, z, *, width=20.0, officer=None, ordered=None, men=160, typ="inf_a", y=0.0, moving=False, ammo=0):
    return {"id": uid, "type": typ, "pos": {"x": x, "y": y, "z": z}, "width": width, "men": men,
            "officer": officer, "ordered": ordered, "moving": moving, "ammo": ammo, "routing": False}


def state(tick, units, vehicles, buildings=(), alliance=2, phase="Deployed"):
    return {"tick": tick, "phase": phase, "vehicles": [{"i": i, "pos": {"x": x, "y": 0.0, "z": z}} for i, x, z in vehicles],
            "buildings": list(buildings), "alliances": [{"index": alliance, "armies": [{"units": units}]}]}


def p(x, z, y=0.0):
    return {"x": x, "y": y, "z": z}


GATE = {"i": 50, "name": "x_fort_gateway_q", "health": 1.0, "anchor": p(0, 0), "pos": p(-10, 0)}


class BindingTests(unittest.TestCase):
    def crews(self, n=5, rival=None):
        out = []
        for t in range(n):
            us = [unit("2.1.2", 210, 0, width=9.0, officer=p(203, 0)),          # ram crew (centre 10 m behind)
                  unit("2.1.3", 210, 60, width=5.6, officer=p(202, 60)),        # ladder crew
                  unit("2.1.4", 200, -60, width=7.0, officer=p(200, -61, 17.0)),  # tower crew on the deck
                  unit("2.1.5", 260, 0)]
            if rival:
                us.append(rival(t))
            out.append(state(t, us, [(1, 200, 0), (2, 200, 60), (3, 200, -60)]))
        return out

    def test_roles_from_width_and_deck(self):
        r = siege.bind_crews(self.crews(), 2, ["battering_ram_medium", "siege_ladder_15m", "siege_tower_15m_heavy"])
        self.assertEqual({vi: (c["crew"], c["role"]) for vi, c in r["crews"].items()},
                         {1: ("2.1.2", "ram"), 2: ("2.1.3", "ladder"), 3: ("2.1.4", "tower")})
        self.assertEqual(r["rejected"], {})

    def test_listed_role_used_only_when_geometry_is_silent(self):
        hist = self.crews()
        for st in hist:
            st["alliances"][0]["armies"][0]["units"][0]["width"] = 12.0   # mod ram crew: unknown width
        r = siege.bind_crews(hist, 2, ["battering_ram_medium", "siege_ladder_15m", "siege_tower_15m_heavy"])
        self.assertEqual((r["crews"][1]["role"], r["crews"][1]["role_source"]), ("ram", "equipment list"))
        self.assertIsNone(siege.bind_crews(hist, 2)["crews"][1]["role"])   # no list (campaign): unknown

    def test_equipment_list_conflict_is_rejected(self):
        r = siege.bind_crews(self.crews(), 2, ["siege_ladder_15m", "battering_ram_medium", "siege_tower_15m_heavy"])
        self.assertIn(1, r["rejected"])
        self.assertIn(2, r["rejected"])
        self.assertIn(3, r["crews"])

    def test_rival_with_crew_width_is_ambiguous(self):
        rival = lambda t: unit("2.1.6", 205, 2, width=9.0, officer=p(201, 1))
        r = siege.bind_crews(self.crews(rival=rival), 2)
        self.assertIn("ambiguous", r["rejected"][1])

    def test_weak_rival_loses_to_strong_evidence(self):
        rival = lambda t: unit("2.1.6", 230, 5, width=20.0, officer=p(204, 3))  # officer nearby, normal width
        r = siege.bind_crews(self.crews(rival=rival), 2)
        self.assertEqual(r["crews"][1]["crew"], "2.1.2")

    def test_dead_or_absent_crew_is_not_bound(self):
        hist = self.crews()
        for s in hist:
            s["alliances"][0]["armies"][0]["units"][0]["men"] = 0
        self.assertIn(1, siege.bind_crews(hist, 2)["rejected"])

    def test_window_uses_only_the_current_roster(self):
        hist = self.crews(3)
        hist[0]["alliances"][0]["armies"][0]["units"].append(unit("2.1.9", 0, 0))
        r = siege.bind_crews(hist, 2)
        self.assertEqual(r["crews"][1]["samples"], 2)

    def test_rebind_after_slot_shift(self):
        s = self.crews(1)[0]
        for u in s["alliances"][0]["armies"][0]["units"]:
            u["id"] = "2.1." + str(int(u["id"].split(".")[-1]) - 1)
        self.assertEqual(siege.rebind(s, 2, 1, "inf_a"), "2.1.1")
        self.assertIsNone(siege.rebind(s, 2, 1, "other_type"))


class PieceOrderTests(unittest.TestCase):
    def test_hint_first_then_bounded_unique(self):
        self.assertEqual(siege.candidate_pieces("g", {"g": 5}), [5, 1, 2, 3, 4, 6, 7, 8])
        self.assertEqual(siege.candidate_pieces("g", {}), list(range(1, 9)))
        self.assertEqual(siege.candidate_pieces("g", {"g": 5}, invalid={"g"}), list(range(1, 9)))

    def test_hints_learn_and_invalidate(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "h.json"
            self.assertEqual(siege.load_hints(f)["roman_fort_gateway_e"], 5)
            siege.save_hint("new_gate", 3, f)
            self.assertEqual(siege.load_hints(f)["new_gate"], 3)
            siege.save_hint("roman_fort_gateway_e", None, f)
            self.assertNotIn("roman_fort_gateway_e", siege.load_hints(f))
            self.assertEqual(siege.hint_key("g", "mk1212"), "mk1212:g")


def _assault_states(accept_piece, *, hit=True, ammo_fall=False, move=True, stall=False):
    """Synthetic run: a crew 200 m east of a gate; only accept_piece moves the destination."""
    sent = {"piece": None, "tick": None}
    tick = [0]
    health = [1.0]

    def make():
        t = tick[0]
        ok = sent["piece"] == accept_piece
        vx = 200.0
        if ok and move and not stall:
            vx = max(8.0, 200.0 - (t - sent["tick"]) * 20)
        elif ok and stall:
            vx = 150.0
        if ok and vx <= 8.0 and hit and t % 3 == 0:
            health[0] = max(0.0, round(health[0] - 0.25, 2))
        crew = unit("2.1.2", vx + 10, 0, width=9.0, officer=p(vx + 3, 0),
                    ordered=p(7, 0) if ok else p(vx + 10, 0), ammo=0)
        archer = unit("2.1.5", 300, 0, ammo=(100 - t if ammo_fall else 100), men=100)
        g = dict(GATE, health=health[0])
        return state(t, [crew, archer], [(1, vx, 0)], [g])
    return sent, tick, make


class EngineAssaultTests(unittest.TestCase):
    def drive(self, assault, sent, tick, make, limit=400, reject=()):
        cmds = []
        reply = None
        for _ in range(limit):
            s = make()
            out = assault.step(s, reply)
            reply = None
            for c in out:
                cmds.append((s["tick"], c))
                if c[0] == "attack_building":
                    piece = int(c[4])
                    if piece in reject:
                        reply = {"ok": False, "detail": "building piece index out of range"}
                    else:
                        reply = {"ok": True}
                        sent.update(piece=piece, tick=s["tick"])
            if assault.phase in ("done", "failed"):
                break
            tick[0] += 1
        return cmds

    def test_bounded_search_finds_piece_and_learns_only_from_attributable_hits(self):
        learned = []
        sent, tick, make = _assault_states(3)
        a = siege.EngineAssault(2, "2.1.2", 1, dict(GATE), role="ram", hints={},
                                on_learn=lambda k, v: learned.append((k, v)))
        cmds = self.drive(a, sent, tick, make)
        pieces = [int(c[4]) for _, c in cmds if c[0] == "attack_building"]
        self.assertEqual(pieces, [1, 2, 3])                 # one at a time, stops at the first response
        self.assertEqual(a.phase, "done")
        self.assertTrue(a.result["breached"])
        self.assertEqual(learned, [("x_fort_gateway_q", 3)])

    def test_hint_used_first_and_invalidated_when_it_fails(self):
        learned = []
        sent, tick, make = _assault_states(2)
        a = siege.EngineAssault(2, "2.1.2", 1, dict(GATE), role="ram", hints={"x_fort_gateway_q": 4},
                                on_learn=lambda k, v: learned.append((k, v)))
        cmds = self.drive(a, sent, tick, make)
        pieces = [int(c[4]) for _, c in cmds if c[0] == "attack_building"]
        self.assertEqual(pieces[:3], [4, 1, 2])
        self.assertEqual(learned[0], ("x_fort_gateway_q", None))
        self.assertEqual(learned[-1], ("x_fort_gateway_q", 2))

    def test_shooting_makes_damage_unattributable(self):
        learned = []
        sent, tick, make = _assault_states(1, ammo_fall=True)
        a = siege.EngineAssault(2, "2.1.2", 1, dict(GATE), role="ram", hints={},
                                on_learn=lambda k, v: learned.append((k, v)))
        self.drive(a, sent, tick, make)
        self.assertTrue(a.result["breached"])
        self.assertFalse(a.result["all_hits_attributable"])
        self.assertEqual(learned, [])

    def test_out_of_range_rejection_bounds_the_search(self):
        sent, tick, make = _assault_states(99)
        a = siege.EngineAssault(2, "2.1.2", 1, dict(GATE), role="ram", hints={})
        cmds = self.drive(a, sent, tick, make, reject=(4, 5, 6, 7, 8))
        pieces = [int(c[4]) for _, c in cmds if c[0] == "attack_building"]
        self.assertEqual(pieces, [1, 2, 3, 4])
        self.assertEqual(a.phase, "failed")

    def test_stall_triggers_bounded_waypoint_recovery(self):
        sent, tick, make = _assault_states(1, stall=True)
        a = siege.EngineAssault(2, "2.1.2", 1, dict(GATE), role="ram", hints={}, stall_ticks=10, max_recoveries=2)
        cmds = self.drive(a, sent, tick, make)
        self.assertEqual(sum(1 for _, c in cmds if c[0] == "move"), 2)
        self.assertEqual(a.phase, "failed")
        self.assertIn("stalled", a.result["reason"])

    def test_wall_stall_recovers_in_front_then_retargets(self):
        wall = {"i": 60, "name": "x_fort_straight", "health": 1.0, "anchor": p(0, 0), "pos": p(-5, 0)}
        alt = {"i": 61, "name": "x_fort_straight", "health": 1.0, "anchor": p(0, 40), "pos": p(-5, 40)}
        sent, tick, make = _assault_states(1, stall=True)
        a = siege.EngineAssault(2, "2.1.2", 1, wall, role="ladder", hints={}, stall_ticks=10, max_recoveries=2,
                                alternates=[alt])

        def mk():
            st = make()
            st["buildings"] = [wall, alt]
            return st
        cmds = self.drive(a, sent, tick, mk, limit=200)
        moves = [c for _, c in cmds if c[0] == "move"]
        self.assertEqual((moves[0][2], moves[0][3]), ("35", "0"))   # 35 m in front of the wall, engine side
        self.assertEqual(a.retargets, 1)
        self.assertIn(("attack_building", "2.1.2", 61, "0", "1"), [c for _, c in cmds])
        self.assertEqual(a.phase, "failed")

    def test_native_destination_at_target_is_halted_first(self):
        s = state(0, [unit("2.1.2", 210, 0, width=9.0, officer=p(203, 0), ordered=p(5, 0))], [(1, 200, 0)], [dict(GATE)])
        a = siege.EngineAssault(2, "2.1.2", 1, dict(GATE), role="ram", hints={})
        self.assertEqual(a.step(s)[0], ("halt", "2.1.2"))
        self.assertEqual(a.step(dict(s, tick=1)), [])

    def test_lost_crew_and_roster_change_fail_safely(self):
        s = state(0, [unit("2.1.2", 210, 0, width=9.0, officer=p(203, 0)), unit("2.1.3", 400, 0)],
                  [(1, 200, 0)], [dict(GATE)])
        a = siege.EngineAssault(2, "2.1.2", 1, dict(GATE), role="ram", hints={}, crew_type="inf_a")
        a.step(s)
        s2 = state(1, [unit("2.1.2", 400, 0)], [(1, 200, 0)], [dict(GATE)])  # crew gone, slots shifted
        a.step(s2)
        self.assertEqual(a.phase, "failed")
        self.assertIn("identity", a.result["reason"])


class CrossingTests(unittest.TestCase):
    def test_crossing_needs_far_side_and_ground_level(self):
        outside = p(100, 0)
        self.assertTrue(siege.crossed({"pos": p(-20, 1)}, GATE, outside))
        self.assertFalse(siege.crossed({"pos": p(10, 0)}, GATE, outside))
        self.assertFalse(siege.crossed({"pos": p(-20, 0, 12)}, GATE, outside))
        self.assertEqual(siege.through_gate(GATE, outside, 45), (-45.0, 0.0))


def _load(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _replay(states, assault, sends, start, stop=None):
    """Feed recorded states; a probe of piece p jumps to the tick p was actually sent in the recording."""
    i = next(k for k, s in enumerate(states) if s["tick"] >= start)
    reply = None
    while i < len(states) and (stop is None or states[i]["tick"] <= stop):
        cmds = assault.step(states[i], reply)
        reply = None
        for c in cmds:
            assert c[0] == "attack_building", c
            t = sends[int(c[4])]
            i = next(k for k, s in enumerate(states) if s["tick"] >= t)
            reply = {"ok": True}
        if assault.phase in ("done", "failed"):
            break
        i += 1
    return assault


@unittest.skipUnless(RAVENNA.is_file(), "ignored runtime capture not present")
class RavennaReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.states = _load(RAVENNA)

    def fort(self, i):
        return next(b for b in self.states[-1]["buildings"] if int(b["i"]) == i)

    def test_binding_matches_recorded_roles(self):
        r = siege.bind_crews([s for s in self.states if 2 <= s["tick"] <= 10], 2,
                             ["battering_ram_medium", "siege_ladder_15m", "siege_tower_15m_heavy"])
        self.assertEqual({vi: (c["crew"], c["role"]) for vi, c in r["crews"].items()},
                         {1: ("2.1.4", "ram"), 2: ("2.1.2", "ladder"), 3: ("2.1.3", "tower")})

    def test_recorded_probe_sequence(self):
        learned = []
        gate = next(b for b in self.states[0]["buildings"] if int(b["i"]) == 1757)
        a = siege.EngineAssault(2, "2.1.4", 1, gate, role="ram", hints={}, on_learn=lambda k, v: learned.append((k, v)))
        a.pieces = [2, 3, 4, 5]          # the order actually sent live
        _replay(self.states, a, {2: 20, 3: 33, 4: 39, 5: 45}, 17)
        self.assertEqual([t["outcome"] for t in a.tried][:3], ["no destination change"] * 3)
        self.assertEqual(a.tried[3]["piece"], 5)
        self.assertTrue(a.result["breached"])
        self.assertEqual(a.result["attributable_hits"], 8)
        self.assertEqual(learned, [("roman_fort_gateway_e", 5)])

    def test_tower_and_ladder_on_wall(self):
        t = _replay(self.states, siege.EngineAssault(2, "2.1.3", 3, self.fort(1761), role="tower", hints={}), {1: 22}, 17)
        self.assertTrue(t.result.get("on_wall"))
        self.assertGreaterEqual(t.result["tick"], 285)  # deck officer alone (tick 17+) is not ascent
        lad = _replay(self.states, siege.EngineAssault(2, "2.1.2", 2, self.fort(1753), role="ladder", hints={}), {1: 232}, 231)
        self.assertTrue(lad.result.get("on_wall"))


@unittest.skipUnless(ALEX.is_file(), "ignored runtime capture not present")
class AlexandriaReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.states = _load(ALEX)
        for s in cls.states:        # the early capture lacks gate.anchor; recorded at (310, -305)
            for b in s.get("buildings") or []:
                if int(b["i"]) == 10:
                    b.setdefault("anchor", {"x": 310, "y": b["pos"]["y"], "z": -305})

    def gate(self):
        return next(b for b in self.states[0]["buildings"] if int(b["i"]) == 10)

    def test_pre_deployment_overlap_binding(self):
        r = siege.bind_crews([s for s in self.states if s["tick"] <= 25], 1)
        self.assertEqual({vi: c["crew"] for vi, c in r["crews"].items()}, {i: f"1.1.{13 - i}" for i in range(1, 7)})

    def test_post_deployment_weak_evidence_rejects_ambiguous_vehicle(self):
        r = siege.bind_crews([s for s in self.states if 27 <= s["tick"] <= 36], 1)
        self.assertIn(5, r["rejected"])
        self.assertNotIn(5, r["crews"])

    def test_seed_hint_accepted_first_try_and_attributable(self):
        a = siege.EngineAssault(1, "1.1.11", 2, self.gate(), role="ram", hints=siege.SEED_PIECES)
        _replay(self.states, a, {2: 37}, 30)
        self.assertEqual([t["piece"] for t in a.tried], [2])
        self.assertTrue(a.result["breached"])
        self.assertTrue(a.result["all_hits_attributable"])  # bowmen held fire; casualties are not shots

    def test_wrong_piece_negative_control(self):
        a = siege.EngineAssault(1, "1.1.12", 1, self.gate(), role="ram", hints={})
        _replay(self.states, a, {1: 39, 2: 135}, 38, stop=140)
        self.assertEqual([(t["piece"], t["outcome"]) for t in a.tried],
                         [(1, "no destination change"), (2, "destination at target")])


class SiegeOrderTests(unittest.TestCase):
    def test_breach_and_wall_orders_are_validated(self):
        from ai_agent.battle_ai import orders
        st = {"alliances": [{"index": 2, "armies": [{"units": [{"id": "2.1.4", "men": 100}, {"id": "2.1.3", "men": 100}]}]},
                            {"index": 1, "armies": [{"units": []}]}],
              "buildings": [{"i": 1757, "name": "roman_fort_gateway_e", "health": 1},
                            {"i": 1761, "name": "roman_fort_straight", "health": 1},
                            {"i": 5, "name": "roman_fort_gateway_e", "health": 0}]}
        reply = {"orders": [{"units": ["2.1.4"], "action": "breach_gate", "target": 1757},
                            {"units": ["2.1.3"], "action": "assault_wall", "target": 1761},
                            {"units": ["2.1.3"], "action": "breach_gate", "target": 1761},
                            {"units": ["2.1.4"], "action": "breach_gate", "target": 5},
                            {"units": ["2.1.4", "2.1.3"], "action": "breach_gate", "target": 1757},
                            {"units": "all", "action": "breach_gate", "target": 1757},
                            {"units": ["2.1.4"], "action": "breach_gate", "target": "1757"},
                            {"units": ["2.1.4"], "action": "breach_gate", "target": True},
                            {"units": ["1.1.1"], "action": "breach_gate", "target": 1757}]}
        cmds, rejected = orders.to_commands(reply, st, own_alliance=2, enemy_alliance=1)
        self.assertEqual(cmds, [("breach_gate", "2.1.4", "1757"), ("assault_wall", "2.1.3", "1761")])
        self.assertEqual(len(rejected), 7)

    def test_desk_refuses_unbound_or_wrong_role(self):
        hist = BindingTests().crews(6)
        hist = [dict(s, buildings=[dict(GATE)]) for s in hist]
        it = iter(hist)
        desk = siege.SiegeDesk(2, lambda *a: {"ok": True}, lambda: next(it, hist[-1]), window=5, sleep=lambda _: None)
        self.assertFalse(desk.request("breach_gate", "2.1.3", 50)["ok"])     # ladder crew on a gate
        it = iter(hist)
        self.assertFalse(desk.request("breach_gate", "2.1.5", 50)["ok"])     # not a crew
        it = iter(hist)
        self.assertFalse(desk.request("assault_wall", "2.1.2", 50)["ok"])    # ram crew on a wall
        self.assertFalse(desk.request("try", "2.1.2", 50)["ok"])             # only the two siege actions


class UnitDataTests(unittest.TestCase):
    def test_db_strings_and_first_after(self):
        from battle_bridge import unit_data
        blob = b"\x01\x00\x00\x00" + b"".join(len(w).to_bytes(2, "little") + w for w in
                                               (b"att_x_long", b"att_x", b"att_bow", b"att_x_short", b"att_y_long", b"att_y"))
        words = tuple(unit_data.db_strings(blob))
        self.assertEqual(words, ("att_x_long", "att_x", "att_bow", "att_x_short", "att_y_long", "att_y"))
        self.assertEqual(unit_data._first_after(words, {"att_x", "att_y"}, {"att_bow"}), {"att_x": "att_bow"})

    def test_profile_collects_shot_types(self):
        from battle_bridge import unit_data
        inv = {"abilities": {"u": ["precision_shot"]}, "weapon": {"u": "bow"}, "default_projectile": {"bow": "p0"},
               "alternates": {"bow": ["p1", "p2"]}, "shot_type": {"p0": "small_arm_default", "p1": "small_arm_flaming",
                                                                 "p2": "small_arm_whistling"}}
        prof = unit_data.unit_profile(inv, "u")
        self.assertEqual(sorted(prof["shot_types"]), ["small_arm_default", "small_arm_flaming", "small_arm_whistling"])
        self.assertEqual(unit_data.unit_profile(inv, "none")["shot_types"], {})


if __name__ == "__main__":
    unittest.main()
