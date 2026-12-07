"""Unit tests for long-range land attack_settlement A* auto-staging in executor.py."""

from __future__ import annotations

import array
import math
import unittest

from ai_agent.faction_ai import config, executor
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


class TestLongRangeAttackStaging(unittest.TestCase):
    def test_long_range_land_attack_routes_as_astar_move_to_staging_ring(self) -> None:
        tmap = _open_land_map(80, 40)
        briefing = _make_briefing((5, 20), (65, 20))  # 60 tiles away
        orders = [{"type": "attack_settlement", "cqi": 683, "target_region_key": "rom_reg_anorien_cair_andros"}]
        valid, rejected = executor.validate_orders(orders, briefing, terrain_map=tmap)
        self.assertEqual(rejected, [])
        self.assertEqual(len(valid), 1)
        self.assertEqual(valid[0]["type"], "move_army")
        self.assertEqual(valid[0]["routed_from_attack_settlement"], "rom_reg_anorien_cair_andros")
        self.assertTrue(valid[0]["waypoints"])
        low, high = config.HOSTILE_SETTLEMENT_STAGING_RING
        dist_to_city = math.hypot(valid[0]["x"] - 65, valid[0]["y"] - 20)
        self.assertGreaterEqual(dist_to_city, low - 0.01)
        self.assertLessEqual(dist_to_city, high + 0.01)

    def test_short_range_land_attack_stays_attack_settlement(self) -> None:
        tmap = _open_land_map(80, 40)
        briefing = _make_briefing((45, 20), (65, 20))  # 20 tiles away (< 30)
        orders = [{"type": "attack_settlement", "cqi": 683, "target_region_key": "rom_reg_anorien_cair_andros"}]
        valid, rejected = executor.validate_orders(orders, briefing, terrain_map=tmap)
        self.assertEqual(rejected, [])
        self.assertEqual(len(valid), 1)
        self.assertEqual(valid[0]["type"], "attack_settlement")

    def test_missing_terrain_map_falls_back_to_raw_attack_settlement(self) -> None:
        briefing = _make_briefing((5, 20), (65, 20))
        orders = [{"type": "attack_settlement", "cqi": 683, "target_region_key": "rom_reg_anorien_cair_andros"}]
        valid, rejected = executor.validate_orders(orders, briefing, terrain_map=None)
        self.assertEqual(rejected, [])
        self.assertEqual(len(valid), 1)
        self.assertEqual(valid[0]["type"], "attack_settlement")

    def test_blocked_land_path_falls_back_to_raw_attack_settlement(self) -> None:
        tmap = _open_land_map(80, 40)
        wall = tm.build_raw_tile(cgt=tm.CGT_MOUNTAIN, land_passable=False)
        for y in range(40):
            tmap.tiles[y * 80 + 35] = wall
        briefing = _make_briefing((5, 20), (65, 20))
        orders = [{"type": "attack_settlement", "cqi": 683, "target_region_key": "rom_reg_anorien_cair_andros"}]
        valid, rejected = executor.validate_orders(orders, briefing, terrain_map=tmap)
        self.assertEqual(rejected, [])
        self.assertEqual(len(valid), 1)
        self.assertEqual(valid[0]["type"], "attack_settlement")


if __name__ == "__main__":
    unittest.main()
