"""Unit tests for ai_agent.doctor and its WebLauncherController integration."""

from __future__ import annotations

import io
import json
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

from ai_agent import doctor
from campaign_data.launcher import web_app


class DoctorTests(unittest.TestCase):
    def test_missing_clis_give_install_hints_and_commands(self) -> None:
        with (
            mock.patch.object(doctor.agy_client, "find_agy", side_effect=FileNotFoundError("no agy")),
            mock.patch.object(doctor.codex_client, "find_codex", side_effect=FileNotFoundError("no codex")),
            mock.patch.object(doctor.claude_client, "find_claude", side_effect=FileNotFoundError("no claude")),
            mock.patch.object(doctor.ollama_client, "find_ollama", side_effect=RuntimeError("offline")),
            mock.patch.object(doctor.shutil, "which", return_value=None),
            mock.patch.object(doctor.player2_client, "health", side_effect=RuntimeError("not running")),
        ):
            report = doctor.run_doctor(catalog={"providers": {}})

        self.assertFalse(report["ok"])
        self.assertEqual(report["ready_ai_count"], 0)
        self.assertEqual(report["headline_tone"], "error")
        by_id = {c["id"]: c for c in report["ai_checks"]}
        self.assertEqual(by_id["agy"]["summary"], "Not installed")
        self.assertEqual(by_id["codex"]["command"], "npm install -g @openai/codex")
        self.assertIn("claude.ai/install.ps1", by_id["claude"]["command"])
        self.assertEqual(by_id["ollama"]["url"], "https://ollama.com")
        self.assertEqual(by_id["player2"]["url"], "https://player2.game")

    def test_auth_and_running_states_give_actionable_commands(self) -> None:
        catalog = {
            "providers": {
                "agy": {"ok": False, "error": "401 Unauthorized: please sign in", "models": []},
                "codex": {"ok": False, "error": "not logged in — run codex login", "models": []},
                "claude": {"ok": True, "error": None, "models": [{"model": "sonnet"}]},
                "ollama": {"ok": True, "error": None, "models": []},
                "player2": {"ok": False, "error": "401", "models": []},
            }
        }
        p2_err = doctor.player2_client.Player2HTTPError("Player2: not signed in.", 401)
        with (
            mock.patch.object(doctor.agy_client, "find_agy", return_value="C:/bin/agy.exe"),
            mock.patch.object(doctor.codex_client, "find_codex", return_value="C:/bin/codex.exe"),
            mock.patch.object(doctor.claude_client, "find_claude", return_value="C:/bin/claude.exe"),
            mock.patch.object(doctor.ollama_client, "find_ollama", return_value="http://127.0.0.1:11434"),
            mock.patch.object(doctor.player2_client, "health", return_value={"client_version": "0.10.97"}),
            mock.patch.object(doctor.player2_client, "joules", side_effect=p2_err),
        ):
            report = doctor.run_doctor(catalog=catalog)

        self.assertTrue(report["ok"])
        self.assertEqual(report["ready_ai_count"], 1)
        self.assertEqual(report["headline_tone"], "good")
        by_id = {c["id"]: c for c in report["ai_checks"]}
        self.assertEqual(by_id["agy"]["summary"], "Not signed in")
        self.assertEqual(by_id["agy"]["command"], "agy login")
        self.assertEqual(by_id["codex"]["summary"], "Not signed in")
        self.assertEqual(by_id["codex"]["command"], "codex login")
        self.assertEqual(by_id["claude"]["status"], "ok")
        self.assertEqual(by_id["ollama"]["summary"], "No models downloaded")
        self.assertEqual(by_id["ollama"]["command"], "ollama pull qwen3.5:9b")
        self.assertEqual(by_id["player2"]["summary"], "Not signed in")

    def test_ollama_installed_but_not_running_suggests_serve(self) -> None:
        with (
            mock.patch.object(doctor.ollama_client, "find_ollama", side_effect=RuntimeError("refused")),
            mock.patch.object(doctor.shutil, "which", return_value="C:/Program Files/Ollama/ollama.exe"),
        ):
            item = doctor.check_ollama(catalog_entry={"ok": False, "error": "refused", "models": []})
        self.assertEqual(item["status"], "warn")
        self.assertEqual(item["summary"], "App not running")
        self.assertEqual(item["command"], "ollama serve")

    def test_player2_ready_and_zero_joules(self) -> None:
        with (
            mock.patch.object(doctor.player2_client, "health", return_value={"client_version": "0.10.97"}),
            mock.patch.object(doctor.player2_client, "joules", return_value={"joules": 42, "patron_tier": ""}),
        ):
            ok_item = doctor.check_player2()
        self.assertEqual(ok_item["status"], "ok")
        self.assertIn("42 Joules", ok_item["summary"])

        with (
            mock.patch.object(doctor.player2_client, "health", return_value={"client_version": "0.10.97"}),
            mock.patch.object(doctor.player2_client, "joules", return_value={"joules": 0, "patron_tier": ""}),
        ):
            empty_item = doctor.check_player2()
        self.assertEqual(empty_item["status"], "warn")
        self.assertIn("0 credits", empty_item["summary"])

    def test_diagnose_preflight_checks_adds_bridge_and_vanilla_actions(self) -> None:
        raw_checks = [
            {"label": "Attila and Steam App ID", "ok": True, "detail": "C:/Attila/Attila.exe"},
            {"label": "Writer DLL", "ok": False, "detail": "missing"},
            {"label": "Active mod list", "ok": False, "detail": "used_mods.txt empty"},
            {"label": "agy CLI", "ok": True, "detail": "C:/agy.exe"},  # skipped (covered by AI section)
        ]
        diagnosed = doctor.diagnose_preflight_checks(raw_checks)
        names = [c["name"] for c in diagnosed]
        self.assertNotIn("agy CLI", names)
        by_name = {c["name"]: c for c in diagnosed}
        self.assertEqual(by_name["Attila and Steam App ID"]["status"], "ok")
        self.assertEqual(by_name["Writer DLL"]["action"], "install_bridge")
        self.assertIn("state_writer/install.py", by_name["Writer DLL"]["command"])
        self.assertEqual(by_name["Active mod list"]["action"], "enable_vanilla")

    def test_cli_json_always_exits_zero(self) -> None:
        fake_report = {
            "ok": False,
            "checked_at": 1.0,
            "ready_ai_count": 0,
            "total_ai_count": 1,
            "headline": "No AI app is ready yet",
            "headline_tone": "error",
            "ai_checks": [],
            "game_checks": [],
        }
        buf = io.StringIO()
        with mock.patch.object(doctor, "run_doctor", return_value=fake_report), redirect_stdout(buf):
            code = doctor.main(["--json", "--agent", "agy"])
        self.assertEqual(code, 0)
        parsed = json.loads(buf.getvalue())
        self.assertFalse(parsed["ok"])

    def test_web_launcher_controller_runs_doctor_and_exposes_state(self) -> None:
        fake_report = {
            "ok": True,
            "checked_at": 1.0,
            "ready_ai_count": 2,
            "total_ai_count": 5,
            "headline": "All systems ready · 2 of 5 AI apps available.",
            "headline_tone": "good",
            "ai_checks": [
                {"id": "agy", "group": "ai", "name": "Antigravity (Gemini)", "status": "ok", "summary": "Ready · 3 models"}
            ],
            "game_checks": [],
        }
        ctrl = web_app.WebLauncherController(auto_poll=False)
        with mock.patch.object(web_app.doctor, "run_doctor", return_value=fake_report):
            res = ctrl.run_doctor(refresh_models=False)
            self.assertTrue(res["ok"])
            deadline = time.monotonic() + 5.0
            while ctrl.get_state()["doctor_running"] and time.monotonic() < deadline:
                time.sleep(0.02)
        state = ctrl.get_state()
        self.assertFalse(state["doctor_running"])
        self.assertIsNotNone(state["doctor_report"])
        self.assertTrue(state["doctor_report"]["ok"])
        self.assertEqual(state["doctor_report"]["ready_ai_count"], 2)


if __name__ == "__main__":
    unittest.main()
