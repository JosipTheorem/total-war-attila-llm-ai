"""Tests for the pywebview desktop launcher backend, JS/HTML wiring, and feature parity."""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import queue
import re
import tempfile
import time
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
        self.ctrl.set_auto_rivals(0)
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
        self.ctrl.set_auto_rivals(0)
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

    # ---- Simple mode ----

    _CAMPAIGN = {
        "campaign_name": "main_attila", "player_faction": "att_fact_eastern_roman_empire", "turn": 7,
        "regions": [{"key": f"r{i}", "x": i * 10, "y": 0} for i in range(5)],
        "factions": [
            {"key": key, "is_human": i == 0, "regions": [f"r{i}"], "forces": []}
            for i, key in enumerate((
                "att_fact_eastern_roman_empire", "att_fact_huns", "att_fact_western_roman_empire",
                "att_fact_sassanid_empire", "att_fact_franci",
            ))
        ],
    }

    def _simple(self, *agents: str) -> web_app.WebLauncherController:
        """A Simple-mode launcher with Attila installed and these AI apps answering."""
        (self.game_root / "Attila.exe").write_bytes(b"exe")
        ctrl = web_app.WebLauncherController(
            auto_poll=False, client=self.client, browse_folder_fn=lambda _init: str(self.game_root), ui_mode="simple",
        )
        ctrl.model_catalog = {"providers": {
            agent: {"ok": True, "models": {
                "ollama": [{"model": "local-one:7b", "efforts": ["none"]}],
                "claude": [{"model": m, "efforts": ["low", "medium"]} for m in ("opus", "sonnet")],
            }.get(agent, [])}
            for agent in agents
        }}
        ctrl._sync_simple_ai_unlocked()
        return ctrl

    def _pass_checks(self, ctrl: web_app.WebLauncherController, **failed: str) -> None:
        ctrl.setup_action("check")
        ctrl.handle_event({"event": "preflight", "checks": [
            {"ok": label not in failed.values(), "label": label, "detail": ""} for label in ("Writer DLL", "Steam client")
        ]})
        ctrl.handle_event({"event": "session", "phase": "idle"})

    def test_simple_button_always_shows_the_next_step(self) -> None:
        ctrl = self._simple()
        primary = lambda: ctrl.get_state()["simple"]["primary"]
        self._pass_checks(ctrl)
        self.assertIsNone(primary()["action"])
        self.assertIn("one AI app", primary()["hint"])
        self.assertFalse(any(ai["selected"] for ai in ctrl.get_state()["simple"]["ai"]))

        ctrl = self._simple("claude")
        self._pass_checks(ctrl, setup="Writer DLL")
        self.assertEqual(primary()["action"], "install")
        self._pass_checks(ctrl, steam="Steam client")
        self.assertIsNone(primary()["action"])
        self.assertIn("Start Steam", primary()["hint"])
        self._pass_checks(ctrl)
        self.assertEqual((primary()["label"], primary()["action"]), ("Open Attila and start", "start"))

        (self.game_root / "Attila.exe").unlink()
        self.assertEqual(primary()["action"], "find_game")

    def test_simple_picks_the_ai_app_that_answers_until_the_player_chooses(self) -> None:
        ctrl = self._simple("ollama")
        self.assertEqual((ctrl.vars["agent"], ctrl.vars["model"], ctrl.vars["thinking"]), ("ollama", "local-one:7b", "none"))
        ctrl = self._simple("codex", "claude")
        self.assertEqual(ctrl.vars["agent"], "codex")
        self.assertTrue(ctrl.set_simple_options({"ai": "claude", "count": 5, "style": "schemer"})["ok"])
        self.assertEqual((ctrl.vars["agent"], ctrl.vars["model"], ctrl.vars["thinking"]), ("claude", "sonnet", "low"))
        # Choices are saved at once and survive a restart, and closing never asks about unsaved changes.
        self.assertEqual(ctrl.close_guard()["action"], "close")
        again = self._simple("codex", "claude")
        self.assertEqual((again.vars["agent"], again.prefs["count"], again.prefs["style"]), ("claude", 5, "schemer"))
        self.assertEqual(again.set_simple_options({"count": 99, "style": "?", "ai": "?"})["state"]["simple"]["count"], 5)

    def test_simple_mode_supports_player2_and_every_registered_agent(self) -> None:
        self.assertEqual(set(web_app.simple_mode.AI_NAMES), set(profiles.AGENTS))
        ctrl = self._simple("player2")
        self.assertEqual((ctrl.vars["agent"], ctrl.vars["model"], ctrl.vars["thinking"]), ("player2", "", web_app.CLI_DEFAULT))
        st = ctrl.get_state()["simple"]
        self.assertIn("Player2 app", st["ai_note"])
        self.assertTrue(any(ai["id"] == "player2" and ai["ready"] and ai["selected"] for ai in st["ai"]))
        ctrl.model_catalog = {"providers": {"player2": {"ok": False, "models": []}}}
        ctrl.set_simple_options({"ai": "player2"})
        self.assertIn("Player2 app", ctrl.get_state()["simple"]["primary"]["hint"])

    def test_simple_start_attaches_or_launches_and_remembers_rivals(self) -> None:
        ctrl = self._simple("claude")
        started = ctrl.simple_start()
        self.assertTrue(started["ok"])
        self.assertIsNone(started["switch_tab"])
        launch = self.client.sent[-1]
        self.assertEqual((launch["cmd"], launch["profile"]["save_name"]), ("start", "wre_turn1.save"))
        ctrl.handle_event({"event": "session", "phase": "idle"})

        with mock.patch.object(web_app, "is_attila_running", return_value=True):
            ctrl.simple_start()
        attach = self.client.sent[-1]
        self.assertEqual((attach["cmd"], attach["profile"]["save_name"], attach["rivals"]["count"]), ("attach", None, 3))
        ctrl.handle_event({
            "event": "rivals_chosen", "campaign": "main_attila", "player": "att_fact_eastern_roman_empire",
            "factions": ["att_fact_franci"],
        })
        remembered = web_app.simple_mode.load_prefs()["last_rivals"]
        self.assertEqual(remembered, {"main_attila|att_fact_eastern_roman_empire": ["att_fact_franci"]})
        roster = profiles.automatic_roster({}, self._CAMPAIGN, {"count": 2, "style": "conqueror", "remembered": remembered})
        self.assertEqual(roster["watched"], ["att_fact_franci", "att_fact_huns"])

    def test_automatic_rivals_are_opt_in_in_advanced_and_never_change_the_own_list(self) -> None:
        ctrl = self.ctrl
        own = list(ctrl.raw["watched"])
        self.assertEqual(ctrl.get_state()["auto_rivals"], 0)
        self.assertFalse(ctrl.set_auto_rivals(True)["ok"])
        self.assertEqual(ctrl.set_auto_rivals(2)["state"]["auto_rivals"], 2)
        self.assertEqual(ctrl.get_state()["courts"], [])  # they are not known before the campaign is read
        ctrl.phase = "starting"
        ctrl.handle_event({"event": "rivals_chosen", "factions": ["att_fact_franci"], "campaign": "c", "player": "p"})
        ctrl.handle_event({"event": "session", "phase": "watching", "faction_keys": ["att_fact_franci"]})
        self.assertFalse(ctrl.set_auto_rivals(0)["ok"])
        self.assertEqual([item["key"] for item in ctrl.get_memory_overview()["items"]], ["att_fact_franci"])
        ctrl.handle_event({"event": "rivals_changed", "turn": 9, "factions": ["att_fact_huns"],
                           "lost": ["att_fact_franci"], "joined": ["att_fact_huns"]})
        ctrl.handle_event({"event": "session", "phase": "watching", "restarted": True, "faction_keys": ["att_fact_huns"]})
        state = ctrl.get_state()
        self.assertEqual([c["key"] for c in state["courts"]], ["att_fact_huns"])
        self.assertIn("The AI now plays", state["feed_events"][-2]["body"])
        self.assertEqual(ctrl.raw["watched"], own)

    def test_automatic_roster_uses_living_picks_then_biggest_nearby(self) -> None:
        build = lambda **rivals: profiles.automatic_roster({"name": "simple"}, self._CAMPAIGN, rivals)
        self.assertEqual(build(count=2)["watched"], ["att_fact_huns", "att_fact_western_roman_empire"])
        self.assertEqual(build(count=1, picked=["att_fact_franci", "gone"])["watched"], ["att_fact_franci"])
        self.assertEqual(build(count=1, picked=["gone", "att_fact_eastern_roman_empire"])["watched"], ["att_fact_huns"])
        self.assertEqual(build(count=3, style="mixed"), build(count=3, style="mixed"))
        with self.assertRaises(ValueError):
            profiles.automatic_roster({}, {**self._CAMPAIGN, "factions": self._CAMPAIGN["factions"][:1]}, {"count": 3})

    def test_rivals_can_be_chosen_by_name_with_attila_open_or_closed(self) -> None:
        ctrl = self._simple("claude")
        with mock.patch.object(profiles, "cached_state", return_value=None):
            self.assertFalse(ctrl.get_rival_choices()["ok"])
        with mock.patch.object(profiles, "cached_state", return_value=self._CAMPAIGN):
            closed = ctrl.get_rival_choices()
            self.assertEqual([i["key"] for i in closed["items"]][:2], ["att_fact_huns", "att_fact_western_roman_empire"])
            self.assertIn("last campaign", closed["note"])
            ctrl.attila_running = True
            self.assertTrue(ctrl.get_rival_choices()["needs_scan"])
            ctrl.choices_live_scanned = True
            self.assertEqual(ctrl.get_rival_choices()["note"], "")
        ctrl.set_simple_options({"picked": ["att_fact_franci"]})
        with mock.patch.object(web_app, "is_attila_running", return_value=True):
            ctrl.simple_start()
        sent = self.client.sent[-1]["rivals"]
        self.assertEqual(profiles.automatic_roster({}, self._CAMPAIGN, sent)["watched"], ["att_fact_franci"])

    def test_simple_uses_the_newest_save_until_the_player_picks_one(self) -> None:
        self._simple("claude").simple_start()  # stores the profile
        for age, name in ((10, "middle.save"), (20, "newest.save")):
            (self.save_dir / name).write_bytes(b"save")
            os.utime(self.save_dir / name, (time.time() + age,) * 2)
        ctrl = self._simple("claude")
        self.assertEqual(ctrl.vars["save_name"], "newest.save")
        ctrl.set_simple_options({"save_name": "middle.save"})
        (self.save_dir / "later.save").write_bytes(b"save")
        os.utime(self.save_dir / "later.save", (time.time() + 30,) * 2)
        ctrl.refresh_models = mock.Mock()
        ctrl.refresh_all()
        self.assertEqual(ctrl.vars["save_name"], "middle.save")
        self.assertEqual(self._simple("claude").vars["save_name"], "later.save")

    def test_hand_picked_rivals_do_not_come_back_as_automatic(self) -> None:
        ctrl = self._simple("claude")
        ctrl.set_simple_options({"picked": ["att_fact_franci"]})
        chosen = {"event": "rivals_chosen", "campaign": "main_attila", "player": "att_fact_eastern_roman_empire"}
        ctrl.handle_event({**chosen, "factions": ["att_fact_franci"]})
        self.assertEqual(ctrl.prefs["last_rivals"], {})
        ctrl.set_simple_options({"count": 1})
        ctrl.handle_event({**chosen, "factions": ["att_fact_huns"]})
        self.assertEqual(list(ctrl.prefs["last_rivals"].values()), [["att_fact_huns"]])

    def test_a_scan_started_in_simple_mode_never_changes_an_advanced_profile(self) -> None:
        ctrl = self._simple("claude")
        ctrl.set_ui_mode("advanced")
        ctrl.set_auto_rivals(0)
        ctrl.raw["watched"] = ["att_fact_franci", "mk_fact_venice"]
        ctrl._advanced_profile = ctrl.profile_name
        scanned = {
            "event": "factions", "player": "att_fact_eastern_roman_empire", "campaign": "main_attila", "turn": 3,
            "choices": profiles.faction_choices(self._CAMPAIGN),
        }
        ctrl._scan_from_simple, ctrl.phase, ctrl.setup_request = True, "checking", "scan"
        ctrl.handle_event(scanned)
        self.assertEqual(ctrl.raw["watched"], ["att_fact_franci", "mk_fact_venice"])
        self.assertFalse(ctrl.set_simple_options({"picked": ["att_fact_franci"]})["ok"])
        ctrl.handle_event({"event": "session", "phase": "idle"})
        ctrl.setup_action("scan")  # Advanced's own scan still cleans the roster, as before
        ctrl.handle_event(scanned)
        self.assertEqual(ctrl.raw["watched"], ["att_fact_franci"])

    def test_simple_keeps_the_game_folder_and_scans_after_a_running_check(self) -> None:
        ctrl = self._simple("claude")
        other = self.game_root.parent / "other_attila"
        other.mkdir()
        ctrl.update_settings({"game_root": str(other)})
        self.assertEqual(self._simple("claude").vars["game_root"], str(other))

        ctrl.phase, ctrl.setup_request = "checking", "check"
        ctrl.refresh_models = mock.Mock()
        with mock.patch.object(web_app, "is_attila_running", return_value=True):
            ctrl.attila_running = True
            self.assertTrue(ctrl.get_rival_choices()["checking"])
            ctrl.refresh_all()
        self.assertTrue(ctrl._scan_after_check)
        ctrl.set_ui_mode("advanced")
        self.assertFalse(ctrl._scan_after_check)

    def test_switching_modes_keeps_the_advanced_profile_untouched(self) -> None:
        before = self.ctrl.get_state()
        self.assertEqual(self.ctrl.set_ui_mode("simple")["state"]["profile_name"], "simple-mode")
        self.assertEqual(web_app.simple_mode.load_prefs()["mode"], "simple")
        self.ctrl.set_active_tab("play")
        after = self.ctrl.set_ui_mode("advanced")["state"]
        for key in ("profile_name", "settings", "roster", "profile_dirty"):
            self.assertEqual(after[key], before[key])
        self.assertIsNone(after["simple"])
        self.ctrl.phase = "watching"
        self.assertFalse(self.ctrl.set_ui_mode("simple")["ok"])

    def test_refresh_all_rechecks_and_scans_an_open_campaign_in_simple_mode(self) -> None:
        ctrl = self._simple("claude")
        (self.save_dir / "newer.save").write_bytes(b"save")
        with (
            mock.patch.object(web_app, "is_attila_running", return_value=True),
            mock.patch.object(ctrl, "refresh_models") as models,
            mock.patch.object(ctrl, "setup_action") as action,
        ):
            state = ctrl.refresh_all()["state"]
            self.assertIn("newer.save", state["saves"])
            models.assert_called_once()
            ctrl.handle_event({"event": "session", "phase": "idle"})
            for thread in [t for t in web_app.threading.enumerate() if t.name == "simple-scan"]:
                thread.join(2)
            action.assert_called_once_with("scan")

    def test_a_used_up_ai_plan_is_explained_until_the_ai_is_back(self) -> None:
        ctrl = self.ctrl
        ctrl.phase = "watching"
        until = datetime.now().replace(hour=23, minute=59)
        ctrl.handle_event({"event": "ai_unavailable", "agent": "claude", "limit": True, "factions": ["f1"],
                           "until": until.isoformat(timespec="minutes"), "reason": "limit"})
        state = ctrl.get_state()
        self.assertIn("Claude has reached its usage limit. Attila's own AI plays", state["ai_pause"])
        self.assertIn("until 23:59", state["ai_pause"])
        self.assertFalse(ctrl.session_error)
        ctrl.handle_event({"event": "ai_available", "factions": ["f1"], "still_paused": []})
        self.assertEqual(ctrl.get_state()["ai_pause"], "")

        # Two AI apps paused at once: when one returns, the banner keeps only the one still paused.
        ctrl.handle_event({"event": "ai_unavailable", "agent": "claude", "limit": True, "factions": ["f1"],
                           "until": until.isoformat(timespec="minutes"), "reason": "limit"})
        ctrl.handle_event({"event": "ai_unavailable", "agent": "codex", "limit": True, "factions": ["f2"],
                           "until": until.replace(hour=22, minute=30).isoformat(timespec="minutes"), "reason": "limit"})
        ctrl.handle_event({"event": "ai_available", "factions": ["f2"], "still_paused": ["f1"]})
        remaining = ctrl.get_state()["ai_pause"]
        self.assertIn("Claude", remaining)
        self.assertNotIn("ChatGPT", remaining)
        ctrl.handle_event({"event": "ai_available", "factions": ["f1"], "still_paused": []})
        self.assertEqual(ctrl.get_state()["ai_pause"], "")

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

    def test_simple_mode_accepts_custom_nearby_rival_count(self) -> None:
        ctrl = self._simple("codex")
        res = ctrl.set_simple_options({"count": 7})
        self.assertTrue(res["ok"])
        self.assertEqual(res["state"]["simple"]["count"], 7)
        self.assertEqual(res["state"]["simple"]["max_count"], web_app.simple_mode.MAX_AUTO_RIVALS)
        # Invalid counts (0, negative, bool, above max) are ignored and leave 7 intact.
        for bad in (0, -3, True, web_app.simple_mode.MAX_AUTO_RIVALS + 1, "8"):
            ctrl.set_simple_options({"count": bad})
            self.assertEqual(ctrl.get_state()["simple"]["count"], 7)
        # Persisted custom count reloads cleanly.
        self.assertEqual(web_app.simple_mode.load_prefs()["count"], 7)


if __name__ == "__main__":
    unittest.main()
