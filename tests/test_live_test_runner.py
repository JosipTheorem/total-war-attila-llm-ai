"""Offline tests for campaign_data/live_test/run_live_test.py (nothing is launched)."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("run_live_test", REPO_ROOT / "campaign_data" / "live_test" / "run_live_test.py")
rlt = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
sys.modules["run_live_test"] = rlt  # dataclasses need the module registered before it runs
_spec.loader.exec_module(rlt)


class LiveTestRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.steam = self.enterContext(mock.patch.object(rlt.lc_mod, "is_process_running", return_value=True))
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.save_dir = root / "saves"
        self.game_root = root / "game"
        self.save_dir.mkdir()
        self.game_root.mkdir()
        (self.game_root / "Attila.exe").write_bytes(b"")
        (self.save_dir / "AI_VANILLA_AKSUM.save").write_bytes(b"save")

    def plan(self, *argv: str):
        return rlt.build_plan(rlt.parse_args(list(argv)), save_dir=self.save_dir, game_root=self.game_root)

    def test_missing_steam_stops_before_writing_or_launching(self):
        plan = self.plan("--world", "vanilla")
        plan.run_dir = self.game_root / "output"
        self.steam.return_value = False
        with mock.patch.object(rlt, "build_plan", return_value=plan), mock.patch.object(rlt.subprocess, "Popen") as start:
            self.assertEqual(rlt.main(["--world", "vanilla", "--dry-run"]), 2)
            self.assertEqual(rlt.main(["--world", "vanilla", "--fresh"]), 2)
        start.assert_not_called()
        self.assertFalse(plan.run_dir.exists())
        self.assertFalse((self.game_root / "used_mods.txt").exists())

    def test_preexisting_disposable_save_and_unsafe_label_refused(self):
        save = self.plan("--world", "vanilla").disposable_save
        save.write_bytes(b"keep")
        self.assertTrue(self.plan("--world", "vanilla").problems)
        self.assertEqual(save.read_bytes(), b"keep")
        self.assertTrue(self.plan("--world", "vanilla", "--label", "../outside").problems)

    def test_summary_reads_nested_actions_and_ignores_pending_batches(self):
        actions = [{"type": "recruit_unit", "ok": True, "message": "queued"},
                   {"type": "construct_building", "ok": False, "message": "blocked"}]
        self.assertEqual(rlt._action_summary([{"actions": actions}, {"status": "queued"}]), actions)

    def test_restore_absence_and_check_other_backups_after_failure(self):
        auto = self.save_dir / "auto_save.save"
        quick = self.save_dir / "Quick Save.save"
        mods = self.game_root / "used_mods.txt"
        backup = self.game_root / "backup"
        auto.write_bytes(b"original")
        mods.write_bytes(b"mod list")
        hashes = rlt._backup_protected(self.save_dir, self.game_root, backup, "test")
        (backup / auto.name).write_bytes(b"corrupt")
        quick.write_bytes(b"test quicksave")
        mods.write_bytes(b"")
        with self.assertRaisesRegex(RuntimeError, "Backup checksum mismatch"):
            rlt._restore_protected(self.save_dir, self.game_root, backup, hashes, "test")
        self.assertEqual(auto.read_bytes(), b"original")
        self.assertFalse(quick.exists())
        self.assertEqual(mods.read_bytes(), b"mod list")

    def test_preset_resolves_without_problems(self) -> None:
        plan = self.plan("--world", "vanilla", "--fresh")
        self.assertEqual(plan.problems, [])
        self.assertEqual(plan.player_faction, "att_fact_axum")
        self.assertEqual(len(plan.factions), 4)
        self.assertEqual(plan.used_mods, "empty")
        self.assertEqual(plan.ai.agent, rlt.config.AGENT)
        self.assertEqual(plan.disposable_save.parent, self.save_dir)
        self.assertNotEqual(plan.disposable_save.name, "AI_VANILLA_AKSUM.save")  # the base save is never played

    def test_overrides_and_app_default_model(self) -> None:
        plan = self.plan("--world", "vanilla", "--factions", "att_fact_a, att_fact_b", "--agent", "claude",
                         "--thinking", "low", "--max-steps", "1", "--label", "mine")
        self.assertEqual(plan.factions, ("att_fact_a", "att_fact_b"))
        self.assertEqual((plan.ai.agent, plan.ai.model, plan.ai.thinking), ("claude", None, "low"))
        self.assertEqual(plan.max_steps, 1)
        self.assertEqual(plan.run_dir.name, "mine")

    def test_native_baseline_and_comparison_options(self) -> None:
        plan = self.plan("--world", "vanilla", "--native", "--factions", "att_fact_western_roman_empire",
                         "--agent", "ollama", "--export-final-save", "COMPARE_WRE_NATIVE.save")
        self.assertEqual(plan.problems, [])  # no LLM checks in native mode (ollama without model is fine)
        self.assertTrue(plan.native)
        self.assertTrue(plan.directed_movement)  # on by default, like the app
        self.assertEqual(plan.export_final_save, "COMPARE_WRE_NATIVE.save")
        llm = self.plan("--world", "vanilla", "--imperial-mode", "hybrid", "--no-directed-movement")
        self.assertEqual((llm.imperial_mode, llm.directed_movement), ("hybrid", False))
        bad = self.plan("--world", "vanilla", "--export-final-save", "..\\x.txt")
        self.assertTrue(any("--export-final-save" in p for p in bad.problems))

    def test_export_never_overwrites_an_existing_save(self) -> None:
        plan = self.plan("--world", "vanilla", "--export-final-save", "AI_VANILLA_AKSUM.save")
        ckpts = Path(self.tmp.name) / "ckpt"
        ckpts.mkdir()
        (ckpts / "turn_050.save").write_bytes(b"final")
        out = Path(rlt._export_final_save(plan, ckpts, self.save_dir))
        self.assertEqual((self.save_dir / "AI_VANILLA_AKSUM.save").read_bytes(), b"save")  # untouched
        self.assertEqual(out.read_bytes(), b"final")
        self.assertNotEqual(out.name, "AI_VANILLA_AKSUM.save")

    def test_problems_are_reported(self) -> None:
        plan = self.plan("--world", "vanilla", "--base-save", "missing.save", "--agent", "ollama",
                         "--factions", "att_fact_axum", "--used-mods", "nope.txt")
        joined = " | ".join(plan.problems)
        for expected in ("Base save not found", "needs --model", "cannot also be an LLM faction", "--used-mods file"):
            self.assertIn(expected, joined)

    def test_fresh_and_restore_latest_are_exclusive(self) -> None:
        with self.assertRaises(SystemExit):
            rlt.parse_args(["--world", "vanilla", "--fresh", "--restore-latest"])

    def test_dry_run_launches_nothing(self) -> None:
        ready = self.plan("--world", "vanilla")
        with mock.patch.object(rlt, "build_plan", return_value=ready), \
             mock.patch.object(rlt, "run") as run, mock.patch.object(rlt.subprocess, "Popen") as popen:
            self.assertEqual(rlt.main(["--world", "vanilla", "--dry-run"]), 0)
        run.assert_not_called()
        popen.assert_not_called()

    def test_refuses_when_attila_is_already_running(self) -> None:
        plan = self.plan("--world", "vanilla")
        plan.run_dir = Path(self.tmp.name) / "run"
        with mock.patch.object(rlt.lc_mod, "is_attila_running", return_value=True), \
             mock.patch.object(rlt, "_kill_attila") as kill, mock.patch.object(rlt.subprocess, "Popen") as popen:
            self.assertEqual(rlt.run(plan, kill_running=False), 2)
        kill.assert_not_called()
        popen.assert_not_called()
        self.assertFalse(plan.run_dir.exists())  # nothing touched


if __name__ == "__main__":
    unittest.main()
