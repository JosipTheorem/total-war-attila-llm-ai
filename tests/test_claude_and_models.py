"""Offline tests for ai_agent/claude_agent and ai_agent/model_catalog (no real CLI is run)."""

from __future__ import annotations

import json
import queue as py_queue
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ai_agent import model_catalog  # noqa: E402
from ai_agent.claude_agent import client as claude_client  # noqa: E402

NEW_HELP = """Usage: claude [options] [command] [prompt]
  --model <model>        Model for the current session. Provide an alias for the latest model (e.g. 'sonnet' or 'opus') or a model's full name (e.g. 'claude-sonnet-4-5-20250929').
  --effort <level>       Effort level (choices: "low", "medium", "high", "max")
  --system-prompt <prompt>  System prompt to use for the session
  --tools <tools...>     Specify the list of available tools. Use "" to disable all tools.
  --strict-mcp-config    Only use MCP servers from --mcp-config
  --no-session-persistence  Disable session persistence
"""
OLD_HELP = "Usage: claude [options]\n  --model <model>  Model alias e.g. 'sonnet'\n"


class TestClaudeAgent(unittest.TestCase):
    def test_find_claude_uses_path_first(self) -> None:
        with mock.patch.object(claude_client.shutil, "which", return_value="C:/bin/claude.exe"):
            self.assertEqual(claude_client.find_claude(), "C:/bin/claude.exe")

    def test_find_claude_fails_when_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            claude_client.shutil, "which", return_value=None
        ), mock.patch.object(claude_client.Path, "home", return_value=Path(tmp)), mock.patch.dict(
            claude_client.os.environ, {"APPDATA": tmp}
        ):
            with self.assertRaises(FileNotFoundError):
                claude_client.find_claude()

    def test_build_command_only_uses_flags_the_cli_lists(self) -> None:
        cmd = claude_client.build_command("claude", model="sonnet", thinking="high", help_text=NEW_HELP)
        self.assertEqual(cmd[:2], ["claude", "-p"])
        self.assertIn("stream-json", cmd)
        self.assertEqual(cmd[cmd.index("--model") + 1], "sonnet")
        self.assertEqual(cmd[cmd.index("--effort") + 1], "high")
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertIn("--strict-mcp-config", cmd)
        self.assertIn("--system-prompt", cmd)

        old = claude_client.build_command("claude", model="opus", thinking="high", help_text=OLD_HELP)
        for flag in ("--effort", "--tools", "--strict-mcp-config", "--system-prompt", "--no-session-persistence"):
            self.assertNotIn(flag, old)
        env = claude_client.build_env("high", OLD_HELP)
        self.assertEqual(env["MAX_THINKING_TOKENS"], "31999")

    def test_build_command_skips_settings_skills_and_prompts_when_listed(self) -> None:
        help_2_1_332 = NEW_HELP + (
            "  --setting-sources <sources>  Comma-separated list of setting sources to load (user, project, local).\n"
            "  --safe-mode            Start with all customizations disabled\n"
            "  --disable-slash-commands  Disable all skills and commands\n"
            "  --permission-prompts <target>  Who answers permission prompts with --print\n"
            "  --bare                 Minimal mode (API key auth only)\n"
        )
        cmd = claude_client.build_command("claude", model="haiku", help_text=help_2_1_332)
        self.assertEqual(cmd[cmd.index("--setting-sources") + 1], "")
        self.assertIn("--safe-mode", cmd)
        self.assertIn("--disable-slash-commands", cmd)
        self.assertEqual(cmd[cmd.index("--permission-prompts") + 1], "none")
        self.assertNotIn("--bare", cmd)  # --bare ignores the subscription login
        for flag in ("--setting-sources", "--safe-mode", "--disable-slash-commands", "--permission-prompts"):
            self.assertNotIn(flag, claude_client.build_command("claude", help_text=NEW_HELP))

    def test_build_env_turns_off_nonessential_traffic_but_respects_user_values(self) -> None:
        with mock.patch.dict(claude_client.os.environ, {}, clear=False):
            claude_client.os.environ.pop("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", None)
            claude_client.os.environ.pop("CLAUDE_CODE_DISABLE_AUTO_MEMORY", None)
            env = claude_client.build_env(None, NEW_HELP)
            self.assertEqual(env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"], "1")
            self.assertEqual(env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"], "1")
        with mock.patch.dict(claude_client.os.environ, {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "0"}):
            self.assertEqual(claude_client.build_env(None, NEW_HELP)["CLAUDE_CODE_DISABLE_AUTO_MEMORY"], "0")

    def test_api_key_is_not_passed_unless_allowed(self) -> None:
        with mock.patch.dict(claude_client.os.environ, {"ANTHROPIC_API_KEY": "sk-test"}, clear=False):
            self.assertNotIn("ANTHROPIC_API_KEY", claude_client.build_env(None, NEW_HELP))
            with mock.patch.dict(claude_client.os.environ, {"TW_CLAUDE_ALLOW_API_KEY": "1"}):
                self.assertEqual(claude_client.build_env(None, NEW_HELP)["ANTHROPIC_API_KEY"], "sk-test")

    def test_parse_response(self) -> None:
        self.assertEqual(claude_client.parse_response(json.dumps({"type": "result", "subtype": "success",
                                                                   "is_error": False, "result": " hi "})), "hi")
        stream = "\n".join([json.dumps({"type": "system"}), json.dumps({"type": "result", "subtype": "success",
                                                                        "result": "done"})])
        self.assertEqual(claude_client.parse_response(stream), "done")
        with self.assertRaises(RuntimeError):
            claude_client.parse_response(json.dumps({"type": "result", "is_error": True, "result": "limit reached"}))

    def test_send_message_runs_in_temp_dir(self) -> None:
        fake = mock.Mock(returncode=0, stdout=json.dumps({"type": "result", "subtype": "success", "result": "{}"}),
                         stderr="")
        with mock.patch.object(claude_client, "find_claude", return_value="claude"), mock.patch.object(
            claude_client, "cli_help", return_value=NEW_HELP
        ), mock.patch.object(claude_client.subprocess, "run", return_value=fake) as run:
            self.assertEqual(claude_client.send_message("hello", model="sonnet"), "{}")
        kwargs = run.call_args.kwargs
        self.assertEqual(kwargs["input"], "hello")
        self.assertIn("tw_claude_", kwargs["cwd"])

    def test_claude_session_multi_turn_stream_json(self) -> None:
        written: list[dict] = []
        out: py_queue.Queue[str] = py_queue.Queue()

        class FakeStdin:
            closed = False

            def write(self, data: str) -> int:
                written.append(json.loads(data))
                out.put(json.dumps({"type": "result", "subtype": "success", "session_id": "s1",
                                    "result": f"reply-{len(written)}"}) + "\n")
                return len(data)

            def flush(self) -> None:
                pass

            def close(self) -> None:
                self.closed = True
                out.put("")

        class FakeStdout:
            def __iter__(self):
                while (line := out.get()) != "":
                    yield line

        class FakePopen:
            def __init__(self, *args, **kwargs) -> None:
                self.kwargs = kwargs
                self.stdin, self.stdout, self.stderr = FakeStdin(), FakeStdout(), iter(())
                self.returncode = None

            def poll(self):
                return self.returncode

            def wait(self, timeout=None):
                self.returncode = 0
                return 0

            def kill(self) -> None:
                self.returncode = -9

        with mock.patch.object(claude_client, "find_claude", return_value="claude"), mock.patch.object(
            claude_client, "cli_help", return_value=NEW_HELP
        ), mock.patch.object(claude_client.subprocess, "Popen", side_effect=FakePopen) as popen:
            with claude_client.ClaudeSession(model="sonnet", thinking="low", timeout=5.0) as sess:
                self.assertEqual(sess.ask("Turn 1"), "reply-1")
                self.assertEqual(sess.ask("Turn 2"), "reply-2")
                self.assertEqual(sess.session_id, "s1")
        popen.assert_called_once()
        self.assertEqual([w["message"]["content"] for w in written], ["Turn 1", "Turn 2"])
        self.assertEqual(written[0]["type"], "user")

    def test_turn_session_uses_claude_session(self) -> None:
        from ai_agent.faction_ai import planner

        sess = planner.TurnSession(agent="claude", model="sonnet", thinking="low")
        self.assertEqual(sess.session_kind, "claude_session")
        sess.close()


class TestModelCatalog(unittest.TestCase):
    def test_parse_codex_models(self) -> None:
        entries = [
            {"id": "a", "model": "gpt-x", "displayName": "GPT X", "isDefault": True,
             "supportedReasoningEfforts": [{"reasoningEffort": "low"}, {"reasoningEffort": "high"}],
             "defaultReasoningEffort": "low"},
            {"model": "gpt-mini", "supportedReasoningEfforts": ["minimal", "low"]},
            {"model": "secret", "hidden": True},
        ]
        models = model_catalog.parse_codex_models(entries)
        self.assertEqual([m["model"] for m in models], ["gpt-x", "gpt-mini"])
        self.assertEqual(models[0]["efforts"], ["low", "high"])
        self.assertTrue(models[0]["is_default"])
        self.assertEqual(models[1]["efforts"], ["minimal", "low"])

    def test_parse_agy_models_text_and_json(self) -> None:
        text = "Available models:\n  * gemini-3.8-flash-low (default)\n  - gemini-4-argon-medium\n\nUse --model to pick.\n"
        rows = model_catalog.parse_agy_models(text)
        self.assertEqual([r["model"] for r in rows], ["gemini-3.8-flash-low", "gemini-4-argon-medium"])
        self.assertTrue(rows[0]["is_default"])
        rows = model_catalog.parse_agy_models(json.dumps({"models": [{"id": "gemini-z"}, "claude-opus-5-5-medium"]}))
        self.assertEqual([r["model"] for r in rows], ["gemini-z", "claude-opus-5-5-medium"])

    def test_discover_agy_offers_suffix_effort_only(self) -> None:
        def fake_run(cmd, timeout):
            if cmd[-1] == "models":
                return mock.Mock(returncode=0, stdout="gemini-3.8-flash-low\ngemini-plain\n", stderr="")
            return mock.Mock(returncode=0, stdout="  --effort <e>  Thinking effort (low|medium|high)\n", stderr="")

        with mock.patch.object(model_catalog.agy_client, "find_agy", return_value="agy"), mock.patch.object(
            model_catalog, "_run", side_effect=fake_run
        ):
            models = {m["model"]: m for m in model_catalog.discover_agy()}
        self.assertEqual(models["gemini-3.8-flash-low"]["efforts"], ["low"])
        self.assertEqual(models["gemini-plain"]["efforts"], ["low", "medium", "high"])

    def test_discover_claude_reads_help(self) -> None:
        with mock.patch.object(model_catalog.claude_client, "find_claude", return_value="claude"), mock.patch.object(
            model_catalog.claude_client, "cli_help", return_value=NEW_HELP
        ):
            models = model_catalog.discover_claude()
        self.assertEqual([m["model"] for m in models], ["sonnet", "opus", "haiku"])
        self.assertEqual(models[0]["efforts"], ["low", "medium", "high", "max"])

    def test_discover_all_never_raises_and_merge_keeps_cache(self) -> None:
        with mock.patch.dict(model_catalog.DISCOVERERS, {
            "agy": mock.Mock(side_effect=FileNotFoundError("agy missing")),
            "codex": mock.Mock(return_value=[model_catalog._model("gpt-x", efforts=["low"])]),
            "claude": mock.Mock(return_value=[]),
        }):
            fresh = model_catalog.discover_all()
        self.assertFalse(fresh["providers"]["agy"]["ok"])
        self.assertIn("agy missing", fresh["providers"]["agy"]["error"])
        old = {"providers": {"agy": {"ok": True, "models": [model_catalog._model("gemini-a", efforts=["low"])]}}}
        merged = model_catalog.merge_catalog(old, fresh)
        self.assertEqual(model_catalog.models_for(merged, "agy")[0]["model"], "gemini-a")
        self.assertTrue(merged["providers"]["agy"]["stale"])
        self.assertEqual(model_catalog.efforts_for(merged, "codex", "gpt-x"), ["low"])
        self.assertEqual(model_catalog.efforts_for(merged, "codex", "nope"), [])

    def test_cache_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cache.json"
            model_catalog.save_cache(path, {"providers": {"codex": {"models": []}}})
            self.assertEqual(model_catalog.load_cache(path)["providers"]["codex"]["models"], [])
            self.assertEqual(model_catalog.load_cache(Path(tmp) / "missing.json"), {})


class TestProfilesAcceptClaude(unittest.TestCase):
    def test_claude_and_provider_reported_efforts_validate(self) -> None:
        from ai_agent.faction_ai import config
        from campaign_data.launcher import profiles

        self.assertIn("claude", profiles.AGENTS)
        base = config.AISettings("agy", "gemini-3.8-flash-low", "low")
        self.assertEqual(profiles._ai({"agent": "claude", "model": "sonnet", "thinking": "max"}, base),
                         config.AISettings("claude", "sonnet", "max"))
        with self.assertRaises(ValueError):
            profiles._ai({"agent": "claude", "model": "sonnet", "thinking": "Robert'); DROP"}, base)
        with self.assertRaises(ValueError):
            profiles._ai({"agent": "llama"}, base)


class NewestMediumModelTests(unittest.TestCase):
    @staticmethod
    def _pick(agent: str, *names: str, default: str | None = None) -> tuple[str | None, str | None]:
        rows = []
        for name in names:
            suffix = model_catalog._EFFORT_SUFFIX.search(name)
            efforts = [suffix.group(1)] if suffix else [] if "orchestrator" in name else ["low", "medium", "high"]
            rows.append(model_catalog._model(name, efforts=efforts, is_default=name == default))
        return model_catalog.newest_medium({"providers": {agent: {"models": rows}}}, agent)

    def test_newest_version_of_the_medium_family_wins(self) -> None:
        self.assertEqual(self._pick("codex", "gpt-6.2-sol", "gpt-5.6-terra", "gpt-6.1-terra", "gpt-6-luna"), ("gpt-6.1-terra", "low"))
        self.assertEqual(self._pick("codex", "gpt-9.9-terra", "gpt-10-terra"), ("gpt-10-terra", "low"))
        self.assertEqual(self._pick("claude", "opus", "haiku", "sonnet"), ("sonnet", "low"))
        self.assertEqual(
            self._pick("agy", "gemini-pro-orchestrator-neon", "gemini-4-carbon-medium", "gemini-4-neon-high",
                       "gemini-4-neon-low", "gemini-helium-medium", "gemini-helium-low", "gemini-4-hydrogen-low", "claude-sonnet-5-5-medium"),
            ("gemini-helium-low", "low"),
        )

    def test_accounts_and_families_without_a_known_medium_model(self) -> None:
        self.assertEqual(self._pick("agy", "gemini-4-hydrogen-low", "gemini-4-hydrogen-medium"), ("gemini-4-hydrogen-low", "low"))
        self.assertEqual(self._pick("codex", "gpt-7-new", "gpt-7-other", default="gpt-7-other"), ("gpt-7-other", "low"))
        self.assertEqual(self._pick("codex"), (None, "low"))

    def test_ollama_uses_the_middle_installed_model_without_thinking(self) -> None:
        self.assertEqual(self._pick("ollama", "big:70b", "tiny:500m", "mid:9b"), ("mid:9b", "none"))
        self.assertEqual(self._pick("ollama"), (None, "none"))

    def test_player2_uses_app_default_without_thinking(self) -> None:
        self.assertEqual(self._pick("player2", "gpt-oss-120b", "deepseek-flash"), (None, None))
        self.assertEqual(self._pick("player2"), (None, None))


if __name__ == "__main__":
    unittest.main()
