"""Tests for the pywebview desktop launcher backend, JS/HTML wiring, and feature parity."""

from __future__ import annotations

import json
from pathlib import Path
import queue
import re
import tempfile
import unittest
from unittest import mock

from campaign_data.launcher import app as tk_app
from campaign_data.launcher import profiles
from campaign_data.launcher import web_app


class _FakeWorkerClient:
    """In-memory WorkerClient stand-in for deterministic launcher tests."""

    def __init__(self) -> None:
        self.process = None
        self.events: queue.Queue[dict] = queue.Queue()
        self.sent: list[dict] = []
        self.closed = False

    def send(self, command: dict) -> None:
        self.sent.append(command)

    def close(self) -> None:
        self.closed = True


class WebLauncherAssetIntegrityTests(unittest.TestCase):
    """Static checks ensuring HTML IDs, tooltips, and JS->Python API calls never drift."""

    def setUp(self) -> None:
        self.web_dir = Path(web_app.__file__).resolve().parent / "web"
        self.index_html = (self.web_dir / "index.html").read_text(encoding="utf-8")
        self.overlay_html = (self.web_dir / "overlay.html").read_text(encoding="utf-8")
        self.app_js = (self.web_dir / "app.js").read_text(encoding="utf-8")

    def test_all_dom_ids_referenced_in_app_js_exist_in_index_html(self) -> None:
        html_ids = set(re.findall(r'\bid="([^"]+)"', self.index_html))
        js_ids = set(re.findall(r'\$\("([^"]+)"\)', self.app_js))
        missing = sorted(js_ids - html_ids)
        self.assertEqual(missing, [], f"IDs referenced in app.js missing from index.html: {missing}")

    def test_all_api_methods_called_in_js_exist_on_web_js_api(self) -> None:
        api_methods = {
            name for name in dir(web_app._WebJsApi)
            if not name.startswith("_") and callable(getattr(web_app._WebJsApi, name))
        }
        called_main = set(re.findall(r"api\(\)\.([a-zA-Z0-9_]+)\s*\(", self.app_js))
        called_overlay = set(re.findall(r"api\(\)\.([a-zA-Z0-9_]+)\s*\(", self.overlay_html))
        missing = sorted((called_main | called_overlay) - api_methods)
        self.assertEqual(missing, [], f"API methods called in JS missing on _WebJsApi: {missing}")

    def test_all_data_help_keys_exist_in_setting_help(self) -> None:
        help_keys = set(re.findall(r'data-help="([^"]+)"', self.index_html))
        missing = sorted(help_keys - set(web_app.SETTING_HELP.keys()))
        self.assertEqual(missing, [], f"data-help keys missing from SETTING_HELP: {missing}")

    def test_all_close_modal_targets_exist_in_index_html(self) -> None:
        html_ids = set(re.findall(r'\bid="([^"]+)"', self.index_html))
        targets = set(re.findall(r'data-close-modal="([^"]+)"', self.index_html))
        missing = sorted(targets - html_ids)
        self.assertEqual(missing, [], f"data-close-modal targets missing from index.html: {missing}")

    def test_icon_assets_exist(self) -> None:
        assets_dir = Path(web_app.__file__).resolve().parent / "assets"
        self.assertTrue((assets_dir / "app_icon.ico").is_file())
        self.assertTrue((assets_dir / "app_icon.png").is_file())


class WebLauncherControllerTests(unittest.TestCase):
    """End-to-end controller tests covering all launcher workflows."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name).resolve()
        self.data_dir = self.tmp_path / "launcher_data"
        (self.data_dir / "profiles").mkdir(parents=True)
        self.prompt_dir = self.tmp_path / "prompts"
        self.prompt_dir.mkdir(parents=True)
        self.memory_dir = self.tmp_path / "memory"
        self.memory_dir.mkdir(parents=True)
        self.save_dir = self.tmp_path / "saves"
        self.save_dir.mkdir(parents=True)
        (self.save_dir / "wre_turn1.save").write_bytes(b"save")
        self.game_root = self.tmp_path / "attila"
        self.game_root.mkdir(parents=True)

        # Seed required prompts
        (self.prompt_dir / "archetype_legend_of_total_war.txt").write_text("Universal strategist instructions.", encoding="utf-8")
        (self.prompt_dir / "archetype_trickster_schemer.txt").write_text("Trickster instructions.", encoding="utf-8")
        (self.prompt_dir / "custom_test.txt").write_text("Custom prompt instructions.", encoding="utf-8")

        orig_save_profile = profiles.save_profile
        orig_load_profile = profiles.load_profile
        orig_delete_profile = profiles.delete_profile
        orig_refs = profiles.profiles_referencing_prompt
        orig_rm_refs = profiles.remove_prompt_references
        orig_list_prompts = profiles.list_prompts
        orig_read_prompt = profiles.read_prompt
        orig_save_prompt = profiles.save_prompt
        orig_delete_prompt = profiles.delete_prompt
        orig_pick_random = profiles.pick_random_prompts

        self.patchers = [
            mock.patch.object(profiles, "DATA_DIR", self.data_dir),
            mock.patch.object(profiles, "PROMPT_DIR", self.prompt_dir),
            mock.patch.object(profiles, "DEFAULT_GAME_ROOT", self.game_root),
            mock.patch.object(profiles, "default_save_dir", return_value=self.save_dir),
            mock.patch.object(profiles, "profile_path", side_effect=lambda name, base=None: self.data_dir / "profiles" / f"{profiles._profile_id(name)}.json"),
            mock.patch.object(profiles, "save_profile", side_effect=lambda raw, base=None: orig_save_profile(raw, base=self.data_dir)),
            mock.patch.object(profiles, "load_profile", side_effect=lambda name, base=None: orig_load_profile(name, base=self.data_dir)),
            mock.patch.object(profiles, "delete_profile", side_effect=lambda name, base=None: orig_delete_profile(name, base=self.data_dir)),
            mock.patch.object(profiles, "profiles_referencing_prompt", side_effect=lambda fn, exclude=None, base=None: orig_refs(fn, exclude=exclude, base=self.data_dir)),
            mock.patch.object(profiles, "remove_prompt_references", side_effect=lambda fn, base=None: orig_rm_refs(fn, base=self.data_dir)),
            mock.patch.object(profiles, "list_prompts", side_effect=lambda prompt_dir=None: orig_list_prompts(self.prompt_dir)),
            mock.patch.object(profiles, "read_prompt", side_effect=lambda fn, prompt_dir=None: orig_read_prompt(fn, self.prompt_dir)),
            mock.patch.object(profiles, "save_prompt", side_effect=lambda fn, content, prompt_dir=None: orig_save_prompt(fn, content, self.prompt_dir)),
            mock.patch.object(profiles, "delete_prompt", side_effect=lambda fn, prompt_dir=None: orig_delete_prompt(fn, self.prompt_dir)),
            mock.patch.object(profiles, "pick_random_prompts", side_effect=lambda keys, prompt_dir=None, include_custom=False, rng=None: orig_pick_random(keys, prompt_dir=self.prompt_dir, include_custom=include_custom, rng=rng)),
            mock.patch.object(profiles, "memory_dir", side_effect=lambda name, base=None: self.memory_dir / profiles._profile_id(name)),
            mock.patch.object(web_app, "is_attila_running", return_value=False),
            mock.patch.object(profiles, "cached_factions", return_value=[
                {"key": "att_fact_eastern_roman_empire", "is_human": True},
                {"key": "att_fact_western_roman_empire", "is_human": False},
                {"key": "att_fact_huns", "is_human": False},
                {"key": "att_fact_sassanid_empire", "is_human": False},
            ]),
            mock.patch.object(profiles, "cached_faction_names", return_value={
                "att_fact_eastern_roman_empire": "Eastern Roman Empire",
                "att_fact_western_roman_empire": "Western Roman Empire",
                "att_fact_huns": "Huns",
                "att_fact_sassanid_empire": "Sassanid Empire",
            }),
            mock.patch.object(web_app, "_model_cache_file", return_value=self.data_dir / "model_cache.json"),
        ]
        for p in self.patchers:
            p.start()

        self.client = _FakeWorkerClient()
        self.toggled_overlay = 0
        self.flashed = 0
        self.shutdown_done = False

        self.ctrl = web_app.WebLauncherController(
            auto_poll=False,
            client=self.client,
            on_toggle_overlay=lambda: setattr(self, "toggled_overlay", self.toggled_overlay + 1),
            on_flash_window=lambda: setattr(self, "flashed", self.flashed + 1),
            browse_folder_fn=lambda _init: str(self.save_dir),
            on_shutdown_complete=lambda: setattr(self, "shutdown_done", True),
        )

    def tearDown(self) -> None:
        for p in reversed(self.patchers):
            p.stop()
        self.tmp.cleanup()

    def test_initial_state_and_static_config(self) -> None:
        st = self.ctrl.get_state()
        cfg = self.ctrl.get_static_config()
        self.assertEqual(st["profile_name"], web_app.DEFAULT_PROFILE)
        self.assertEqual(st["phase"], "idle")
        self.assertFalse(st["profile_dirty"])
        self.assertEqual(len(st["roster"]), 1)
        self.assertEqual(st["roster"][0]["key"], "att_fact_western_roman_empire")
        self.assertIn("wre_turn1.save", st["saves"])
        self.assertIn("imperial_mode", cfg["setting_help"])

    def test_profile_save_overwrite_and_delete(self) -> None:
        # Save as new profile
        res = self.ctrl.save_profile("my-campaign", save_as=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["state"]["profile_name"], "my-campaign")
        self.assertFalse(res["state"]["profile_dirty"])
        self.assertTrue(res["state"]["can_delete_profile"])

        # Switch back to default, then try saving over my-campaign without force
        res_load = self.ctrl.load_profile(web_app.DEFAULT_PROFILE)
        self.assertTrue(res_load["ok"])
        res_ow = self.ctrl.save_profile("my-campaign", save_as=True, force_overwrite=False)
        self.assertFalse(res_ow["ok"])
        self.assertTrue(res_ow.get("needs_overwrite"))

        # Force overwrite succeeds
        res_ow2 = self.ctrl.save_profile("my-campaign", save_as=True, force_overwrite=True)
        self.assertTrue(res_ow2["ok"])

        # Delete custom profile returns to default
        res_del = self.ctrl.delete_profile("my-campaign")
        self.assertTrue(res_del["ok"])
        self.assertEqual(res_del["state"]["profile_name"], web_app.DEFAULT_PROFILE)

    def test_faction_roster_add_reorder_edit_and_remove(self) -> None:
        # Unknown gibberish rejected
        bad = self.ctrl.add_faction("not_a_real_faction_xyz")
        self.assertFalse(bad["ok"])

        # Add by display name substring ("Huns")
        added = self.ctrl.add_faction("Huns")
        self.assertTrue(added["ok"])
        self.assertEqual(added["added_key"], "att_fact_huns")
        self.assertEqual([r["key"] for r in added["state"]["roster"]], [
            "att_fact_western_roman_empire",
            "att_fact_huns",
        ])

        # Move Huns up
        moved = self.ctrl.move_faction("att_fact_huns", -1)
        self.assertTrue(moved["ok"])
        self.assertEqual([r["key"] for r in moved["state"]["roster"]], [
            "att_fact_huns",
            "att_fact_western_roman_empire",
        ])

        # Edit faction: assign custom prompt + custom model
        edit_data = self.ctrl.get_faction_edit_data("att_fact_huns")
        self.assertTrue(edit_data["ok"])
        applied = self.ctrl.apply_faction_edit("att_fact_huns", {
            "level": "Custom model…",
            "provider": "claude",
            "model": "sonnet",
            "thinking": "low",
            "use_global": False,
            "prompt": "archetype_trickster_schemer.txt",
        })
        self.assertTrue(applied["ok"])
        huns_row = next(r for r in applied["state"]["roster"] if r["key"] == "att_fact_huns")
        self.assertIn("Cunning Trickster", huns_row["prompt"])
        self.assertIn("sonnet", huns_row["level"])

        # Randomize prompts
        rand = self.ctrl.randomize_roster_prompts()
        self.assertTrue(rand["ok"])

        # Remove faction
        rem = self.ctrl.remove_faction("att_fact_huns")
        self.assertTrue(rem["ok"])
        self.assertEqual([r["key"] for r in rem["state"]["roster"]], ["att_fact_western_roman_empire"])

    def test_prompt_library_crud_and_assignment(self) -> None:
        # Read existing prompt
        rd = self.ctrl.read_prompt("custom_test.txt")
        self.assertTrue(rd["ok"])
        self.assertEqual(rd["content"], "Custom prompt instructions.")

        # Save edits
        sv = self.ctrl.save_prompt("custom_test.txt", "Updated doctrine.")
        self.assertTrue(sv["ok"])
        self.assertEqual((self.prompt_dir / "custom_test.txt").read_text(encoding="utf-8").strip(), "Updated doctrine.")

        # Create new prompt & overwrite check
        cr = self.ctrl.create_prompt("my_new_ruler", "Conquer all.")
        self.assertTrue(cr["ok"])
        self.assertEqual(cr["filename"], "my_new_ruler.txt")
        cr_dup = self.ctrl.create_prompt("my_new_ruler", "Other.")
        self.assertFalse(cr_dup["ok"])
        self.assertTrue(cr_dup.get("needs_overwrite"))

        # Assign to faction
        asg = self.ctrl.assign_prompt_to_faction("my_new_ruler.txt", "att_fact_western_roman_empire")
        self.assertTrue(asg["ok"])
        self.assertEqual(self.ctrl.raw["factions"]["att_fact_western_roman_empire"]["prompt"], "my_new_ruler.txt")

        # Delete info mentions assigned faction
        dinfo = self.ctrl.get_prompt_delete_info("my_new_ruler.txt")
        self.assertTrue(dinfo["ok"])
        self.assertIn("Western Roman Empire", dinfo["message"])

        # Delete cleans up reference
        deleted = self.ctrl.delete_prompt("my_new_ruler.txt")
        self.assertTrue(deleted["ok"])
        self.assertNotIn("prompt", self.ctrl.raw["factions"]["att_fact_western_roman_empire"])

        # Protected prompt cannot be deleted
        prot = self.ctrl.delete_prompt("archetype_legend_of_total_war.txt")
        self.assertFalse(prot["ok"])

    def test_memory_viewer_and_limits(self) -> None:
        # Seed memory file for WRE
        mem_file = self.memory_dir / web_app.DEFAULT_PROFILE / "att_fact_western_roman_empire.json"
        mem_file.parent.mkdir(parents=True, exist_ok=True)
        mem_file.write_text(json.dumps({
            "last_turn": 5,
            "current_goal": "Defend Italy",
            "lessons": ["Hold the Alpine passes"],
        }), encoding="utf-8")

        ov = self.ctrl.get_memory_overview()
        self.assertTrue(ov["ok"])
        self.assertIn("Defend Italy", ov["items"][0]["text"])

        reset_res = self.ctrl.reset_faction_memory("att_fact_western_roman_empire")
        self.assertTrue(reset_res["ok"])
        self.assertIn("No saved memory yet", reset_res["items"][0]["text"])

        # Memory limits validation + apply
        lim = self.ctrl.get_memory_limits()
        self.assertTrue(lim["ok"])
        bad_lim = self.ctrl.apply_memory_limits({lim["items"][0]["key"]: 999999})
        self.assertFalse(bad_lim["ok"])
        first = lim["items"][0]
        good_val = min(first["high"], first["default"] + 1)
        ok_lim = self.ctrl.apply_memory_limits({first["key"]: good_val})
        self.assertTrue(ok_lim["ok"])
        self.assertEqual(self.ctrl.raw["memory_limits"][first["key"]], good_val)

    def test_session_lifecycle_feed_chat_and_preflight(self) -> None:
        # Preflight missing bridge shows Fix Bridge button
        self.ctrl.handle_event({
            "event": "preflight",
            "attila_running": False,
            "checks": [
                {"ok": False, "label": "Writer DLL", "detail": "missing"},
            ],
        })
        st = self.ctrl.get_state()
        self.assertTrue(st["show_fix_bridge"])
        self.assertEqual(st["readiness"], "Bridge needs install")

        # Start requires save
        self.ctrl.update_settings({"save_name": "wre_turn1.save"})
        started = self.ctrl.setup_action("start")
        self.assertTrue(started["ok"])
        self.assertEqual(started["switch_tab"], "live")
        self.assertEqual(self.client.sent[-1]["cmd"], "start")

        # Worker transitions to watching
        self.ctrl.handle_event({
            "event": "session",
            "phase": "watching",
            "faction_keys": ["att_fact_western_roman_empire"],
        })
        self.ctrl.handle_event({
            "event": "turn_report",
            "turn": 2,
            "faction_key": "att_fact_western_roman_empire",
            "valid_count": 2,
            "rejected_count": 0,
            "held_seconds": 4.2,
            "summary": "Model plan — Fortify Mediolanum.",
            "orders": [{"type": "construct_building", "reason": "economy"}],
        })
        st2 = self.ctrl.get_state()
        self.assertEqual(st2["phase"], "watching")
        self.assertEqual(st2["turn_display"], "Turn 2")
        self.assertTrue(any("Fortify Mediolanum" in ev["body"] for ev in st2["feed_events"]))

        # Incoming diplomatic message while on Feed tab increments unread & notifies
        self.ctrl.set_active_tab("live")
        self.ctrl.handle_event({
            "event": "chat_history",
            "faction_key": "att_fact_western_roman_empire",
            "messages": [{"sender": "att_fact_western_roman_empire", "recipient": "player", "text": "Hail!", "turn": 2}],
        })
        st3 = self.ctrl.get_state()
        self.assertEqual(st3["total_unread"], 1)

        # Sending chat works when watching
        sent = self.ctrl.send_chat("Let us trade.")
        self.assertTrue(sent["ok"])
        self.assertEqual(self.client.sent[-1]["cmd"], "send_chat")
        self.ctrl.handle_event({"event": "chat_sent", "faction_key": "att_fact_western_roman_empire"})
        self.assertTrue(self.ctrl.get_state()["chat_awaiting"])

        # Switching to chat tab clears unread
        self.ctrl.set_active_tab("chat")
        self.assertEqual(self.ctrl.get_state()["total_unread"], 0)

        # Courts eliminated closes chat
        self.ctrl.handle_event({
            "event": "courts_eliminated",
            "factions": ["att_fact_western_roman_empire"],
            "all_eliminated": False,
        })
        self.assertFalse(self.ctrl.get_state()["can_send_chat"])

    def test_live_scan_prunes_dead_and_flags_invalid(self) -> None:
        self.ctrl.add_faction("Huns")
        self.ctrl.handle_event({
            "event": "factions",
            "campaign": "main_attila",
            "turn": 10,
            "player": "att_fact_eastern_roman_empire",
            "choices": [
                {"key": "att_fact_eastern_roman_empire", "is_human": True},
                {"key": "att_fact_western_roman_empire", "is_human": False},
            ],
        })
        # Huns was missing while WRE survived -> auto-pruned
        st = self.ctrl.get_state()
        self.assertEqual([r["key"] for r in st["roster"]], ["att_fact_western_roman_empire"])
        self.assertIn("Cleared 1 dead/unavailable", st["choice_status"])

    def test_close_guard_dirty_and_clean(self) -> None:
        self.assertEqual(self.ctrl.close_guard()["action"], "close")
        self.ctrl.set_prompt_dirty(True)
        self.assertEqual(self.ctrl.close_guard()["action"], "confirm")
        self.ctrl.set_prompt_dirty(False)
        self.ctrl.update_settings({"save_name": "wre_turn1.save"})
        self.assertEqual(self.ctrl.close_guard()["action"], "confirm")
        # notify_shutdown=False avoids re-entrant destroy when called from FormClosing
        res = self.ctrl.begin_close(force=False, notify_shutdown=False)
        self.assertTrue(res["ok"])
        self.assertTrue(res["done"])
        self.assertTrue(self.client.closed)
        self.assertFalse(self.shutdown_done)

    def test_overlay_borderless_notice_and_chat_sent_seq(self) -> None:
        self.ctrl.set_overlay_visible(True)
        with mock.patch.object(web_app.overlay_mod, "apply_borderless_attila", return_value=(True, "Borderless applied (1920x1080).")):
            res = self.ctrl.apply_borderless()
        self.assertTrue(res["ok"])
        ov_st = self.ctrl.get_overlay_state()
        self.assertEqual(ov_st["hint"], "Borderless applied (1920x1080).")

        seq_before = ov_st["chat_sent_seq"]
        self.ctrl.handle_event({"event": "session", "phase": "watching", "faction_keys": ["att_fact_western_roman_empire"]})
        self.ctrl.handle_event({"event": "chat_sent", "faction_key": "att_fact_western_roman_empire"})
        self.assertEqual(self.ctrl.get_state()["chat_sent_seq"], seq_before + 1)
        self.assertEqual(self.ctrl.get_overlay_state()["chat_sent_seq"], seq_before + 1)

    def test_find_attila_hwnd_ignores_overlay_window_title(self) -> None:
        from campaign_data.launcher import overlay as overlay_mod

        fake_windows = [
            (101, "ATTILA LLM AI", 99999, "attila_llm_ai.exe"),
            (102, "ATTILA LLM AI — Diplomatic Court", 99999, "attila_llm_ai.exe"),
            (103, "Total War: ATTILA", 88888, "attila.exe"),
        ]

        class _FakeUser32:
            def IsWindowVisible(self, hwnd: int) -> bool:
                return True

            def GetWindowTextW(self, hwnd: int, buf: object, _n: int) -> int:
                for h, title, _pid, _exe in fake_windows:
                    if h == hwnd:
                        buf.value = title  # type: ignore[attr-defined]
                        return len(title)
                return 0

            def GetWindowThreadProcessId(self, hwnd: int, pid_ptr: object) -> int:
                import ctypes
                for h, _title, pid, _exe in fake_windows:
                    if h == hwnd:
                        ctypes.cast(pid_ptr, ctypes.POINTER(ctypes.c_ulong)).contents.value = pid
                return 1

            def EnumWindows(self, cb: object, _lparam: int) -> bool:
                for h, *_ in fake_windows:
                    if not cb(h, 0):  # type: ignore[operator]
                        break
                return True

            def FindWindowW(self, _cls: object, _title: object) -> int:
                return 0

        fake_windll = mock.Mock(user32=_FakeUser32())
        with mock.patch.object(overlay_mod.ctypes, "windll", fake_windll), \
             mock.patch.object(overlay_mod, "_process_image_name", side_effect=lambda pid: "attila.exe" if pid == 88888 else "other.exe"):
            self.assertEqual(overlay_mod.find_attila_hwnd(), 103)

        # Even if Attila isn't open, overlay window must never be returned
        fake_windows.pop()
        with mock.patch.object(overlay_mod.ctypes, "windll", fake_windll), \
             mock.patch.object(overlay_mod, "_process_image_name", return_value="other.exe"):
            self.assertEqual(overlay_mod.find_attila_hwnd(), 0)


if __name__ == "__main__":
    unittest.main()
