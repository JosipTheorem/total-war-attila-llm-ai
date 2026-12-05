"""Offline tests for campaign memory slots (campaign ID in the save + region fingerprint fallback)."""

from __future__ import annotations

import json
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from campaign_data.launcher import campaign_slots as cs


def world(turn: int, owners: dict[str, str], *, campaign: str = "main_attila", player: str = "mk_fact_france") -> dict:
    by_fac: dict[str, list[str]] = {}
    for region, fac in owners.items():
        by_fac.setdefault(fac, []).append(region)
    return {"turn": turn, "campaign_name": campaign, "player_faction": player,
            "factions": [{"key": f, "regions": regs} for f, regs in by_fac.items()]}


BASE = {f"r{i}": f"f{i % 7}" for i in range(60)}


def conquered(n: int, by: str) -> dict[str, str]:
    owners = dict(BASE)
    for i in range(n):
        owners[f"r{i}"] = by
    return owners


class FakeGame:
    """The ID lives 'in the save': each save dict carries its own saved value."""

    def __init__(self) -> None:
        self.saved_id: str | None = None

    def read(self) -> str | None:
        return self.saved_id

    def write(self, value: str) -> bool:
        self.saved_id = value
        return True


class CampaignSlotTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "profile"
        self.ids = iter(f"id{i}" for i in range(100))

    def resolve(self, state: dict, game: FakeGame) -> dict:
        return cs.resolve_campaign(self.folder, state, game.read, game.write, new_id=lambda: next(self.ids))

    def write_memory(self, text: str) -> None:
        (self.folder / "memory").mkdir(parents=True, exist_ok=True)
        (self.folder / "memory" / "mk_fact_england.json").write_text(json.dumps({"note": text}), encoding="utf-8")

    def memory(self) -> str:
        return json.loads((self.folder / "memory" / "mk_fact_england.json").read_text(encoding="utf-8"))["note"]

    def test_restart_same_faction_and_return_to_turn_20_save(self) -> None:
        # Campaign A (France) to turn 20; the save made there carries A's ID.
        save_a = FakeGame()
        first = self.resolve(world(1, BASE), save_a)
        self.assertEqual(first["how"], "new")
        self.write_memory("A memories")
        self.assertEqual(save_a.saved_id, first["campaign_id"])

        # Restart as France (new game: no ID in it), play to turn 10.
        save_b = FakeGame()
        second = self.resolve(world(1, BASE), save_b)
        self.assertNotEqual(second["campaign_id"], first["campaign_id"])
        self.assertTrue(second["swapped"])
        self.assertFalse((self.folder / "memory").exists())  # B starts clean; A is parked, not deleted
        self.write_memory("B memories")

        # Back to A's turn-20 save -> A's memory, B parked.
        back = self.resolve(world(20, conquered(15, "mk_fact_france")), save_a)
        self.assertEqual((back["campaign_id"], back["how"]), (first["campaign_id"], "saved_id"))
        self.assertEqual(self.memory(), "A memories")
        # And back to B again.
        again = self.resolve(world(10, conquered(5, "f3")), save_b)
        self.assertEqual(again["campaign_id"], second["campaign_id"])
        self.assertEqual(self.memory(), "B memories")

    def test_fingerprint_fallback_picks_the_matching_campaign(self) -> None:
        game_a, game_b = FakeGame(), FakeGame()
        a = self.resolve(world(1, BASE), game_a)["campaign_id"]
        cs.record_fingerprint(self.folder, world(12, conquered(20, "mk_fact_france")))
        self.write_memory("A memories")
        b = self.resolve(world(1, BASE), game_b)["campaign_id"]
        cs.record_fingerprint(self.folder, world(12, conquered(20, "f2")))
        self.write_memory("B memories")

        # A save of campaign A without an ID (e.g. made before the ID was written), at turn 13.
        result = self.resolve(world(13, conquered(21, "mk_fact_france")), FakeGame())
        self.assertEqual((result["campaign_id"], result["how"]), (a, "fingerprint"))
        self.assertEqual(self.memory(), "A memories")
        self.assertNotEqual(a, b)

    def test_unclear_fingerprint_starts_a_new_campaign(self) -> None:
        self.resolve(world(1, BASE), FakeGame())
        cs.record_fingerprint(self.folder, world(5, BASE))
        self.write_memory("A memories")
        self.resolve(world(1, BASE), FakeGame())
        cs.record_fingerprint(self.folder, world(5, BASE))  # identical worlds: impossible to tell apart
        result = self.resolve(world(6, BASE), FakeGame())
        self.assertEqual(result["how"], "new")
        self.assertFalse((self.folder / "memory").exists())

    def test_existing_memory_is_adopted_on_first_run_for_the_same_campaign(self) -> None:
        self.write_memory("old memories")
        (self.folder / "campaign_memory.json").write_text(
            json.dumps({"campaign": "main_attila", "player": "mk_fact_france"}), encoding="utf-8")
        game = FakeGame()
        result = self.resolve(world(7, BASE), game)
        self.assertEqual(result["how"], "adopted_existing_memory")
        self.assertEqual(self.memory(), "old memories")
        self.assertEqual(game.saved_id, result["campaign_id"])

    def test_bridge_failure_never_breaks_attaching(self) -> None:
        def boom() -> str:
            raise TimeoutError("bridge")

        result = cs.resolve_campaign(self.folder, world(1, BASE), boom, lambda _v: False, new_id=lambda: "x")
        self.assertEqual((result["campaign_id"], result["id_in_save"]), ("x", False))

    def test_failed_or_interrupted_import_recovers_both_slots(self) -> None:
        for error in (PermissionError, KeyboardInterrupt):
            with self.subTest(error=error):
                a, b = FakeGame(), FakeGame()
                self.resolve(world(1, BASE), a)
                self.write_memory("A memories")
                self.resolve(world(1, BASE), b)
                self.write_memory("B memories")
                parked_a = self.folder / "campaigns" / a.saved_id
                rename = Path.rename

                def fail_import(path: Path, target: Path) -> Path:
                    if path == parked_a / "fingerprints.json":
                        raise error("import interrupted while restoring A")
                    return rename(path, target)

                with mock.patch.object(Path, "rename", fail_import), self.assertRaises(error):
                    self.resolve(world(1, BASE), a)
                self.assertEqual(cs.load_index(self.folder)["active"], b.saved_id)
                self.assertEqual((self.folder / cs.SWAP_FILE).exists(), error is KeyboardInterrupt)
                self.assertEqual(self.memory(), "A memories" if error is KeyboardInterrupt else "B memories")

                self.resolve(world(1, BASE), b)
                self.assertEqual(self.memory(), "B memories")
                self.assertFalse((self.folder / cs.SWAP_FILE).exists())
                self.resolve(world(1, BASE), a)
                self.assertEqual(self.memory(), "A memories")

    def test_locked_index_does_not_assign_a_new_game_id_or_orphan_active_data(self) -> None:
        a, b = FakeGame(), FakeGame()
        self.resolve(world(1, BASE), a)
        self.write_memory("A memories")
        write_json = cs._write_json

        def locked(path: Path, data: dict) -> None:
            if path.name == cs.INDEX_FILE:
                raise PermissionError("index file locked")
            write_json(path, data)

        with mock.patch.object(cs, "_write_json", locked), self.assertRaises(PermissionError):
            self.resolve(world(1, BASE), b)
        self.assertIsNone(b.saved_id)
        self.assertEqual(cs.load_index(self.folder)["active"], a.saved_id)
        self.assertEqual(self.memory(), "A memories")
        self.assertFalse((self.folder / cs.SWAP_FILE).exists())

    def test_corrupt_index_does_not_replace_existing_slot_data(self) -> None:
        a, b = FakeGame(), FakeGame()
        self.resolve(world(1, BASE), a)
        self.write_memory("A memories")
        index = self.folder / cs.INDEX_FILE
        index.write_text('{"active":', encoding="utf-8")
        with self.assertRaises(ValueError):
            self.resolve(world(1, BASE), b)
        self.assertIsNone(b.saved_id)
        self.assertEqual(self.memory(), "A memories")
        self.assertEqual(index.read_text(encoding="utf-8"), '{"active":')

    def test_bad_id_or_id_for_another_player_never_uses_an_existing_slot(self) -> None:
        a = FakeGame()
        self.resolve(world(1, BASE), a)
        self.write_memory("French campaign")
        for value in (a.saved_id, "..", "aux"):
            with self.subTest(value=value):
                game = FakeGame()
                game.saved_id = value
                result = self.resolve(world(1, BASE, player="mk_fact_england"), game)
                self.assertEqual(result["how"], "new")
                self.assertNotEqual(result["campaign_id"], value)
                self.assertEqual(game.saved_id, result["campaign_id"])
        self.resolve(world(1, BASE), a)
        self.assertEqual(self.memory(), "French campaign")

    def test_missing_or_invalid_fingerprint_does_not_discard_usable_state(self) -> None:
        game = FakeGame()
        cid = self.resolve(world(5, BASE), game)["campaign_id"]
        cs.record_fingerprint(self.folder, world(5, {}))
        self.assertEqual(cs.match_by_fingerprint(self.folder, world(6, BASE), [cid], cid), (cid, {cid: 1.0}))
        cs._write_json(self.folder / "fingerprints.json", {"5": cs.region_fingerprint(world(5, BASE)), "6": [None]})
        self.assertEqual(cs.match_by_fingerprint(self.folder, world(6, BASE), [cid], cid), (cid, {cid: 1.0}))
        self.assertEqual(cs.match_by_fingerprint(self.folder, world(4, BASE), [cid], cid), (None, {}))
        self.assertEqual(cs.match_by_fingerprint(self.folder, world(6, {}), [cid], cid), (None, {cid: 0.0}))

    def test_fingerprint_score_and_margin_include_exact_thresholds(self) -> None:
        owners = dict(list(BASE.items())[:20])
        a, b = FakeGame(), FakeGame()
        cid_a = self.resolve(world(1, dict(list(owners.items())[:19])), a)["campaign_id"]
        cid_b = self.resolve(world(1, dict(list(owners.items())[:18])), b)["campaign_id"]
        self.assertEqual(
            cs.match_by_fingerprint(self.folder, world(2, owners), [cid_a, cid_b], cid_b),
            (cid_a, {cid_a: 0.95, cid_b: 0.90}),
        )
        self.assertEqual(
            cs.match_by_fingerprint(self.folder, world(2, owners), [cid_b], cid_b),
            (cid_b, {cid_b: 0.90}),
        )

    def test_fingerprints_are_compact_and_capped(self) -> None:
        for t in range(1, cs.MAX_FINGERPRINT_TURNS + 10):
            cs.record_fingerprint(self.folder, world(t, BASE))
        prints = json.loads((self.folder / "fingerprints.json").read_text(encoding="utf-8"))
        self.assertEqual(len(prints), cs.MAX_FINGERPRINT_TURNS)
        self.assertTrue(all(len(h) == 8 for h in prints[str(cs.MAX_FINGERPRINT_TURNS + 9)]))


if __name__ == "__main__":
    unittest.main()
