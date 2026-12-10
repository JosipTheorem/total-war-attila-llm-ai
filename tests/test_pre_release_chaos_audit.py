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
from ai_agent.faction_ai import diplomatic_chat  # noqa: E402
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
from state_writer import write as sw_write  # noqa: E402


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

            desktop_str = str(desktop.resolve()).lower()
            self.assertFalse(
                any(f'rmdir /s /q "{desktop_str}"' in c.lower() for c in captured_cmds),
                f"Uninstaller scheduled destructive 'rmdir /s /q' on parent directory itself: {captured_cmds}",
            )
            self.assertTrue(
                any(f'rmdir "{desktop_str}"' in c.lower() for c in captured_cmds),
                f"Expected safe empty-only 'rmdir' on parent directory: {captured_cmds}",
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
                allow_missing_game=True,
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
                    "is_horde": True,
                    "recruit_options": [{"unit_key": "att_hun_horse_archers", "cost": 500}],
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
        # Normal turns still honor OLLAMA_MIN_TIMEOUT_S, but bounded diplomacy RPC calls
        # pass enforce_min_timeout=False so they never bump 35s to 300s (or retry for 600s).
        sess = ollama_client.OllamaSession(model="qwen3.5:9b", timeout=35.0, enforce_min_timeout=False)
        self.assertLessEqual(
            sess.timeout,
            35.0,
            f"OllamaSession(enforce_min_timeout=False) bumped 35s timeout to {sess.timeout}s",
        )
        # Verify plan_diplomacy_response enforces short timeout and does NOT fire a 2nd fallback after TimeoutError.
        calls: list[dict] = []

        def fake_send_ollama(prompt, **kwargs):
            calls.append(kwargs)
            return '{"accept": false, "reason": "No.", "memory_note": ""}'

        brief = {
            "turn": 2,
            "our_faction": {"key": "mk_fact_scotland", "treasury": 5000, "regions": [], "armies": []},
            "notable_factions": [{"key": "mk_fact_england", "at_war": False}],
        }
        with mock.patch.object(planner, "send_ollama_message", side_effect=fake_send_ollama), \
             mock.patch.object(planner, "_ORIG_SEND_OLLAMA", new=planner.send_ollama_message):
            res = planner.plan_diplomacy_response(
                agent="ollama",
                personality_prompt="Scotland",
                memory=mem.default_memory("mk_fact_scotland"),
                briefing=brief,
                offer={"proposer": "mk_fact_england", "actions": ["non_aggression_pact"]},
                model="qwen3.5:9b",
                thinking="none",
                timeout=35.0,
            )
        self.assertFalse(res["accept"])
        self.assertEqual(len(calls), 1)
        self.assertLessEqual(calls[0]["timeout"], 35.0)
        self.assertIs(calls[0].get("enforce_min_timeout"), False)

        # If reused session times out, plan_diplomacy_response must NOT fire a 2nd standalone call.
        class TimingOutSession:
            is_alive = True
            uses_native_session = True
            has_context = True

            def ask_parsed(self, _p, _parser, **_kw):
                raise TimeoutError("timed out")

            def close(self, kill: bool = False):
                pass

        calls.clear()
        with mock.patch.object(planner, "send_ollama_message", side_effect=fake_send_ollama):
            with self.assertRaises(TimeoutError):
                planner.plan_diplomacy_response(
                    agent="ollama",
                    personality_prompt="Scotland",
                    memory=mem.default_memory("mk_fact_scotland"),
                    briefing=brief,
                    offer={"proposer": "mk_fact_england", "actions": ["non_aggression_pact"]},
                    model="qwen3.5:9b",
                    thinking="none",
                    timeout=35.0,
                    session=TimingOutSession(),
                )
        self.assertEqual(calls, [], "plan_diplomacy_response fired a 2nd full-timeout fallback after TimeoutError")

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
            # Case 1: Empty profile with corrupt index auto-quarantines and recovers cleanly.
            folder = Path(td) / "empty_prof"
            folder.mkdir()
            (folder / campaign_slots.INDEX_FILE).write_text("{truncated", encoding="utf-8")
            idx = campaign_slots.load_index(folder)
            self.assertIsInstance(idx, dict)
            self.assertIn("campaigns", idx)

            # Case 2: Profile with existing memory protects memory on corrupt index AND Reset All unbricks it.
            base = Path(td) / "launcher_data"
            sess = base / "sessions" / "my_prof"
            (sess / "memory").mkdir(parents=True)
            (sess / "memory" / "mk_fact_scotland.json").write_text("{}", encoding="utf-8")
            (sess / campaign_slots.INDEX_FILE).write_text("{truncated", encoding="utf-8")
            (sess / campaign_slots.SWAP_FILE).write_text("{truncated", encoding="utf-8")
            with self.assertRaises(ValueError):
                campaign_slots.load_index(sess)
            profiles.reset_faction_memory("my_prof", None, base=base)
            self.assertFalse((sess / campaign_slots.INDEX_FILE).exists())
            self.assertFalse((sess / campaign_slots.SWAP_FILE).exists())
            self.assertEqual(campaign_slots.load_index(sess), {"active": None, "campaigns": {}})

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
            attempted_deals=set(),
            attempted_moves=set(),
            done_city_slots=set(),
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
            "_invoke_agent_text",
            return_value='{"reply": "Greetings, King John.", "memory_note": null}',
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

    def test_positive_cache_does_not_poison_on_transient_failure(self) -> None:
        from ai_agent.proc_utils import positive_cache

        calls = {"n": 0}

        @positive_cache(maxsize=4)
        def probe(exe: str) -> str:
            calls["n"] += 1
            return "" if calls["n"] == 1 else f"help:{exe}"

        self.assertEqual(probe("claude.exe"), "")
        self.assertEqual(probe("claude.exe"), "help:claude.exe")
        self.assertEqual(probe("claude.exe"), "help:claude.exe")
        self.assertEqual(calls["n"], 2)

    def test_run_with_tree_timeout_kills_process_tree_on_timeout(self) -> None:
        import subprocess
        from ai_agent import proc_utils

        fake_proc = mock.MagicMock()
        fake_proc.pid = 43210
        fake_proc.poll.return_value = None
        fake_proc.communicate.side_effect = subprocess.TimeoutExpired(["codex.cmd"], 0.1)
        killed: list[object] = []

        with mock.patch.object(proc_utils.subprocess, "Popen", return_value=fake_proc), \
             mock.patch.object(proc_utils, "kill_process_tree", side_effect=lambda p, **kw: killed.append(p)):
            with self.assertRaises(subprocess.TimeoutExpired):
                proc_utils.run_with_tree_timeout(["codex.cmd"], timeout=0.1)
        self.assertEqual(killed, [fake_proc])

    def test_webview_double_click_pause_debounced_and_profile_locked_mid_session(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"ATTILA_AI_DATA_DIR": td}):
                sent: list[dict] = []
                fake_client = mock.MagicMock()
                fake_client.send.side_effect = lambda cmd: sent.append(cmd)
                ctrl = web_app.WebLauncherController(auto_poll=False, client=fake_client)
                ctrl.phase = "watching"
                r1 = ctrl.control_action("pause")
                r2 = ctrl.control_action("pause")
                self.assertTrue(r1["ok"])
                self.assertTrue(r2["ok"])
                self.assertEqual(len(sent), 1, f"Duplicate pause sent twice: {sent}")
                # Switching or deleting profile mid-session must be rejected
                self.assertFalse(ctrl.load_profile("vanilla-codex")["ok"])
                self.assertFalse(ctrl.delete_profile("vanilla-codex")["ok"])

    def test_webview_ollama_single_model_auto_selected_after_refresh(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"ATTILA_AI_DATA_DIR": td}):
                ctrl = web_app.WebLauncherController(auto_poll=False)
                ctrl.model_catalog = {"providers": {"ollama": {"ok": True, "models": []}}}
                ctrl.update_settings({"agent": "ollama"})
                self.assertEqual(ctrl.vars["model"], "")
                fake_cat = {
                    "updated": 1.0,
                    "providers": {
                        "ollama": {
                            "ok": True,
                            "error": None,
                            "models": [{"model": "qwen3.5:9b", "efforts": ["none", "low"]}],
                        }
                    },
                }
                with mock.patch.object(model_catalog, "discover_all", return_value=fake_cat), \
                     mock.patch.object(model_catalog, "save_cache"):
                    ctrl.refresh_models()
                    # Wait briefly for the daemon refresh thread to complete
                    import time
                    deadline = time.monotonic() + 2.0
                    while ctrl._models_refreshing and time.monotonic() < deadline:
                        time.sleep(0.01)
                self.assertEqual(ctrl.vars["model"], "qwen3.5:9b")

    def test_prune_stale_results_removes_stale_command_and_protects_fresh_result(self) -> None:
        import time

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            res_dir = td_path / "results"
            res_dir.mkdir()
            cmd_path = td_path / "command.json"

            # Case 1: Stale command.json older than max_age_s must be removed.
            cmd_path.write_text(json.dumps({"command_id": "old-cmd"}), encoding="utf-8")
            old_ts = time.time() - 7200.0
            os.utime(cmd_path, (old_ts, old_ts))
            old_res = res_dir / "old-cmd.json"
            old_res.write_text(json.dumps({"command_id": "old-cmd", "status": "queued"}), encoding="utf-8")
            os.utime(old_res, (old_ts, old_ts))

            removed = sw_write.prune_stale_results(res_dir, max_age_s=600.0)
            self.assertFalse(cmd_path.exists(), "Stale command.json was not pruned")
            self.assertFalse(old_res.exists())
            self.assertGreaterEqual(removed, 1)

            # Case 2: Fresh command.json protects its matching result file from pruning.
            cmd_path.write_text(json.dumps({"command_id": "active-cmd"}), encoding="utf-8")
            active_res = res_dir / "active-cmd.json"
            active_res.write_text(json.dumps({"command_id": "active-cmd", "status": "queued"}), encoding="utf-8")
            os.utime(active_res, (old_ts, old_ts))
            sw_write.prune_stale_results(res_dir, max_age_s=600.0)
            self.assertTrue(cmd_path.exists())
            self.assertTrue(active_res.exists(), "Result matching fresh command.json must not be pruned")

    def test_submit_batches_scales_timeout_for_watched_llm_propose_deal(self) -> None:
        observed_timeouts: list[float] = []
        batches = [
            {
                "command_id": "deal-1",
                "turn_phase": "immediate",
                "actions": [{"type": "propose_deal", "target_faction_key": "att_fact_eastern_roman_empire"}],
            }
        ]
        prev = set(cfg.LLM_CONTROLLED_FACTIONS)
        try:
            cfg.LLM_CONTROLLED_FACTIONS = {"att_fact_eastern_roman_empire"}
            with mock.patch.object(executor, "_write_batches"), \
                 mock.patch.object(
                     executor.sw_write,
                     "wait_for_result",
                     side_effect=lambda cid, _rp, timeout_s=15.0, **_kw: (
                         observed_timeouts.append(timeout_s) or {"command_id": cid, "status": "executed", "actions": []}
                     ),
                 ):
                executor.submit_batches(batches, timeout_s=15.0)
        finally:
            cfg.LLM_CONTROLLED_FACTIONS = prev
        self.assertEqual(len(observed_timeouts), 1)
        self.assertGreaterEqual(observed_timeouts[0], 60.0)

    def test_recover_faction_turns_popup_blocked_returns_unconfirmed_status(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            written_cmds: list[dict] = []

            def fake_write(cmd, _path=None):
                written_cmds.append(cmd)

            def fake_wait(cid, _rp=None, **_kw):
                if len(written_cmds) == 1:
                    return {
                        "command_id": cid,
                        "status": "executed",
                        "after": {
                            "is_player_turn": False,
                            "active_faction": "att_fact_eastern_roman_empire",
                            "turn_number": 5,
                            "blocking_ui": [{"id": "popup_pre_battle"}],
                        },
                    }
                return {"command_id": cid, "status": "executed", "actions": []}

            with mock.patch.object(wt.sw_write, "write_command", side_effect=fake_write), \
                 mock.patch.object(wt.sw_write, "wait_for_result", side_effect=fake_wait):
                res = wt.recover_faction_turns(
                    {"h-1": "att_fact_eastern_roman_empire"},
                    [],
                    held_faction="att_fact_eastern_roman_empire",
                    held_turn=5,
                    advance_held_turn=True,
                    command_path=td_path / "command.json",
                    result_path=td_path / "result.json",
                    is_running_fn=lambda: True,
                )
            self.assertEqual(res.get("status"), "blocked_by_popup")
            self.assertFalse(wt._release_confirmed(res))
            release_action_types = [a["type"] for a in written_cmds[-1]["actions"]]
            self.assertNotIn("force_end_turn", release_action_types)

    def test_watch_turns_shutdown_stops_rpc_pipe_before_restore_diplomacy(self) -> None:
        events: list[str] = []

        class FakePipeServer:
            def __init__(self, *_a, **_kw):
                pass

            def start(self):
                events.append("pipe_start")

            def stop(self):
                events.append("pipe_stop")

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            p1 = td_path / "p1.txt"
            m1 = td_path / "m1.json"
            s1 = td_path / "state.json"
            p1.write_text("One", encoding="utf-8")
            s1.write_text(
                json.dumps({"turn": 1, "campaign_name": "main_attila", "player_faction": "att_fact_wre", "factions": [], "regions": []}),
                encoding="utf-8",
            )
            with mock.patch.object(wt, "_DipRpcPipeServer", FakePipeServer), \
                 mock.patch.object(wt.sw_write, "write_command"), \
                 mock.patch.object(
                     wt.sw_write,
                     "wait_for_result",
                     return_value={"status": "executed", "actions": [{"message": "locked"}]},
                 ), \
                 mock.patch.object(
                     wt,
                     "restore_native_diplomacy",
                     side_effect=lambda *_a, **_kw: (events.append("restore_diplomacy") or {"status": "executed"}),
                 ):
                wt.watch_turns(
                    agent="agy",
                    faction_key="att_fact_ere",
                    player_faction_key="att_fact_wre",
                    prompt_file=p1,
                    memory_file=m1,
                    state_file=s1,
                    command_path=td_path / "command.json",
                    result_path=td_path / "result.json",
                    max_turns=1,
                    lock_native_diplomacy=True,
                    check_running=False,
                    arm_fn=lambda *_a, **_kw: ({"command_id": "h-1"}, {}),
                    wait_hold_fn=lambda *_a, **_kw: {"status": "game_exited", "reason": "done"},
                    release_fn=lambda *_a, **_kw: {"status": "released"},
                    probe_fn=lambda *_a, **_kw: ({"turn_number": 1, "is_player_turn": True, "blocking_ui": []}, {}),
                    sleep_fn=lambda _s: None,
                )
        self.assertIn("pipe_stop", events)
        self.assertIn("restore_diplomacy", events)
        self.assertLess(events.index("pipe_stop"), events.index("restore_diplomacy"))

    def test_watch_turns_same_turn_vm_reset_invalidates_campaign_caches(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            p1 = td_path / "p1.txt"
            m1 = td_path / "m1.json"
            s1 = td_path / "state.json"
            p1.write_text("One", encoding="utf-8")
            s1.write_text(
                json.dumps({"turn": 1, "campaign_name": "main_attila", "player_faction": "att_fact_wre", "factions": [], "regions": []}),
                encoding="utf-8",
            )
            probes = iter([
                {"turn_number": 1, "is_player_turn": True, "blocking_ui": [], "lua_session_id": "sid-1", "pending_command_ids": []},
                # Same turn (turn 1) VM reset!
                {"turn_number": 1, "is_player_turn": True, "blocking_ui": [], "lua_session_id": "sid-2", "pending_command_ids": []},
            ])
            closed_sessions: list[str] = []

            class DummySess:
                is_alive = True

                def close(self):
                    closed_sessions.append("closed")

            wait_n = {"n": 0}

            def fake_wait_hold(cid, *, tick_fn=None, **_kw):
                wait_n["n"] += 1
                if wait_n["n"] == 1 and tick_fn is not None:
                    tick_fn()
                return {"status": "game_exited", "reason": "done"}

            # Verify _invalidate_campaign_caches is called on same-turn VM reset by checking active_sessions cleanup
            # via prewarm_pool.close_all() spy.
            with mock.patch.object(wt._SessionPrewarmPool, "close_all", side_effect=lambda: closed_sessions.append("prewarm_closed")):
                wt.watch_turns(
                    agent="agy",
                    faction_key="att_fact_ere",
                    player_faction_key="att_fact_wre",
                    prompt_file=p1,
                    memory_file=m1,
                    state_file=s1,
                    command_path=td_path / "command.json",
                    result_path=td_path / "result.json",
                    max_turns=1,
                    interactive=True,
                    lock_native_diplomacy=False,
                    check_running=False,
                    arm_fn=lambda *_a, **_kw: ({"command_id": f"h-{wait_n['n']}"}, {}),
                    wait_hold_fn=fake_wait_hold,
                    release_fn=lambda *_a, **_kw: {"status": "released"},
                    probe_fn=lambda *_a, **_kw: (
                        next(probes, {"turn_number": 1, "is_player_turn": True, "blocking_ui": [], "lua_session_id": "sid-2"}),
                        {},
                    ),
                    poll_interval_s=0.0,
                    sleep_fn=lambda _s: None,
                )
            # _invalidate_campaign_caches() is the only caller of prewarm_pool.close_all()
            # (finally: calls prewarm_pool.shutdown()), so >= 1 proves same-turn VM reset invalidated caches.
            self.assertGreaterEqual(len(closed_sessions), 1)

    def test_diplomatic_chat_mark_read_tolerates_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            missing = folder / "msg_gone.json"
            # Must not raise FileNotFoundError if another thread/pruner already moved or deleted it.
            diplomatic_chat.mark_read(folder, [(missing, {"sender": "a", "recipient": "b", "turn": 1, "text": "hi"})])

    def test_non_vm_reset_turn_advance_skips_force_end_turn(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            p1 = td_path / "p1.txt"
            m1 = td_path / "m1.json"
            s1 = td_path / "state.json"
            p1.write_text("One", encoding="utf-8")
            s1.write_text(
                json.dumps({"turn": 1, "campaign_name": "main_attila", "player_faction": "att_fact_wre", "factions": [], "regions": []}),
                encoding="utf-8",
            )
            release_force_flags: list[bool] = []
            probes = iter([
                {"turn_number": 1, "is_player_turn": True, "blocking_ui": [], "lua_session_id": "sid-1"},
                # Same lua_session_id (NO VM reset!), but turn already advanced to player turn 2.
                {"turn_number": 2, "is_player_turn": True, "active_faction": "att_fact_wre", "blocking_ui": [], "lua_session_id": "sid-1"},
            ])
            res = wt.watch_turns(
                agent="agy",
                faction_key="att_fact_ere",
                player_faction_key="att_fact_wre",
                prompt_file=p1,
                memory_file=m1,
                state_file=s1,
                command_path=td_path / "command.json",
                result_path=td_path / "result.json",
                max_turns=1,
                lock_native_diplomacy=False,
                check_running=False,
                arm_fn=lambda *_a, **_kw: ({"command_id": "h-1"}, {}),
                wait_hold_fn=lambda *_a, **_kw: {"status": "held", "hold_result": {"after": {"turn_number": 1}}},
                wait_phase_fn=lambda *_a, **_kw: {"status": "ready"},
                run_turn_fn=lambda **_kw: {"turn": 1, "valid_orders": [], "rejected_orders": []},
                release_fn=lambda _fk, *, force_end_turn=False, **_kw: (
                    release_force_flags.append(bool(force_end_turn)) or {"status": "released"}
                ),
                probe_fn=lambda *_a, **_kw: (
                    next(probes, {"turn_number": 2, "is_player_turn": True, "lua_session_id": "sid-1"}),
                    {},
                ),
                sleep_fn=lambda _s: None,
            )
            self.assertEqual(res["status"], "completed")
            self.assertEqual(release_force_flags, [False])

    def test_codex_app_server_respawns_after_unexpected_exit(self) -> None:
        sess = codex_client.CodexAppServerSession(model="gpt-6.1-terra", timeout=10.0)
        dead_proc = mock.MagicMock()
        dead_proc.poll.return_value = 1
        dead_proc.pid = 12345
        sess._proc = dead_proc
        live_proc = mock.MagicMock()
        live_proc.poll.return_value = None
        live_proc.stdout = iter([])
        live_proc.stderr = iter([])
        with mock.patch.object(codex_client, "find_codex", return_value="codex"), \
             mock.patch.object(codex_client, "isolation_overrides", return_value=[]), \
             mock.patch.object(codex_client, "catalog_overrides", return_value=[]), \
             mock.patch.object(codex_client.subprocess, "Popen", return_value=live_proc), \
             mock.patch.object(codex_client, "kill_process_tree"), \
             mock.patch.object(sess, "_send_rpc", return_value=1), \
             mock.patch.object(sess, "_wait_rpc_result", return_value={}):
            # Must NOT raise "codex app-server session is closed" on unexpected crash!
            sess._ensure_process()
            self.assertFalse(sess._closed)
            self.assertIs(sess._proc, live_proc)
        sess.close(kill=True)
        # Explicit close() must still refuse further _ensure_process().
        with self.assertRaises(RuntimeError):
            sess._ensure_process()

    def test_horde_set_camp_recruit_confirmation_and_explicit_set_camp_order(self) -> None:
        # 1. Explicit set_stance("SET_CAMP") + recruit_unit on horde army must BOTH validate cleanly.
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
                    "stance": "DEFAULT",
                    "is_at_sea": False,
                    "is_horde": True,
                    "recruit_options": [{"unit_key": "att_hun_horse_archers", "cost": 500}],
                }],
            },
            "notable_factions": [],
            "hostile_armies": [],
        }
        valid, rejected = executor.validate_orders(
            [
                {"type": "recruit_unit", "cqi": 101, "unit_key": "att_hun_horse_archers"},
                {"type": "set_stance", "cqi": 101, "stance": "SET_CAMP"},
            ],
            briefing_data,
        )
        self.assertEqual(len(valid), 2, f"Horde SET_CAMP + recruit_unit rejected: {rejected}")
        stance_ord = next(o for o in valid if o["type"] == "set_stance")
        self.assertEqual(stance_ord["stance_key"], executor.HORDE_CAMP_STANCE_KEY)
        # 2. _observed_muster must recognize horde SETTLE stance confirmation for recruitment.
        ack = {
            "actions": [{
                "ok": True,
                "after": {"character": {"cqi": 101, "stance": executor.HORDE_CAMP_STANCE_KEY}},
            }]
        }
        self.assertEqual(executor._observed_muster(ack), {101})

    def test_worker_chat_does_not_block_while_slot_lock_held(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            emitted: list[dict] = []
            w = launcher_worker.SessionWorker(lambda ev, **f: emitted.append({"event": ev, **f}), data_dir=root)
            prof = profiles.resolve_profile({
                **profiles.builtin_profile("custom"),
                "game_root": str(root),
                "save_dir": str(root),
                "allow_vanilla": True,
                "watched": ["mk_fact_scotland"],
            })
            w.profile = prof
            w.player = "mk_fact_england"
            w.phase = "watching"
            w.slot_lock.acquire()
            try:
                # Non-blocking history poll must return immediately without deadlocking read_commands.
                w._chat({"faction_key": "mk_fact_scotland"}, send=False)
                # Send while slot_lock held must fail fast with actionable error rather than hanging.
                with self.assertRaises(ValueError):
                    w._chat({"faction_key": "mk_fact_scotland", "text": "Hello"}, send=True)
            finally:
                w.slot_lock.release()

    def test_webview_can_delete_profile_false_while_session_active(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"ATTILA_AI_DATA_DIR": td}):
                ctrl = web_app.WebLauncherController(auto_poll=False)
                ctrl.profile_name = "my_custom_campaign"
                ctrl.phase = "idle"
                self.assertTrue(ctrl.get_state()["can_delete_profile"])
                ctrl.phase = "watching"
                self.assertFalse(ctrl.get_state()["can_delete_profile"])


if __name__ == "__main__":
    unittest.main()
