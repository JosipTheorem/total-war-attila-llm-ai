"""Pre-release adversarial chaos audit tests (v0.1 Beta).

Each test asserts the REQUIRED safe/correct behavior for a verified bug discovered
during the pre-release QA audit. Tests fail against unpatched code to confirm exact
reproducibility, and serve as regression tests once fixes are approved and applied.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import http.client
import json
import os
import re
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ai_agent import model_catalog  # noqa: E402
from ai_agent.agy_agent import client as agy_client  # noqa: E402
from ai_agent.claude_agent import client as claude_client  # noqa: E402
from ai_agent.codex_agent import client as codex_client  # noqa: E402
from ai_agent.faction_ai import briefing as br  # noqa: E402
from ai_agent.faction_ai import combat  # noqa: E402
from ai_agent.faction_ai import config as cfg  # noqa: E402
from ai_agent.faction_ai import executor  # noqa: E402
from ai_agent.faction_ai import faction_lore  # noqa: E402
from ai_agent.faction_ai import imperial  # noqa: E402
from ai_agent.faction_ai import memory as mem  # noqa: E402
from ai_agent.faction_ai import planner  # noqa: E402
from ai_agent.faction_ai import run_turn as rt  # noqa: E402
from ai_agent.faction_ai import watch_turns as wt  # noqa: E402
from ai_agent.ollama_agent import client as ollama_client  # noqa: E402
from campaign_data.launcher import app as tk_app  # noqa: E402
from campaign_data.launcher import campaign_slots  # noqa: E402
from campaign_data.launcher import overlay  # noqa: E402
from campaign_data.launcher import profiles  # noqa: E402
from campaign_data.launcher import uninstall_app  # noqa: E402
from campaign_data.launcher import web_app  # noqa: E402
from campaign_data.launcher import worker as launcher_worker  # noqa: E402
from campaign_data.live_test import run_live_test  # noqa: E402
from game_controler.start_game_continue import launch_continue  # noqa: E402
from state_writer import install as sw_install  # noqa: E402


class CriticalPackagingAndSafetyChaosTests(unittest.TestCase):
    def test_uninstaller_must_not_accept_desktop_or_shared_folder_for_rmdir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            # Simulate a player unzipping directly onto Desktop alongside personal files.
            desktop = Path(td) / "Desktop"
            (desktop / "_internal").mkdir(parents=True)
            (desktop / uninstall_app.MAIN_EXE_NAME).write_bytes(b"exe")
            (desktop / uninstall_app.UNINSTALL_EXE_NAME).write_bytes(b"uninst")
            (desktop / "MyImportantTaxes.xlsx").write_bytes(b"user-data")

            # Passing a folder containing unrelated user files must NOT be eligible for wholesale rmdir /s /q.
            captured_cmds: list[str] = []

            def fake_popen(cmd, **_kwargs):
                captured_cmds.append(str(cmd))
                return mock.MagicMock()

            with mock.patch.object(uninstall_app.subprocess, "Popen", side_effect=fake_popen):
                uninstall_app.schedule_install_dir_removal(desktop, wait_pid=999999)

            self.assertFalse(
                any("rmdir /s /q" in c.lower() for c in captured_cmds),
                f"Uninstaller scheduled destructive 'rmdir /s /q' on a directory containing unrelated user files: {captured_cmds}",
            )

    def test_uninstaller_cleans_appdata_even_if_attila_already_uninstalled(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            missing_attila = root / "DeletedAttila"
            appdata = root / "AppDataLocal" / "ATTILA LLM AI"
            (appdata / "launcher" / "profiles").mkdir(parents=True)
            (appdata / "state_writer").mkdir(parents=True)
            (appdata / "state_writer" / "result.json").write_text("{}", encoding="utf-8")

            res = uninstall_app.perform_uninstall(
                missing_attila,
                keep_personal=False,
                data_dir=appdata,
                check_running=False,
            )
            self.assertEqual(res.get("removed_appdata"), str(appdata))
            self.assertFalse(appdata.exists())

    def test_non_ascii_data_root_renders_ansi_safe_lua_ipc_path(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            # Simulates C:\Users\Ján Novák\AppData\Local\ATTILA LLM AI (non-ASCII user path)
            non_ascii_root = Path(td) / "Ján_Novák_太郎" / "ATTILA LLM AI"
            (non_ascii_root / "state_writer").mkdir(parents=True)
            rendered = sw_install.render_lua_source(
                ROOT / "state_writer" / "scripting.lua",
                "lua_mod",
                repo_root=non_ascii_root,
            )
            m = re.search(r'^local DEFAULT_BASE_DIR = ("[^"]*")', rendered, re.MULTILINE)
            self.assertIsNotNone(m)
            embedded_path = json.loads(m.group(1))
            # Lua 5.1 io.open on 32-bit Windows uses ANSI codepage (not UTF-8).
            # An embedded UTF-8 non-ASCII string cannot be opened by Attila's Lua runtime unless ASCII/8.3-safe.
            self.assertTrue(
                embedded_path.isascii(),
                f"render_lua_source embedded raw UTF-8 non-ASCII path that breaks 32-bit Lua 5.1 io.open: {embedded_path!r}",
            )


class CriticalOverlayAndLauncherChaosTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32" and ctypes.sizeof(ctypes.c_void_p) == 8, "64-bit Windows only")
    def test_overlay_setwindowpos_handles_64bit_hwnd_topmost_and_notopmost(self) -> None:
        # Verify whether overlay.py sets proper 64-bit argtypes on SetWindowPos.
        # On x64 Windows, passing Python -1 / -2 without HWND argtypes sends 0x00000000FFFFFFFF -> error 1400.
        user32 = ctypes.windll.user32
        hwnd = user32.CreateWindowExW(0, "STATIC", "chaos_test_win", 0, 0, 0, 100, 100, 0, 0, 0, 0)
        self.assertTrue(hwnd, "Failed to create hidden test window")
        try:
            # Call bring_window_to_front which calls SetWindowPos(hwnd, HWND_TOPMOST=-1, ...)
            ok = overlay.bring_window_to_front(hwnd)
            self.assertTrue(ok)
            GWL_EXSTYLE = -20
            WS_EX_TOPMOST = 0x00000008
            ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            self.assertTrue(
                bool(ex_style & WS_EX_TOPMOST),
                "SetWindowPos(hwnd, HWND_TOPMOST=-1, ...) silently failed on 64-bit Windows (missing argtypes -> ERROR_INVALID_WINDOW_HANDLE)",
            )
        finally:
            user32.DestroyWindow(hwnd)

    def test_apply_borderless_must_not_strip_non_attila_window_by_title(self) -> None:
        # If Attila is closed, find_attila_hwnd() must NOT fall back to matching a browser/IDE window
        # whose title happens to contain "attila", and strip its window chrome!
        src = (ROOT / "campaign_data" / "launcher" / "overlay.py").read_text(encoding="utf-8")
        # Check apply_borderless_attila / find_attila_hwnd does not target arbitrary non-attila.exe windows
        # by simulating EnumWindows with only a Chrome window titled "Total War Attila Wiki - Google Chrome".
        if sys.platform != "win32":
            self.skipTest("Windows only")

        fake_user32 = mock.MagicMock()
        fake_user32.IsWindowVisible.return_value = 1

        def fake_get_text(hwnd, buf, n):
            buf.value = "Total War Attila Wiki - Google Chrome"
            return len(buf.value)

        fake_user32.GetWindowTextW.side_effect = fake_get_text

        def fake_get_pid(hwnd, pid_ptr):
            pid_ptr._obj.value = 424242
            return 1

        fake_user32.GetWindowThreadProcessId.side_effect = fake_get_pid

        def fake_enum(cb, lparam):
            cb(0x123456, lparam)
            return 1

        fake_user32.EnumWindows.side_effect = fake_enum
        fake_user32.FindWindowW.return_value = 0

        with (
            mock.patch.object(overlay, "_process_image_name", return_value="chrome.exe"),
            mock.patch.object(ctypes, "windll") as mock_windll,
        ):
            mock_windll.user32 = fake_user32
            hwnd = overlay.find_attila_hwnd()
            self.assertEqual(
                hwnd,
                0,
                f"find_attila_hwnd() matched chrome.exe window (hwnd={hwnd:#x}); Borderless Attila would strip Chrome's titlebar!",
            )

    def test_webview_closing_mid_turn_must_push_closing_status_to_ui(self) -> None:
        # Check web_app.py background_loops gate: if `not controller.closing` blocks state push,
        # the user never sees "Closing after session cleanup..." and double-clicks X -> TerminateProcess.
        src = (ROOT / "campaign_data" / "launcher" / "web_app.py").read_text(encoding="utf-8")
        self.assertNotIn(
            "if not stop_loops.is_set() and not controller.closing:",
            src,
            "web_app.py drops UI state pushes as soon as controller.closing=True, hiding closing status and provoking force-kill",
        )


class CriticalCppLuaAndTurnFreezeChaosTests(unittest.TestCase):
    def test_cpp_hook_cai_respond_to_neg_clamps_types_csv_and_json_out(self) -> None:
        cpp = (ROOT / "state_writer" / "native" / "state_writer.cpp").read_text(encoding="utf-8")
        # Check the snprintf loop in Hook_CAI_RespondToNeg: must guard pos < sizeof(deal.types_csv) - 1
        # and clamp snprintf return value instead of blind `pos += static_cast<size_t>(std::snprintf(...))`.
        m = re.search(r"pos \+=\s*static_cast<size_t>\(std::snprintf\(\s*deal\.types_csv \+ pos", cpp)
        self.assertIsNone(
            m,
            "Hook_CAI_RespondToNeg blindly adds untruncated snprintf return to pos -> size_t underflow stack buffer overflow on multi-clause deals",
        )

    def test_horde_faction_zero_regions_allowed_to_recruit(self) -> None:
        # Layer 2: briefing._attach_recruit_options
        armies = [{"cqi": 101, "region_key": "att_reg_pannonia", "unit_count": 10, "max_units": 20, "is_at_sea": False}]
        pools = {101: [{"key": "att_hun_horse_archers", "cost": 500, "flags": 0}]}
        br._attach_recruit_options(
            armies,
            recruit_pools_by_cqi=pools,
            own_region_keys=set(),  # 0-region horde!
            db_units={"att_hun_horse_archers": {"cost": 500, "melee_attack": 20}},
            treasury=5000,
        )
        self.assertTrue(
            len(armies[0].get("recruit_options") or []) > 0,
            "briefing._attach_recruit_options wiped recruit_options for 0-region horde faction",
        )

        # Layer 3: executor.validate_orders
        briefing_data = {
            "turn": 1,
            "our_faction": {
                "key": "att_fact_hunni",
                "treasury": 5000,
                "regions": [],
                "armies": [{
                    "cqi": 101,
                    "region_key": "att_reg_pannonia",
                    "unit_count": 10,
                    "max_units": 20,
                    "stance": "SET_CAMP",
                    "is_at_sea": False,
                    "recruit_options": [{"key": "att_hun_horse_archers", "cost": 500}],
                }],
            },
            "notable_factions": [],
            "hostile_armies": [],
        }
        valid, rejected = executor.validate_orders(
            [{"type": "recruit_unit", "cqi": 101, "unit_key": "att_hun_horse_archers"}],
            briefing_data,
        )
        self.assertEqual(len(valid), 1, f"executor rejected horde recruit_unit: {rejected}")

    def test_ollama_rpc_short_timeout_not_silently_bumped_to_300s(self) -> None:
        # When watch_turns._resolve_offer_obj asks for a 35s diplomacy RPC timeout,
        # OllamaSession must NOT silently bump it to 300s (which deadlocks Attila for 5-10 minutes).
        sess = ollama_client.OllamaSession(model="qwen3.5:9b", timeout=35.0)
        self.assertLessEqual(
            sess.timeout,
            35.0,
            f"OllamaSession silently bumped 35s timeout to {sess.timeout}s",
        )

    def test_council_mode_raises_when_all_providers_fail(self) -> None:
        brief = {
            "turn": 5,
            "our_faction": {
                "key": "att_fact_western_roman_empire",
                "treasury": 5000,
                "regions": [
                    {"key": f"reg_{i}", "x": 100 + i * 5, "y": 100, "province": f"prov_{i // 2}"}
                    for i in range(12)
                ],
                "armies": [{"cqi": 1, "x": 100, "y": 100, "region_key": "reg_0", "unit_count": 10}],
            },
            "notable_factions": [],
            "hostile_armies": [],
        }
        ai_cfg = cfg.AISettings(agent="codex", model="gpt-6-luna", thinking="low")
        with mock.patch.object(imperial, "_invoke_agent_text", side_effect=RuntimeError("quota exceeded")):
            with self.assertRaises(RuntimeError):
                imperial.run_council_step(
                    faction_key="att_fact_western_roman_empire",
                    personality_prompt="Test",
                    memory=mem.default_memory("att_fact_western_roman_empire"),
                    briefing=brief,
                    gov_ai=ai_cfg,
                    emperor_ai=ai_cfg,
                    timeout=10.0,
                )


class HighPriorityChaosTests(unittest.TestCase):
    def test_codex_session_step1_app_server_failure_falls_back_to_exec(self) -> None:
        sess = codex_client.CodexSession(model="gpt-6-luna", reasoning_effort="low", timeout=10.0)
        fake_app = mock.MagicMock()
        fake_app.ask.side_effect = RuntimeError("app-server crashed on step 1")
        sess._app = fake_app
        sess._use_app_server = True

        def fake_run(cmd, **_kwargs):
            # Write last-message.txt expected by CodexSession
            out_idx = cmd.index("--output-last-message") + 1
            Path(cmd[out_idx]).write_text('{"thought_summary":"ok","orders":[]}', encoding="utf-8")
            return mock.MagicMock(returncode=0, stdout='{"thread_id":"th-1"}\n', stderr="")

        with (
            mock.patch.object(codex_client, "_ORIG_SUBPROCESS_RUN", new=codex_client.subprocess.run),
            mock.patch.object(codex_client, "_ORIG_SUBPROCESS_POPEN", new=codex_client.subprocess.Popen),
            mock.patch.object(sess, "prestart", return_value=None),
            mock.patch.object(codex_client, "find_codex", return_value="codex.exe"),
            mock.patch.object(codex_client, "isolation_overrides", return_value=[]),
            mock.patch.object(codex_client, "catalog_overrides", return_value=[]),
            mock.patch.object(codex_client.subprocess, "run", side_effect=fake_run),
        ):
            # Force the app-server branch to run (line 747 checks `subprocess.run is _ORIG_SUBPROCESS_RUN`)
            codex_client._ORIG_SUBPROCESS_RUN = codex_client.subprocess.run
            try:
                reply = sess.ask("Plan turn 1")
            finally:
                sess.close()
        self.assertIn("orders", reply)

    def test_cli_sessions_is_alive_false_after_close_kill(self) -> None:
        for cls in (agy_client.AgySession, claude_client.ClaudeSession, codex_client.CodexAppServerSession):
            s = cls(timeout=5.0)
            s.close(kill=True)
            self.assertFalse(
                s.is_alive,
                f"{cls.__name__}.is_alive returned True after close(kill=True)",
            )

    def test_corrupt_memory_file_recovers_instead_of_crashing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "mk_fact_scotland.json"
            p.write_text("{corrupt truncated json", encoding="utf-8")
            loaded = mem.load_memory(p, "mk_fact_scotland")
            self.assertEqual(loaded["faction_key"], "mk_fact_scotland")

    def test_corrupt_campaign_slots_index_recovers_instead_of_bricking_profile(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            (folder / campaign_slots.INDEX_FILE).write_text("{truncated", encoding="utf-8")
            idx = campaign_slots.load_index(folder)
            self.assertIsInstance(idx, dict)
            self.assertIn("campaigns", idx)

    def test_malformed_llm_orders_rejected_without_crashing(self) -> None:
        brief = {
            "turn": 2,
            "our_faction": {
                "key": "mk_fact_scotland",
                "treasury": 5000,
                "regions": [{"key": "edinburgh"}],
                "armies": [{"cqi": 38, "x": 100, "y": 100, "unit_count": 10}],
            },
            "notable_factions": [{"key": "mk_fact_england", "at_war": False}],
            "hostile_armies": [],
        }
        # Unhashable list in target_faction_key (executor.py:455)
        valid, rejected = executor.validate_orders(
            [{"type": "break_treaty", "target_faction_key": ["mk_fact_england"]}],
            brief,
        )
        self.assertEqual(valid, [])
        self.assertEqual(len(rejected), 1)

        # NaN coordinate in _filter_followup_orders (run_turn.py:1998)
        filtered, skipped = rt._filter_followup_orders(
            [{"type": "move_army", "cqi": 38, "x": float("nan"), "y": 100}],
            set(),
            set(),
            set(),
            set(),
            set(),
        )
        self.assertIsInstance(filtered, list)

        # Unhashable cqi list + non-list orders in imperial._merge_council_orders
        merged = imperial._merge_council_orders(
            [{"theater": "west", "budget": 1000, "region_keys": {"edinburgh"}, "army_cqis": {38}, "orders": [{"type": "move_army", "cqi": [38]}]}],
            {"orders": [{"type": "propose_deal", "target_faction_key": "mk_fact_england", "offer_gold": float("inf")}]},
            treasury=5000,
            briefing=brief,
        )
        self.assertIsInstance(merged, list)

    def test_ollama_incomplete_read_wrapped_as_runtime_error(self) -> None:
        class BrokenResp:
            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

            def readline(self):
                raise http.client.IncompleteRead(b'{"message":')

        with mock.patch.object(ollama_client.urllib.request, "urlopen", return_value=BrokenResp()):
            with self.assertRaises(RuntimeError):
                ollama_client.stream_chat(
                    "qwen3.5:9b",
                    [{"role": "user", "content": "hi"}],
                    thinking=None,
                    num_ctx=4096,
                    timeout=10.0,
                )

    def test_recover_faction_turns_handles_vm_reset_none_active_faction(self) -> None:
        # When user clicks Pause/Stop right after a 3D battle VM reset on a held AI turn,
        # Lua reports active_faction=None and is_player_turn=False. Recovery must still issue force_end_turn
        # or handle the held turn instead of silently leaving Attila frozen.
        sent_cmds: list[dict] = []

        def fake_write(cmd, _path):
            sent_cmds.append(cmd)

        def fake_wait(cmd_id, _path, timeout_s=10.0):
            return {
                "command_id": cmd_id,
                "status": "executed",
                "after": {"is_player_turn": False, "active_faction": None, "turn_number": 5},
            }

        with (
            mock.patch.object(wt.sw_write, "write_command", side_effect=fake_write),
            mock.patch.object(wt.sw_write, "wait_for_result", side_effect=fake_wait),
        ):
            wt.recover_faction_turns(
                hold_commands={"h1": "mk_fact_scotland"},
                pending_commands=[],
                held_faction="mk_fact_scotland",
                held_turn=5,
                advance_held_turn=True,
                command_path=Path("cmd.json"),
                result_path=Path("res.json"),
                is_running_fn=lambda: True,
            )
        all_actions = [a.get("type") for c in sent_cmds for a in (c.get("actions") or [])]
        self.assertIn(
            "force_end_turn",
            all_actions,
            "recover_faction_turns omitted force_end_turn when active_faction was None after a 3D battle VM reset",
        )

    def test_faction_lore_pfh4_uses_correct_timestamp_bitmask_0x40(self) -> None:
        # Build a valid minimal PFH4 pack with flags=0x40 (timestamp present) containing "text/db/factions.loc".
        entry_name = b"text/db/factions.loc\x00"
        payload = b"DATA"
        idx_entry = struct.pack("<II", len(payload), 1700000000) + entry_name
        header = b"PFH4" + struct.pack("<6I", 0x40, 0, 0, 1, len(idx_entry), 0)
        with tempfile.TemporaryDirectory() as td:
            pack = Path(td) / "test.pack"
            pack.write_bytes(header + idx_entry + payload)
            index = faction_lore.list_pack_entries(pack)
            self.assertIn(
                "text/db/factions.loc",
                index,
                f"PFH4 flags=0x40 timestamp bitmask corrupted entry names: {list(index.keys())!r}",
            )

    def test_combat_reconcile_catches_same_turn_human_battle(self) -> None:
        memory = mem.default_memory("mk_fact_scotland")
        memory["_prev_snapshot"] = {"turn": 5, "regions": {"edinburgh": {}}}
        memory["combat_history"] = [{
            "turn": 5,
            "army_cqi": 38,
            "target_cqi": 46,
            "target_region": None,
            "battle_result": "unconfirmed",
        }]
        state = {
            "turn": 6,
            "regions": [{"key": "edinburgh", "owner": "mk_fact_scotland"}],
            "recent_events": [{
                "turn": 5,  # Battle occurred on Turn 5 during AI attack -> human popup
                "battle": {
                    "attacker_cqi": 38,
                    "defender_cqi": 46,
                    "attacker_battle_result": "decisive_defeat",
                },
            }],
        }
        combat.reconcile_delayed_attacks(memory, state, "mk_fact_scotland")
        self.assertEqual(
            memory["combat_history"][0]["battle_result"],
            "defeat",
            "reconcile_delayed_attacks ignored Turn 5 battle event when reconciling on Turn 6",
        )

    def test_twase_enable_auto_load_no_duplicate_scripting_table(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "config.ini"
            cfg_path.write_text("[scripting]\nenable_logging = true\n", encoding="utf-8")
            sw_install._enable_twase_auto_load(cfg_path)
            result = cfg_path.read_text(encoding="utf-8")
            self.assertEqual(
                len(re.findall(r"(?im)^\[scripting\]\s*$", result)),
                1,
                f"_enable_twase_auto_load wrote duplicate [scripting] TOML table:\n{result}",
            )

    def test_parse_used_mods_handles_relative_dir_and_utf16(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            game_root = Path(td) / "Total War Attila"
            (game_root / "mods_rel").mkdir(parents=True)
            (game_root / "mods_rel" / "cool.pack").write_bytes(b"PFH4")
            used = game_root / "used_mods.txt"
            used.write_text(
                'add_working_directory "mods_rel";\nmod "cool.pack";\n',
                encoding="utf-16",
            )
            parsed = launch_continue.parse_used_mods(used, game_root)
            self.assertTrue(
                parsed["valid"],
                f"parse_used_mods failed on relative working dir / UTF-16 used_mods.txt: {parsed}",
            )

    def test_preflight_in_auto_mode_does_not_require_emperor_codex_cli(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            game = root / "Attila"
            (game / "data").mkdir(parents=True)
            (game / "Attila.exe").write_bytes(b"MZ")
            (game / "steam_appid.txt").write_text("325610", encoding="utf-8")
            (game / "used_mods.txt").write_text("", encoding="utf-8")
            prof = profiles.Profile(
                name="test",
                preset="vanilla",
                game_root=game,
                save_dir=root,
                save_name=None,
                campaign_folder="main_attila",
                backup=True,
                allow_vanilla=True,
                player="att_fact_axum",
                factions=(
                    profiles.Faction(
                        key="att_fact_western_roman_empire",
                        prompt=ROOT / "ai_agent" / "faction_ai" / "prompts" / "austria_alpine_survivor.txt",
                        ai=cfg.AISettings(agent="claude", model="claude-sonnet", thinking="low"),
                    ),
                ),
                imperial_mode="auto",
                interactive=True,
                auto_battle=None,
                auto_diplomacy=None,
                lock_native_diplomacy=True,
                emperor_ai=cfg.AISettings(agent="codex", model="gpt-6-luna", thinking="low"),
            )
            with (
                mock.patch.object(launcher_worker, "find_claude", return_value="claude.exe"),
                mock.patch.object(launcher_worker, "find_codex", side_effect=RuntimeError("codex not found")),
                mock.patch.object(sw_install, "inspect_environment", return_value={"engine_sha256_ok": True, "engine_dll": game / "empire.retail.dll", "twase_present": True, "twase_auto_load_mods": True}),
                mock.patch.object(sw_install, "discover_active_mod_campaigns", return_value=[]),
                mock.patch.object(sw_install, "inspect_campaign_bridge", return_value={"ok": True, "detail": "ok"}),
                mock.patch.object(sw_install, "parse_pe_exports", return_value={"is_x86": True, "exports": ["luaopen_state_writer"]}),
            ):
                _env, checks = launcher_worker.preflight(prof, starting=False)
            codex_checks = [c for c in checks if c["label"] == "codex CLI"]
            self.assertEqual(
                codex_checks,
                [],
                f"Preflight checked codex CLI for emperor_ai in imperial_mode='auto' even though auto never runs Council: {codex_checks}",
            )

    def test_player_chat_reply_falls_back_on_turn_json_without_leaking_secret(self) -> None:
        class BadTurnSession:
            is_alive = True
            uses_native_session = True
            has_context = True

            def ask(self, _prompt: str) -> str:
                return json.dumps({
                    "thought_summary": "SECRET_BETRAYAL_PLAN_AGAINST_PLAYER",
                    "orders": [{"type": "declare_war", "target_faction_key": "mk_fact_england"}],
                })

            def ask_parsed(self, prompt: str, parser_fn):
                raw = self.ask(prompt)
                return {"prompt": prompt, "raw_reply": raw, "parsed": parser_fn(raw)}

            def close(self, kill: bool = False) -> None:
                pass

        brief = {
            "turn": 2,
            "our_faction": {"key": "mk_fact_scotland", "treasury": 5000, "regions": [], "armies": []},
            "notable_factions": [{"key": "mk_fact_england", "at_war": False}],
        }
        with mock.patch.object(
            planner,
            "_send_prompt",
            return_value='{"reply": "Greetings, King John.", "memory_note": null}',
            create=True,
        ):
            try:
                res = planner.plan_player_chat_reply(
                    agent="agy",
                    personality_prompt="You are Scotland.",
                    memory=mem.default_memory("mk_fact_scotland"),
                    briefing=brief,
                    counterpart="mk_fact_england",
                    conversation=[],
                    new_messages=[{"sender": "mk_fact_england", "turn": 2, "text": "Peace?"}],
                    session=BadTurnSession(),
                    model="gemini-4-hydrogen-low",
                    thinking="low",
                    timeout=10.0,
                )
            except Exception as exc:
                self.assertNotIn(
                    "SECRET_BETRAYAL_PLAN_AGAINST_PLAYER",
                    str(exc),
                    "plan_player_chat_reply leaked private AI thought_summary in exception text",
                )
                self.fail(f"plan_player_chat_reply failed instead of falling back on ValueError: {exc}")
            self.assertEqual(res.get("reply"), "Greetings, King John.")

    def test_install_bridge_confirm_works_with_zero_watched_factions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"ATTILA_AI_DATA_DIR": td}):
                ctrl = web_app.WebLauncherController(auto_poll=False)
                ctrl.raw["watched"] = []
                info = ctrl.get_bridge_confirm_info("install")
                self.assertTrue(
                    info.get("ok"),
                    f"Install Bridge refused to proceed when 0 watched factions selected: {info}",
                )


class MediumPriorityChaosTests(unittest.TestCase):
    def test_model_catalog_save_cache_creates_missing_parent_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cache_path = Path(td) / "fresh_appdata" / "launcher" / "model_cache.json"
            model_catalog.save_cache(cache_path, {"agy": []})
            self.assertTrue(cache_path.is_file())

    def test_memory_rollback_prunes_counterpart_diplomatic_notes(self) -> None:
        memory = mem.default_memory("mk_fact_scotland")
        memory["last_turn"] = 6
        mem.append_diplomatic_note(memory, "Promised truce", turn=5, counterpart="mk_fact_england")
        mem.append_diplomatic_note(memory, "Earlier border accord", turn=3, counterpart="mk_fact_england")
        mem.sync_memory_for_turn(memory, 5)
        self.assertFalse(
            any("Promised truce" in n for n in memory["diplomatic_notes"]),
            f"sync_memory_for_turn failed to prune counterpart-formatted T5 note: {memory['diplomatic_notes']}",
        )
        self.assertTrue(any("Earlier border accord" in n for n in memory["diplomatic_notes"]))

    def test_run_live_test_snapshot_reads_forces_key(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            snaps_dir = Path(td) / "snapshots"
            raw_state = {
                "turn": 1,
                "factions": [{
                    "key": "att_fact_western_roman_empire",
                    "name": "WRE",
                    "treasury": 5000,
                    "forces": [{"cqi": 1, "unit_count": 14}, {"cqi": 2, "unit_count": 8}],
                    "at_war_with": [],
                }],
                "regions": [{"key": "roma", "owner": "att_fact_western_roman_empire"}],
            }
            out = run_live_test._save_snapshot(raw_state, ("att_fact_western_roman_empire",), snaps_dir)
            snap = json.loads(out.read_text(encoding="utf-8"))
            wre = snap["watched"]["att_fact_western_roman_empire"]
            self.assertEqual(wre["armies_count"], 2)
            self.assertEqual(wre["total_units"], 22)

    def test_bridge_checks_includes_twase_and_auto_load(self) -> None:
        self.assertIn(
            "TWASE and auto-load",
            tk_app.BRIDGE_CHECKS,
            "BRIDGE_CHECKS omits 'TWASE and auto-load', hiding 'Fix / Install Bridge' when TWASE is missing/disabled",
        )

    def test_ollama_starter_profile_model_matches_faq(self) -> None:
        faq = (ROOT / "docs" / "humans" / "FAQ.md").read_text(encoding="utf-8")
        m = re.search(r"ollama pull ([^\s`]+)", faq)
        self.assertIsNotNone(m)
        faq_model = m.group(1)
        starter_model = tk_app.BUILTIN_PROFILES["vanilla-ollama"][2][1]
        self.assertEqual(
            starter_model,
            faq_model,
            f"Starter profile 'vanilla-ollama' expects {starter_model!r} but FAQ tells users `ollama pull {faq_model}`",
        )


if __name__ == "__main__":
    unittest.main()
