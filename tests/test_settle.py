"""The settle check may only shorten a pause when the game showed that everything is finished."""

import unittest
from unittest import mock

from ai_agent.faction_ai import config, executor, settle
from ai_agent.faction_ai.combat import acknowledged_characters

MUSTER = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_MUSTER"


def ack(kind="move_to", cqi=1, ok=True, x=10, y=10):
    return {"actions": [{"type": kind, "ok": ok, "before": {"character": {"cqi": cqi, "x": x, "y": y}}}]}


def army(x=20, **extra):
    return {"cqi": 1, "exists": True, "x": x, "y": 10, "stance": "D", "in_settlement": False, **extra}


class Game:
    """Fake clock and scripted reads: [(from_time, character, battle_pending), ...]."""

    def __init__(self, *script):
        self.now, self.script = 0.0, script

    def sleep(self, seconds):
        self.now += seconds

    def read(self, _cqis):
        self.now += 0.03
        _, character, battle = [row for row in self.script if row[0] <= self.now][-1]
        return {1: character}, battle

    def wait(self, expected, limit=2.0, **options):
        return settle.wait_until_settled(expected, limit, read=self.read, sleep_fn=self.sleep, clock=lambda: self.now, **options)


EXPECTED = {"left": {1: (10, 10)}, "stances": {}, "watch": [1]}


class WaitTest(unittest.TestCase):
    def test_returns_early_once_the_army_left_and_stands_still(self):
        game = Game((0, army(10), False), (0.17, army(), False))
        self.assertTrue(game.wait(EXPECTED))
        self.assertGreaterEqual(game.now, 0.17 + settle.QUIET_S)
        self.assertLess(game.now, 0.6)

    def test_army_at_its_old_place_gets_the_full_pause(self):
        game = Game((0, army(10), False))
        self.assertFalse(game.wait(EXPECTED))
        self.assertGreaterEqual(game.now, 2.0)

    def test_moving_army_and_pending_battle_are_not_finished(self):
        moving = Game(*[(i / 10, army(11 + i), False) for i in range(15)])
        self.assertTrue(moving.wait(EXPECTED))
        self.assertGreater(moving.now, 1.4 + settle.QUIET_S)
        battle = Game((0, army(), True), (1.0, army(), False))
        self.assertTrue(battle.wait(EXPECTED))
        self.assertGreater(battle.now, 1.0 + settle.QUIET_S)

    def test_failed_read_gets_the_full_pause(self):
        game = Game((0, army(), False))
        game.read = mock.Mock(side_effect=TimeoutError)
        self.assertFalse(game.wait(EXPECTED))
        self.assertEqual(game.now, 2.0)

    def test_stance_must_be_visible(self):
        expected = {"left": {}, "stances": {1: MUSTER}, "watch": [1]}
        self.assertFalse(Game((0, army(), False)).wait(expected, 0.85))
        self.assertTrue(Game((0, army(stance=MUSTER), False)).wait(expected, 0.85))

    def test_siege_pause_ends_early_only_inside_a_city(self):
        inside = lambda now: all(c["in_settlement"] for c in now.values())
        self.assertFalse(Game((0, army(), False)).wait(EXPECTED, 3.5, accept=inside))
        self.assertTrue(Game((0, army(in_settlement=True), False)).wait(EXPECTED, 3.5, accept=inside))


class ExpectedChangesTest(unittest.TestCase):
    MOVE = {"type": "move_army", "cqi": 1}
    ATTACK = {"type": "attack_army", "cqi": 1, "target_cqi": 7, "target_owner": "huns"}
    WAR = {"type": "declare_war", "target_faction_key": "franks"}
    PEACE = {"type": "offer_peace", "target_faction_key": "franks", "is_human_target": False}

    def expect(self, orders, acks, **options):
        return settle.expected_changes(orders, acks, player_key="axum", **options)

    def test_march_and_attack(self):
        self.assertEqual(self.expect([self.MOVE], [ack()])["left"], {1: (10, 10)})
        self.assertEqual(self.expect([self.ATTACK], [ack("attack")])["watch"], [1, 7])

    def test_doubt_means_fixed_pause(self):
        cases = {
            "refused": ([self.MOVE], [ack(ok=False)], {}),
            "no receipt": ([self.MOVE], [], {}),
            "several legs": ([self.MOVE], [ack(), ack()], {}),
            "war on nobody known": ([self.MOVE, {"type": "declare_war"}], [ack()], {}),
            "war on the player": ([self.MOVE, {**self.WAR, "target_faction_key": "axum"}], [ack()], {}),
            "war with ties to the player": ([self.MOVE, self.WAR], [ack()], {"player_involved": True}),
            "peace offered to a human": ([self.MOVE, {**self.PEACE, "is_human_target": True}], [ack()], {}),
            "player attacked": ([{**self.ATTACK, "target_owner": "axum"}], [ack("attack")], {}),
            "player may join the battle": ([self.ATTACK], [ack("attack")], {"player_involved": True}),
            "assault from a siege": ([self.ATTACK], [ack("initiate_siege_assault")], {}),
        }
        for name, (orders, acks, options) in cases.items():
            with self.subTest(name):
                self.assertIsNone(self.expect(orders, acks, **options))

    def test_war_and_peace_between_ai_factions_are_checked(self):
        for order in (self.WAR, self.PEACE):
            self.assertIsNotNone(self.expect([self.MOVE, order], [ack()]))
            self.assertIsNone(settle.expected_changes([self.MOVE, order], [ack()], player_key=None))

    def test_ties_between_the_player_and_a_war_target(self):
        def ties(player=None, target=None):
            factions = [{"key": "axum", **(player or {})}, {"key": "franks", **(target or {})}]
            return settle.player_has_ties(factions, "axum", [self.WAR])

        self.assertFalse(ties({"at_war_with": ["huns"]}))
        self.assertTrue(ties({"allied_with": ["franks"]}))
        self.assertTrue(ties(target={"at_war_with": ["axum"]}))
        self.assertTrue(ties(target={"vassal_of": ["axum"]}))
        self.assertTrue(settle.player_has_ties([], "axum", [self.WAR]))
        self.assertFalse(settle.player_has_ties([], "axum", [self.MOVE]))

    def test_unknown_player_faction_keeps_the_pause_for_attacks(self):
        self.assertIsNone(settle.expected_changes([self.ATTACK], [ack("attack")], player_key=None))
        self.assertIsNotNone(settle.expected_changes([self.MOVE], [ack()], player_key=None))

    def test_switch_off(self):
        with mock.patch.object(config, "SETTLE_CHECKS", False):
            self.assertIsNone(self.expect([self.MOVE], [ack()]))


class ReceiptOrderTest(unittest.TestCase):
    def test_attack_after_a_new_army_with_recruits_is_still_recognised(self):
        """The extra recruit receipt of the new army used to push the attack receipt out of place."""
        batches = [
            {"command_id": "raise", "turn_phase": "immediate", "actions": [
                {"type": "raise_army", "faction_key": "ere", "region_key": "r", "recruit_units": ["spear"]}]},
            {"command_id": "attack", "turn_phase": "immediate", "actions": [{"type": "attack", "character_cqi": 1}]},
        ]
        written = []

        def reply(command_id, *_args, **_kwargs):
            command = next(c for c in written if c["command_id"] == command_id)
            return {"command_id": command_id, "status": "executed", "actions": [{
                "type": a["type"], "ok": True, "index": i, "return_value": {"character_cqi": 9},
                "after": {"character": {"cqi": a.get("character_cqi"), "stance": MUSTER}},
            } for i, a in enumerate(command["actions"], 1)]}

        with mock.patch.object(executor.sw_write, "write_command", side_effect=lambda c, *_a, **_k: written.append(c)), \
                mock.patch.object(executor.sw_write, "wait_for_result", side_effect=reply):
            acks = executor.submit_batches(batches, sleep_fn=lambda _s: None)
        self.assertEqual(len(acks), 3)
        self.assertEqual(acknowledged_characters(batches, acks, "attack"), {1})

    def test_attack_started_ends_gap_early_once_attacker_moves(self):
        now = [0.0]
        sleeps = []

        def sleep_fn(dt: float) -> None:
            sleeps.append(dt)
            now[0] += dt

        reads = [
            ({1: {"cqi": 1, "x": 10, "y": 20}}, False),
            ({1: {"cqi": 1, "x": 12, "y": 20}}, False),
        ]
        it = iter(reads)
        done = settle.attack_started(
            [ack("attack", cqi=1, x=10, y=20)], 0.35,
            read=lambda _w: next(it), sleep_fn=sleep_fn, clock=lambda: now[0],
        )
        self.assertTrue(done)
        self.assertLess(sum(sleeps), 0.1)

    def test_attack_started_falls_back_to_full_sleep_when_switch_off(self):
        sleeps = []
        with mock.patch.object(config, "SETTLE_CHECKS", False):
            done = settle.attack_started([ack("attack", cqi=1, x=10, y=20)], 0.35, sleep_fn=sleeps.append)
        self.assertFalse(done)
        self.assertEqual(sleeps, [0.35])


if __name__ == "__main__":
    unittest.main()
