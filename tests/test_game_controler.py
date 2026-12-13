"""Offline unit tests for game_controler/start_game_continue and game_controler/end_turn."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from game_controler.start_game_continue import launch_continue as lc  # noqa: E402
from game_controler.end_turn import end_turn as et  # noqa: E402


def _make_fake_game_env(root: Path) -> tuple[Path, Path]:
    game_root = root / "game"
    save_dir = root / "saves"
    workshop_dir = root / "workshop" / "1934544571"
    (game_root / "data" / "campaigns" / "main_attila" / "mods" / "state_reader").mkdir(parents=True)
    (game_root / "data" / "campaigns" / "main_attila" / "mods" / "state_writer").mkdir(parents=True)
    (game_root / "TWASE").mkdir(parents=True)
    save_dir.mkdir(parents=True)
    workshop_dir.mkdir(parents=True)

    (game_root / "Attila.exe").write_bytes(b"MZ")
    (game_root / "winmm.dll").write_bytes(b"TWASE")
    (game_root / "TWASE" / "TWASE.dll").write_bytes(b"TWASE")
    (game_root / "state_writer.dll").write_bytes(b"SW")
    (game_root / "steam_appid.txt").write_text("325610\n", encoding="utf-8")
    (game_root / "data" / "campaigns" / "main_attila" / "mods" / "state_reader" / "scripting.lua").write_text("-- r", encoding="utf-8")
    (game_root / "data" / "campaigns" / "main_attila" / "mods" / "state_writer" / "scripting.lua").write_text("-- w", encoding="utf-8")

    pack_path = workshop_dir / "1-1212scripts.pack"
    pack_path.write_bytes(b"PFH4")
    (game_root / "used_mods.txt").write_text(
        f'add_working_directory "{workshop_dir.as_posix()}";\nmod "1-1212scripts.pack";\n',
        encoding="utf-8",
    )

    older = save_dir / "old_campaign.save"
    newer = save_dir / "auto_save.save"
    older.write_bytes(b"OLD")
    newer.write_bytes(b"NEW")
    os.utime(older, (1000, 1000))
    os.utime(newer, (2000, 2000))
    return game_root, save_dir


class TestLaunchContinue(unittest.TestCase):
    def test_parse_used_mods_and_detect_missing_pack(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            game_root, _ = _make_fake_game_env(Path(td))
            parsed = lc.parse_used_mods(game_root / "used_mods.txt", game_root)
            self.assertTrue(parsed["valid"])
            self.assertEqual(parsed["mods"], ["1-1212scripts.pack"])
            self.assertEqual(parsed["missing_directories"], [])
            self.assertEqual(parsed["missing_packs"], [])

            # Missing pack must mark valid=False without mutating files
            (game_root / "used_mods.txt").write_text(
                parsed["path"] and 'mod "missing_pack.pack";\n',
                encoding="utf-8",
            )
            bad = lc.parse_used_mods(game_root / "used_mods.txt", game_root)
            self.assertFalse(bad["valid"])
            self.assertEqual(bad["missing_packs"], ["missing_pack.pack"])

            # Vanilla (empty used_mods.txt) is valid only when allow_empty=True.
            (game_root / "used_mods.txt").write_text("", encoding="utf-8")
            self.assertFalse(lc.parse_used_mods(game_root / "used_mods.txt", game_root)["valid"])
            self.assertTrue(lc.parse_used_mods(game_root / "used_mods.txt", game_root, allow_empty=True)["valid"])

    def test_find_latest_save_and_build_command(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            game_root, save_dir = _make_fake_game_env(Path(td))
            latest = lc.find_latest_save(save_dir)
            self.assertEqual(latest.name, "auto_save.save")

            spaced = save_dir / "Kingdom of England 1212 AD .save"
            spaced.write_bytes(b"SP")
            os.utime(spaced, (3000, 3000))
            self.assertEqual(lc.find_latest_save(save_dir).name, "Kingdom of England 1212 AD .save")

            explicit = lc.find_latest_save(save_dir, save_name="old_campaign")
            self.assertEqual(explicit.name, "old_campaign.save")

            with self.assertRaises(ValueError):
                lc.find_latest_save(save_dir, save_name="../escape.save")

            argv = lc.build_launch_command(game_root, latest)
            self.assertEqual(
                argv,
                [
                    str(game_root / "Attila.exe"),
                    "game_startup_mode",
                    "campaign_load",
                    "auto_save.save",
                    ";",
                    "used_mods.txt;",
                ],
            )

    def test_no_steam_refuses_launch_before_clearing_commands(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(lc, "is_process_running", return_value=False):
            game, saves = _make_fake_game_env(Path(td))
            cmd = game / "command.json"
            cmd.write_bytes(b"keep")
            start = mock.Mock()
            with self.assertRaisesRegex(RuntimeError, "Start Steam"):
                lc.start_game_continue(game_root=game, save_dir=saves, command_path=cmd,
                                       clear_stale_command=True, popen_fn=start)
            self.assertEqual(cmd.read_bytes(), b"keep")
            start.assert_not_called()

    def test_dry_run_never_spawns_or_writes_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            game_root, save_dir = _make_fake_game_env(root)
            cmd_path = root / "sw" / "command.json"
            res_path = root / "sw" / "result.json"
            popen_mock = mock.Mock()

            with mock.patch.object(lc, "is_attila_running", return_value=False), mock.patch.object(
                lc, "is_process_running", return_value=True
            ):
                out = lc.start_game_continue(
                    game_root=game_root,
                    save_dir=save_dir,
                    dry_run=True,
                    command_path=cmd_path,
                    result_path=res_path,
                    popen_fn=popen_mock,
                )

            self.assertEqual(out["mode"], "dry_run")
            self.assertEqual(out["target_save"]["name"], "auto_save.save")
            self.assertEqual(out["mods"], ["1-1212scripts.pack"])
            popen_mock.assert_not_called()
            self.assertFalse(cmd_path.exists())

    def test_refuses_duplicate_instance_unless_reuse_running(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            game_root, save_dir = _make_fake_game_env(root)
            with mock.patch.object(lc, "is_attila_running", return_value=True), mock.patch.object(
                lc, "is_process_running", return_value=True
            ):
                with self.assertRaises(RuntimeError):
                    lc.start_game_continue(
                        game_root=game_root,
                        save_dir=save_dir,
                        dry_run=False,
                        wait=False,
                        reuse_running=False,
                    )

                reused = lc.start_game_continue(
                    game_root=game_root,
                    save_dir=save_dir,
                    dry_run=False,
                    wait=False,
                    reuse_running=True,
                )
                self.assertEqual(reused["mode"], "reused_running")

    def test_is_process_running_retries_and_survives_tasklist_timeout(self) -> None:
        calls = 0

        def fake_run(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise subprocess.TimeoutExpired(cmd="tasklist", timeout=15)
            return subprocess.CompletedProcess(args="tasklist", returncode=0, stdout="Attila.exe   1234 Console", stderr="")

        with mock.patch.object(lc.subprocess, "run", side_effect=fake_run):
            self.assertTrue(lc.is_process_running("Attila.exe"))
        self.assertEqual(calls, 2)

        with mock.patch.object(
            lc.subprocess,
            "run",
            side_effect=subprocess.TimeoutExpired(cmd="tasklist", timeout=15),
        ):
            self.assertTrue(lc.is_process_running("Attila.exe"))

    def test_wait_for_campaign_ready_retries_until_model_is_loaded(self) -> None:
        # Live 2 Dec 2026: a version command written right after launch ran on the first tick and
        # reported turn_number as "function: 57BE7650".
        with tempfile.TemporaryDirectory() as td:
            sw_dir = Path(td) / "sw"
            sw_dir.mkdir()
            cmd_path, res_path = sw_dir / "command.json", sw_dir / "result.json"
            orig_write = lc.sw_write.write_command
            turns = iter(["function: 57BE7650", 3])
            written = []

            def _write_and_respond(cmd: dict, path: Path) -> Path:
                p = orig_write(cmd, path)
                written.append(cmd["command_id"])
                payload = {"command_id": cmd["command_id"], "status": "executed",
                           "native": {"status": {"ok": True}}, "after": {"turn_number": next(turns)}}
                (sw_dir / "results" / f"{cmd['command_id']}.json").write_text(json.dumps(payload), encoding="utf-8")
                return p

            with mock.patch.object(lc.sw_write, "write_command", side_effect=_write_and_respond), \
                    mock.patch.object(lc, "READY_RETRY_DELAY_S", 0.0):
                ready = lc.wait_for_campaign_ready(
                    timeout_s=30.0, command_path=cmd_path, result_path=res_path, verify_state_reader=False,
                )
            self.assertEqual(ready["state_writer"]["turn_number"], 3)
            self.assertEqual(len(written), 2)

    def test_wait_for_campaign_ready_and_early_exit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sw_dir = root / "sw"
            sr_dir = root / "sr"
            sw_dir.mkdir()
            sr_dir.mkdir()
            cmd_path = sw_dir / "command.json"
            res_path = sw_dir / "result.json"

            # Early process exit fails fast
            exited_proc = mock.Mock()
            exited_proc.poll.return_value = -1073741819
            exited_proc.returncode = -1073741819
            with self.assertRaises(RuntimeError):
                lc.wait_for_campaign_ready(
                    timeout_s=2.0,
                    command_path=cmd_path,
                    result_path=res_path,
                    state_reader_dir=sr_dir,
                    process=exited_proc,
                )

            # Ready response from state_writer + state_reader
            alive_proc = mock.Mock()
            alive_proc.poll.return_value = None

            orig_write = lc.sw_write.write_command

            def _fake_write_and_respond(cmd: dict, path: Path) -> Path:
                p = orig_write(cmd, path)
                payload = {
                    "command_id": cmd["command_id"],
                    "status": "executed",
                    "native": {"loaded": True, "status": {"ok": True}},
                    "after": {
                        "turn_number": 7,
                        "is_player_turn": True,
                        "active_phase": "FactionTurnStart",
                        "active_faction": "mk_fact_england",
                        "button_end_turn": {"found": True, "visible": True, "interactive": True, "current_state": "active"},
                    },
                }
                (sw_dir / "results" / f"{cmd['command_id']}.json").write_text(
                    json.dumps(payload), encoding="utf-8"
                )
                return p

            fake_reader_state = {
                "request_id": "abc",
                "campaign_name": "main_attila",
                "turn": 7,
                "season": 1,
                "is_player_turn": True,
                "player_faction": "mk_fact_england",
                "factions": [{"key": "mk_fact_england", "is_human": True}, {"key": "mk_fact_wales", "is_human": False}],
                "pending_battle": {"is_active": False},
                "elapsed_ms": 250,
            }

            with mock.patch.object(lc.sw_write, "write_command", side_effect=_fake_write_and_respond):
                ready = lc.wait_for_campaign_ready(
                    timeout_s=3.0,
                    command_path=cmd_path,
                    result_path=res_path,
                    state_reader_dir=sr_dir,
                    process=alive_proc,
                    read_state_fn=lambda: fake_reader_state,
                )

            self.assertTrue(ready["ready"])
            self.assertEqual(ready["state_writer"]["turn_number"], 7)
            self.assertEqual(ready["state_reader"]["player_faction"], "mk_fact_england")
            self.assertEqual(ready["state_reader"]["active_factions_count"], 2)

    def test_real_game_root_dry_run_if_installed(self) -> None:
        if not lc.DEFAULT_GAME_ROOT.is_dir() or not lc.default_save_dir().is_dir():
            self.skipTest("Attila game root or save_games not present on this machine")
        out = lc.start_game_continue(dry_run=True)
        self.assertEqual(out["mode"], "dry_run")
        self.assertTrue(out["environment"]["exe_exists"])
        self.assertTrue(out["environment"]["steam_appid_ok"])
        self.assertTrue(out["environment"]["used_mods"]["valid"])
        self.assertGreater(out["mod_count"], 0)

    def test_detect_game_root_prefers_env_and_steam_library_vdf(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            steam = root / "Steam"
            lib2 = root / "SteamLibrary"
            attila = lib2 / "steamapps" / "common" / "Total War Attila"
            (steam / "steamapps").mkdir(parents=True)
            attila.mkdir(parents=True)
            (attila / "Attila.exe").write_bytes(b"MZ")
            vdf_lib2 = str(lib2).replace("\\", "\\\\")
            (steam / "steamapps" / "libraryfolders.vdf").write_text(
                f'"libraryfolders"\n{{\n\t"0"\n\t{{\n\t\t"path"\t\t"{vdf_lib2}"\n\t}}\n}}\n',
                encoding="utf-8",
            )
            fake_winreg = mock.MagicMock()
            fake_winreg.OpenKey.return_value.__enter__.return_value = object()
            fake_winreg.QueryValueEx.return_value = (str(steam), 1)
            with mock.patch.dict(os.environ, {"ATTILA_GAME_ROOT": ""}, clear=False):
                with mock.patch.object(lc.os, "name", "nt"), mock.patch.dict(sys.modules, {"winreg": fake_winreg}):
                    libs = lc._steam_library_roots()
                    self.assertIn(steam, libs)
                    self.assertIn(lib2, libs)
                    self.assertEqual(lc.detect_game_root(), attila)
                with mock.patch.object(lc, "_steam_library_roots", return_value=[root / "missing"]):
                    self.assertEqual(lc.detect_game_root(), lc._FALLBACK_GAME_ROOT)
            custom_env = str(root / "CustomAttila")
            with mock.patch.dict(os.environ, {"ATTILA_GAME_ROOT": f'"{custom_env}"'}, clear=False):
                self.assertEqual(lc.detect_game_root(), Path(custom_env))


class TestEndTurn(unittest.TestCase):
    @staticmethod
    def _snap(
        *,
        turn: int = 7,
        is_player_turn: bool = True,
        state: str = "active",
        visible: bool = True,
        interactive: bool = True,
        found: bool = True,
        blocking_ui: list | None = None,
        pending_battle_active: bool = False,
    ) -> dict:
        return {
            "turn_number": turn,
            "is_player_turn": is_player_turn,
            "active_phase": "FactionTurnStart" if is_player_turn else "FactionTurnEnd",
            "active_faction": "mk_fact_england" if is_player_turn else "mk_fact_france",
            "button_end_turn": {
                "found": found,
                "id": "button_end_turn",
                "visible": visible,
                "interactive": interactive,
                "current_state": state,
            },
            "blocking_ui": blocking_ui or [],
            "visible_root_panels": [],
            "pending_battle": {"is_active": pending_battle_active},
        }

    def test_evaluate_end_turn_readiness_cases(self) -> None:
        ok, reason, _ = et.evaluate_end_turn_readiness(self._snap())
        self.assertTrue(ok)
        self.assertEqual(reason, "ready")
        ok_hover, reason_hover, _ = et.evaluate_end_turn_readiness(self._snap(state="hover"))
        self.assertTrue(ok_hover)
        self.assertEqual(reason_hover, "ready")

        for kwargs, expected_reason in (
            ({"is_player_turn": False}, "not_player_turn"),
            ({"pending_battle_active": True}, "pending_battle_active"),
            ({"blocking_ui": [{"id": "dilemma"}]}, "blocking_popup_visible"),
            ({"found": False}, "button_end_turn_not_found"),
            ({"visible": False}, "button_end_turn_not_visible"),
            ({"interactive": False}, "button_end_turn_not_interactive"),
            ({"state": "inactive"}, "button_end_turn_state_inactive"),
        ):
            ok, reason, _ = et.evaluate_end_turn_readiness(self._snap(**kwargs))
            self.assertFalse(ok)
            self.assertEqual(reason, expected_reason)

    def test_dry_run_reports_blocked_without_clicking(self) -> None:
        exec_mock = mock.Mock()
        out = et.run_end_turn(
            dry_run=True,
            is_running_fn=lambda: True,
            probe_fn=lambda _t: (self._snap(state="inactive"), {"status": "executed"}),
            execute_fn=exec_mock,
        )
        self.assertEqual(out["mode"], "dry_run")
        self.assertFalse(out["ready"])
        self.assertEqual(out["reason"], "button_end_turn_state_inactive")
        exec_mock.assert_not_called()

    def test_blocked_preflight_refuses_to_click(self) -> None:
        exec_mock = mock.Mock()
        out = et.run_end_turn(
            dry_run=False,
            is_running_fn=lambda: True,
            probe_fn=lambda _t: (self._snap(blocking_ui=[{"id": "dilemma"}]), {"status": "executed"}),
            execute_fn=exec_mock,
        )
        self.assertEqual(out["status"], "blocked")
        self.assertEqual(out["reason"], "blocking_popup_visible")
        exec_mock.assert_not_called()

    def test_happy_path_advances_turn_and_reads_new_state(self) -> None:
        probes = iter([
            (self._snap(turn=7, is_player_turn=True, state="active"), {"status": "executed"}),
            (self._snap(turn=7, is_player_turn=False, state="inactive"), {"status": "executed"}),
            (self._snap(turn=8, is_player_turn=True, state="active"), {"status": "executed"}),
        ])
        executed_cmds = []

        def _exec(cmd: dict) -> dict:
            executed_cmds.append(cmd)
            return {"command_id": cmd["command_id"], "status": "executed", "after": self._snap()}

        out = et.run_end_turn(
            dry_run=False,
            wait=True,
            timeout_s=5.0,
            poll_interval_s=0.01,
            is_running_fn=lambda: True,
            probe_fn=lambda _t: next(probes),
            execute_fn=_exec,
            read_state_fn=lambda: {"turn": 8, "is_player_turn": True, "player_faction": "mk_fact_england", "factions": []},
        )
        self.assertEqual(out["status"], "completed")
        self.assertEqual(out["start_turn"], 7)
        self.assertEqual(out["end_turn"], 8)
        self.assertTrue(out["is_player_turn"])
        self.assertEqual(out["state_summary"]["turn"], 8)
        self.assertEqual(len(executed_cmds), 1)
        self.assertEqual(executed_cmds[0]["actions"][0]["type"], "end_turn")

    def test_stops_safely_on_post_click_warning_popup(self) -> None:
        res = et.wait_for_next_turn(
            7,
            timeout_s=2.0,
            poll_interval_s=0.01,
            post_click_grace_s=0.0,
            is_running_fn=lambda: True,
            probe_fn=lambda _t: (
                self._snap(turn=7, is_player_turn=True, state="inactive", blocking_ui=[{"id": "end_turn_warning"}]),
                {"status": "executed"},
            ),
        )
        self.assertEqual(res["status"], "blocked_after_click")
        self.assertIn("end_turn_warning", res["reason"])

    def test_wait_allows_inactive_turn_end_transition_beyond_post_click_grace(self) -> None:
        probes = iter([
            (self._snap(turn=20, is_player_turn=True, state="inactive"), {"status": "executed"}),
            (self._snap(turn=20, is_player_turn=False, state="inactive"), {"status": "executed"}),
            (self._snap(turn=21, is_player_turn=True, state="active"), {"status": "executed"}),
        ])
        res = et.wait_for_next_turn(
            20,
            timeout_s=5.0,
            poll_interval_s=0.01,
            post_click_grace_s=0.0,
            inactive_grace_s=2.0,
            verify_state_reader=False,
            is_running_fn=lambda: True,
            probe_fn=lambda _t: next(probes),
        )
        self.assertEqual(res["status"], "completed")
        self.assertEqual(res["end_turn"], 21)

    def test_stops_safely_on_ai_turn_battle_interruption(self) -> None:
        res = et.wait_for_next_turn(
            7,
            timeout_s=2.0,
            poll_interval_s=0.01,
            is_running_fn=lambda: True,
            probe_fn=lambda _t: (
                self._snap(turn=7, is_player_turn=False, state="inactive", pending_battle_active=True),
                {"status": "executed"},
            ),
        )
        self.assertEqual(res["status"], "interrupted_during_ai_turn")
        self.assertEqual(res["reason"], "pending_battle_active")

    def test_fails_fast_if_attila_exits_during_wait(self) -> None:
        res = et.wait_for_next_turn(
            7,
            timeout_s=10.0,
            poll_interval_s=0.01,
            is_running_fn=lambda: False,
        )
        self.assertEqual(res["status"], "game_exited")

    def test_confirm_warning_opt_in_handles_only_end_turn_warning(self) -> None:
        # Still refuses non-warning dilemmas even with confirm_warning=True
        exec_mock = mock.Mock()
        out_dilemma = et.run_end_turn(
            dry_run=False,
            confirm_warning=True,
            is_running_fn=lambda: True,
            probe_fn=lambda _t: (self._snap(blocking_ui=[{"id": "dilemma"}]), {"status": "executed"}),
            execute_fn=exec_mock,
        )
        self.assertEqual(out_dilemma["status"], "blocked")
        exec_mock.assert_not_called()

        # When initial click pops up end_turn_warning, confirm_warning=True sends confirm click and waits for Turn 8
        probes = iter([
            (self._snap(turn=7, is_player_turn=True, state="active"), {"status": "executed"}),
            (self._snap(turn=7, is_player_turn=True, state="inactive", blocking_ui=[{"id": "end_turn_warning"}]), {"status": "executed"}),
            (self._snap(turn=7, is_player_turn=False, state="inactive"), {"status": "executed"}),
            (self._snap(turn=8, is_player_turn=True, state="active"), {"status": "executed"}),
        ])
        executed_cmds = []

        def _exec(cmd: dict) -> dict:
            executed_cmds.append(cmd)
            return {"command_id": cmd["command_id"], "status": "executed", "after": self._snap()}

        with mock.patch.object(et, "wait_for_next_turn") as wait_mock:
            wait_mock.side_effect = [
                {
                    "status": "blocked_after_click",
                    "reason": "blocking_popup_visible:end_turn_warning",
                    "start_turn": 7,
                },
                {
                    "status": "completed",
                    "start_turn": 7,
                    "end_turn": 8,
                    "is_player_turn": True,
                    "state_summary": {"turn": 8},
                },
            ]
            out = et.run_end_turn(
                dry_run=False,
                wait=True,
                confirm_warning=True,
                timeout_s=5.0,
                poll_interval_s=0.01,
                is_running_fn=lambda: True,
                probe_fn=lambda _t: next(probes),
                execute_fn=_exec,
                read_state_fn=lambda: {"turn": 8, "is_player_turn": True, "factions": []},
            )
        self.assertEqual(out["status"], "completed")
        self.assertTrue(out["confirmed_end_turn_warning"])
        self.assertEqual(len(executed_cmds), 2)
        self.assertTrue(executed_cmds[1]["actions"][0]["confirm_warning"])

    def test_auto_diplomacy_handles_dropdown_and_ally_attacked_mid_end_turn(self) -> None:
        probes = iter([
            (self._snap(turn=1, is_player_turn=True, state="active"), {"status": "executed"}),
            (self._snap(turn=1, is_player_turn=False, state="inactive", blocking_ui=[{"id": "diplomacy_dropdown"}]), {"status": "executed"}),
            (self._snap(turn=1, is_player_turn=False, state="inactive", blocking_ui=[{"id": "ally_attacked"}]), {"status": "executed"}),
            (self._snap(turn=2, is_player_turn=True, state="active"), {"status": "executed"}),
        ])
        executed_cmds = []

        def _exec(cmd: dict) -> dict:
            executed_cmds.append(cmd)
            atype = cmd["actions"][0]["type"]
            if atype == "respond_diplomacy":
                return {
                    "command_id": cmd["command_id"],
                    "status": "executed",
                    "actions": [{"type": "respond_diplomacy", "ok": True, "message": "clicked", "return_value": {"clicked": True}}],
                }
            return {"command_id": cmd["command_id"], "status": "executed", "after": self._snap()}

        out = et.run_end_turn(
            dry_run=False,
            wait=True,
            auto_diplomacy="decline",
            timeout_s=5.0,
            poll_interval_s=0.01,
            is_running_fn=lambda: True,
            probe_fn=lambda _t: next(probes),
            execute_fn=_exec,
            read_state_fn=lambda: {"turn": 2, "is_player_turn": True, "factions": []},
        )
        self.assertEqual(out["status"], "completed")
        self.assertEqual(out["end_turn"], 2)
        self.assertEqual(len(out["diplomacy_responses"]), 2)
        self.assertEqual([c["actions"][0]["type"] for c in executed_cmds], ["end_turn", "respond_diplomacy", "respond_diplomacy"])
        self.assertEqual(executed_cmds[1]["actions"][0]["choice"], "decline")

        # Pending battle still interrupts even when auto_diplomacy is enabled.
        res_battle = et.wait_for_next_turn(
            1,
            timeout_s=2.0,
            poll_interval_s=0.01,
            auto_diplomacy="decline",
            is_running_fn=lambda: True,
            probe_fn=lambda _t: (
                self._snap(turn=1, is_player_turn=False, state="inactive", pending_battle_active=True, blocking_ui=[{"id": "popup_pre_battle"}]),
                {"status": "executed"},
            ),
            execute_fn=_exec,
        )
        self.assertEqual(res_battle["status"], "interrupted_during_ai_turn")
        self.assertEqual(res_battle["reason"], "pending_battle_active")

    def test_respond_diplomacy_popup_win32_fallback_for_dropdown(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            cmd_path = td_path / "command.json"
            res_path = td_path / "result.json"
            results_dir = td_path / "results"
            results_dir.mkdir(parents=True, exist_ok=True)

            orig_write = et.sw_write.write_command
            probe_count = 0

            def _fake_write(cmd: dict, path: Path) -> Path:
                nonlocal probe_count
                p = orig_write(cmd, path)
                atype = cmd["actions"][0]["type"]
                if atype == "respond_diplomacy":
                    payload = {
                        "command_id": cmd["command_id"],
                        "status": "executed",
                        "actions": [{
                            "type": "respond_diplomacy",
                            "ok": True,
                            "message": "diplomacy_dropdown: clicked button_accept via SimulateLClick (accept)",
                            "return_value": {
                                "clicked": True,
                                "panel": "diplomacy_dropdown",
                                "container": "button_set2",
                                "choice": "accept",
                                "pos": {"x": 935, "y": 1017, "w": 50, "h": 50, "cx": 960, "cy": 1042},
                            },
                        }],
                    }
                else:
                    probe_count += 1
                    payload = {
                        "command_id": cmd["command_id"],
                        "status": "executed",
                        "after": self._snap(turn=1, is_player_turn=False, state="inactive", blocking_ui=[{"id": "diplomacy_dropdown"}]),
                    }
                (results_dir / f"{cmd['command_id']}.json").write_text(json.dumps(payload), encoding="utf-8")
                return p

            clicks: list[tuple[int, int]] = []

            def _fake_click(x: int, y: int) -> dict:
                clicks.append((x, y))
                return {"hwnd": 12345, "x": x, "y": y}

            with (
                mock.patch.object(et.sw_write, "write_command", side_effect=_fake_write),
                mock.patch.object(et.time, "sleep", return_value=None),
            ):
                out = et.respond_diplomacy_popup(
                    choice="accept",
                    post_click_fn=_fake_click,
                    command_path=cmd_path,
                    result_path=res_path,
                    timeout_s=2.0,
                )

            self.assertEqual(probe_count, 1)
            self.assertEqual(clicks, [(960, 1042)])
            self.assertEqual(
                out["actions"][0]["return_value"]["win32_fallback_click"],
                {"hwnd": 12345, "x": 960, "y": 1042},
            )

    def test_auto_dilemma_and_auto_battle_in_run_end_turn(self) -> None:
        calls: list[dict] = []
        # Turn 2 inactive (until auto_dilemma clears it), then Turn 2 pending_battle_active -> Turn 3 active
        snaps = [
            self._snap(turn=2, is_player_turn=True, state="inactive"),
            self._snap(turn=2, is_player_turn=True, state="active"),
            self._snap(turn=2, is_player_turn=False, state="inactive", pending_battle_active=True),
            self._snap(turn=2, is_player_turn=False, state="inactive", blocking_ui=[{"id": "popup_battle_results"}]),
            self._snap(turn=3, is_player_turn=True, state="active"),
        ]
        idx = {"n": 0}

        def _probe(_t: float):
            i = min(idx["n"], len(snaps) - 1)
            idx["n"] += 1
            return snaps[i], {}

        def _exec(cmd: dict):
            calls.append(cmd["actions"][0])
            act = cmd["actions"][0]["type"]
            return {
                "command_id": cmd["command_id"],
                "status": "executed",
                "actions": [{"type": act, "ok": True, "message": act, "return_value": {"panel": act}}],
            }

        with mock.patch.object(et.time, "sleep", return_value=None):
            res = et.run_end_turn(
                confirm_warning=True,
                auto_dilemma="second",
                auto_battle="autoresolve",
                verify_state_reader=False,
                check_running=False,
                probe_fn=_probe,
                execute_fn=_exec,
                poll_interval_s=0.01,
            )
        self.assertEqual(res["status"], "completed")
        self.assertEqual(res["end_turn"], 3)
        self.assertEqual(
            [c["type"] for c in calls],
            ["respond_dilemma", "end_turn", "respond_battle", "respond_battle"],
        )

    def test_panel_less_ai_battle_is_waited_out_not_interrupting(self) -> None:
        calls: list[dict] = []
        pending = self._snap(turn=5, is_player_turn=False, state="inactive", pending_battle_active=True)
        snaps = [self._snap(turn=5, is_player_turn=True, state="active")] + [pending] * 80 + [
            self._snap(turn=6, is_player_turn=True, state="active")
        ]
        idx = {"n": 0}

        def _probe(_t: float):
            i = min(idx["n"], len(snaps) - 1)
            idx["n"] += 1
            return snaps[i], {}

        def _exec(cmd: dict):
            calls.append(cmd["actions"][0])
            act = cmd["actions"][0]["type"]
            return {"command_id": cmd["command_id"], "status": "executed",
                    "actions": [{"type": act, "ok": True, "message": act}]}

        with mock.patch.object(et.time, "sleep", return_value=None):
            res = et.run_end_turn(confirm_warning=True, auto_battle="autoresolve", verify_state_reader=False,
                                  check_running=False, probe_fn=_probe, execute_fn=_exec, poll_interval_s=0.01)
        self.assertEqual(res["status"], "completed")  # waited out instead of interrupted_during_ai_turn
        self.assertEqual(calls[0]["type"], "end_turn")

    def test_panel_less_ai_battle_still_interrupts_without_auto_battle(self) -> None:
        snaps = [self._snap(turn=5, is_player_turn=True, state="active")] + [
            self._snap(turn=5, is_player_turn=False, state="inactive", pending_battle_active=True)
        ] * 5
        idx = {"n": 0}

        def _probe(_t: float):
            i = min(idx["n"], len(snaps) - 1)
            idx["n"] += 1
            return snaps[i], {}

        def _exec(cmd: dict):
            act = cmd["actions"][0]["type"]
            return {"command_id": cmd["command_id"], "status": "executed", "actions": [{"type": act, "ok": True}]}

        with mock.patch.object(et.time, "sleep", return_value=None):
            res = et.run_end_turn(confirm_warning=True, verify_state_reader=False, check_running=False,
                                  probe_fn=_probe, execute_fn=_exec, poll_interval_s=0.01)
        self.assertEqual(res["status"], "interrupted_during_ai_turn")
        self.assertEqual(res["reason"], "pending_battle_active")

    def test_read_campaign_state_handles_compact_and_unaligned_request_id(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sr_dir = Path(td)
            req_path = sr_dir / "request.txt"
            state_path = sr_dir / "state.json"

            def _fake_uuid():
                class _U:
                    hex = "tokcompact1"
                return _U()

            with mock.patch.object(lc.uuid, "uuid4", side_effect=_fake_uuid):
                state_path.write_text('{"request_id":"tokcompact1","turn":9,"factions":[]}', encoding="utf-8")
                out = lc.read_campaign_state(sr_dir, timeout_s=1.0, poll_interval_s=0.01, focus_factions=["f_a", "f_b"], full=True)
            self.assertEqual(out["turn"], 9)
            self.assertEqual(req_path.read_text(encoding="utf-8"), "tokcompact1|focus=f_a,f_b|full=1")

            def _fake_uuid2():
                class _U:
                    hex = "toklate2"
                return _U()

            # Even if another generator puts request_id past byte 512, fallback full scan still matches.
            with mock.patch.object(lc.uuid, "uuid4", side_effect=_fake_uuid2):
                state_path.write_text(json.dumps({"padding": "x" * 700, "request_id": "toklate2", "turn": 11}), encoding="utf-8")
                out2 = lc.read_campaign_state(sr_dir, timeout_s=1.0, poll_interval_s=0.01)
            self.assertEqual(out2["turn"], 11)

    def test_wait_for_next_turn_passive_yield_and_skip_before_probe(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            cmd_path = td_path / "command.json"
            res_path = td_path / "result.json"

            writes: list[dict] = []

            def fake_write(cmd, _p):
                writes.append(cmd)
                res_path.write_text(
                    json.dumps({
                        "command_id": cmd["command_id"],
                        "status": "executed",
                        "after": {"turn_number": 4, "is_player_turn": True, "button_end_turn": {"found": True}},
                    }),
                    encoding="utf-8",
                )

            # Direct probe_live_snapshot with skip_before=True propagates flag.
            with mock.patch.object(et.sw_write, "write_command", side_effect=fake_write):
                snap, _ = et.probe_live_snapshot(command_path=cmd_path, result_path=res_path, skip_before=True)
            self.assertTrue(snap["is_player_turn"])
            self.assertTrue(writes[-1]["skip_before"])

            # While fresh result.json reports is_player_turn=False, wait_for_next_turn yields passively once then probes Turn 5.
            writes.clear()
            res_path.write_text(
                json.dumps({
                    "command_id": "watch-hold-1",
                    "status": "executed",
                    "after": {"turn_number": 4, "is_player_turn": False, "pending_battle": {"is_active": False}},
                }),
                encoding="utf-8",
            )
            cmd_path.write_text(json.dumps({"command_id": "watch-hold-1"}), encoding="utf-8")
            sleep_calls = {"n": 0}

            def fake_sleep(_s):
                sleep_calls["n"] += 1
                # After passive yield, watcher releases and player Turn 5 is reached.
                res_path.unlink(missing_ok=True)
                cmd_path.unlink(missing_ok=True)

            def fake_write_t5(cmd, _p):
                writes.append(cmd)
                res_path.write_text(
                    json.dumps({
                        "command_id": cmd["command_id"],
                        "status": "executed",
                        "after": {"turn_number": 5, "is_player_turn": True},
                    }),
                    encoding="utf-8",
                )

            with (
                mock.patch.object(et.sw_write, "write_command", side_effect=fake_write_t5),
                mock.patch.object(et.time, "sleep", side_effect=fake_sleep),
            ):
                out = et.wait_for_next_turn(
                    4,
                    timeout_s=5.0,
                    poll_interval_s=0.05,
                    check_running=False,
                    verify_state_reader=False,
                    command_path=cmd_path,
                    result_path=res_path,
                )
            self.assertEqual(out["status"], "completed")
            self.assertEqual(out["end_turn"], 5)
            self.assertGreaterEqual(sleep_calls["n"], 1)
            self.assertEqual(len(writes), 1)
            self.assertTrue(writes[0]["skip_before"])

    def test_read_campaign_state_creates_missing_state_reader_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            missing_reader_dir = Path(td) / "fresh_appdata" / "state_reader"

            def fake_sleep(_s: float) -> None:
                req = (missing_reader_dir / "request.txt").read_text(encoding="utf-8")
                (missing_reader_dir / "state.json").write_text(
                    json.dumps({"request_id": req, "turn": 1, "is_player_turn": True, "factions": []}),
                    encoding="utf-8",
                )

            with mock.patch.object(lc.time, "sleep", side_effect=fake_sleep):
                state = lc.read_campaign_state(state_reader_dir=missing_reader_dir, timeout_s=2.0)

            self.assertTrue(missing_reader_dir.is_dir())
            self.assertEqual(state["turn"], 1)


if __name__ == "__main__":
    unittest.main()
