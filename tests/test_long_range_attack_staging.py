"""A land attack on a distant city is sent to the game as an attack, not as a walk to coordinates."""

from __future__ import annotations

import array
import unittest

from ai_agent.faction_ai import executor
from ai_agent.faction_ai import terrain_map as tm


def _open_land_map(width: int = 80, height: int = 40) -> tm.TerrainMap:
    plain = tm.build_raw_tile(cgt=tm.CGT_GRASSLAND, land_passable=True)
    return tm.TerrainMap(width, height, array.array("H", [plain] * (width * height)))


def _make_briefing(army_xy: tuple[int, int], target_xy: tuple[int, int], *, is_besieging: bool = False,
                   is_navy: bool = False, is_at_sea: bool = False) -> dict:
    return {
        "turn": 25,
        "our_faction": {
            "key": "rom_fact_gondor",
            "treasury": 5000,
            "at_war_with": ["rom_fact_mordor"],
            "armies": [
                {
                    "cqi": 683,
                    "force_cqi": 321,
                    "name": "Angbor",
                    "x": army_xy[0],
                    "y": army_xy[1],
                    "stance": "DEFAULT",
                    "movement_remaining_pct": 100,
                    "can_move": True,
                    "unit_count": 16,
                    "is_navy": is_navy,
                    "is_at_sea": is_at_sea,
                    "is_besieging": is_besieging,
                    "besieging_region_key": "rom_reg_anorien_cair_andros" if is_besieging else None,
                    "siege": {"can_assault": True} if is_besieging else {},
                    "units": [{"idx": 0, "key": "gon_citadel_guard"}],
                }
            ],
            "regions": [],
        },
        "notable_factions": [
            {
                "key": "rom_fact_mordor",
                "nearby_regions": [
                    {
                        "key": "rom_reg_anorien_cair_andros",
                        "x": target_xy[0],
                        "y": target_xy[1],
                        "is_walled": False,
                        "garrison_units": 6,
                        "has_port": True,
                    }
                ],
                "nearby_armies": [],
            }
        ],
    }


class TestLongRangeAttack(unittest.TestCase):
    def test_a_city_attack_is_the_game_order_from_any_distance(self) -> None:
        orders = [{"type": "attack_settlement", "cqi": 683, "target_region_key": "rom_reg_anorien_cair_andros"}]
        for x, terrain in ((45, _open_land_map()), (5, _open_land_map()), (5, None)):
            with self.subTest(x=x, terrain=terrain is not None):
                valid, rejected = executor.validate_orders(orders, _make_briefing((x, 20), (65, 20)), terrain_map=terrain)
                self.assertEqual((rejected, [o["type"] for o in valid]), ([], ["attack_settlement"]))
                actions = executor.build_state_writer_batches(valid, "rom_fact_gondor", mid_turn=True)[0]["actions"]
                self.assertEqual(actions[0]["type"], "attack")
                self.assertEqual(actions[0]["target_region_key"], "rom_reg_anorien_cair_andros")


if __name__ == "__main__":
    unittest.main()
