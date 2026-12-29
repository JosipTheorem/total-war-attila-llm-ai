"""Offline unit tests for ai_agent/codex_agent and ai_agent/agy_agent."""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ai_agent.agy_agent import client as agy_client  # noqa: E402
from ai_agent.codex_agent import client as codex_client  # noqa: E402

FAKE_FEATURES = frozenset({"plugins", "shell_tool", "multi_agent"})
FAKE_MCP = ("node_repl",)
REAL_CLI_FEATURES = codex_client.cli_features
REAL_USER_MCP_SERVERS = codex_client.user_mcp_servers
FAKE_LEAN_CATALOG = json.dumps({"models": [{"slug": "gpt-6-luna", "supported_reasoning_levels": []}]})
AGY_HELP = "Usage of agy.exe:\n  --disable-slash-commands  Disable slash command\n  --sandbox  Run in a sandbox\n"


def _patch_cli_probes(test: unittest.TestCase) -> None:
    """Keep `codex features list` / `agy --help` probes off subprocess.run mocks."""
    for target, name, value in (
        (codex_client, "cli_features", FAKE_FEATURES),
        (codex_client, "user_mcp_servers", FAKE_MCP),
        (codex_client, "lean_model_catalog", FAKE_LEAN_CATALOG),
        (agy_client, "cli_help", AGY_HELP),
    ):
        patcher = mock.patch.object(target, name, return_value=value)
        patcher.start()
        test.addCleanup(patcher.stop)


class TestCodexAgent(unittest.TestCase):
    def setUp(self) -> None:
        _patch_cli_probes(self)

    def _without_store_app(self) -> None:
        for name, value in (("_store_codex_from_registry", []), ("_store_codex_from_powershell", None)):
            patcher = mock.patch.object(codex_client, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_find_codex_uses_path_first(self) -> None:
        with mock.patch.object(codex_client.shutil, "which", return_value="C:/bin/codex.exe"):
            self.assertEqual(codex_client.find_codex(), "C:/bin/codex.exe")

    def test_find_codex_discovers_windows_fallback(self) -> None:
        self._without_store_app()
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            exe = home / ".codex" / ".sandbox-bin" / "codex.exe"
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"MZ")
            with mock.patch.object(codex_client.shutil, "which", return_value=None), mock.patch.object(
                codex_client.Path, "home", return_value=home
            ), mock.patch.dict(codex_client.os.environ, {"LOCALAPPDATA": td, "CODEX_HOME": td}):
                self.assertEqual(codex_client.find_codex(), str(exe))

    def test_find_codex_fails_when_missing(self) -> None:
        self._without_store_app()
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(codex_client.shutil, "which", return_value=None), mock.patch.object(
                codex_client.Path, "home", return_value=Path(td)
            ), mock.patch.dict(codex_client.os.environ, {"APPDATA": td, "LOCALAPPDATA": td, "CODEX_HOME": td}):
                with self.assertRaises(FileNotFoundError):
                    codex_client.find_codex()

    def test_dry_run_maps_model_and_reasoning_effort(self) -> None:
        with mock.patch.object(codex_client, "find_codex", return_value="C:/fake/codex.exe"), mock.patch.object(
            codex_client.subprocess, "run"
        ) as run_mock:
            out = codex_client.send_message(
                "Ping",
                model="gpt-6.1-sol",
                reasoning_effort="low",
                timeout=30,
                dry_run=True,
            )
        run_mock.assert_not_called()
        args = out["arguments"]
        self.assertEqual(args[:4], ["C:/fake/codex.exe", "exec", "--ephemeral", "--skip-git-repo-check"])
        self.assertIn("--model", args)
        self.assertIn("gpt-6.1-sol", args)
        self.assertIn('model_reasoning_effort="low"', args)
        self.assertEqual(args[-1], "-")

    def test_send_message_returns_reply_and_handles_failure(self) -> None:
        def fake_ok(cmd, **kwargs):
            idx = cmd.index("--output-last-message")
            Path(cmd[idx + 1]).write_text("OK\n", encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with mock.patch.object(codex_client, "find_codex", return_value="C:/fake/codex.exe"), mock.patch.object(
            codex_client.subprocess, "run", side_effect=fake_ok
        ):
            self.assertEqual(codex_client.send_message("Ping"), "OK")

        with mock.patch.object(codex_client, "find_codex", return_value="C:/fake/codex.exe"), mock.patch.object(
            codex_client.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, stdout="", stderr="failed")
        ):
            with self.assertRaises(RuntimeError):
                codex_client.send_message("Ping")

    def test_cli_dry_run(self) -> None:
        buf = io.StringIO()
        with mock.patch.object(codex_client, "find_codex", return_value="C:/fake/codex.exe"), contextlib.redirect_stdout(buf):
            rc = codex_client.main(["--dry-run", "--prompt", "Hi", "--model", "gpt-6.1-sol", "--reasoning-effort", "high"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue())["reasoning_effort"], "high")

    def test_codex_session_exec_and_resume(self) -> None:
        calls: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            idx = cmd.index("--output-last-message")
            out_path = Path(cmd[idx + 1])
            if len(calls) == 1:
                out_path.write_text('{"orders": []}\n', encoding="utf-8")
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    stdout=json.dumps({"type": "thread.started", "thread_id": "tid-123"}) + "\n",
                    stderr="",
                )
            out_path.write_text('{"orders": [{"type": "hold"}]}\n', encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, stdout="{}\n", stderr="")

        with mock.patch.object(codex_client, "find_codex", return_value="C:/fake/codex.exe"), mock.patch.object(
            codex_client.subprocess, "run", side_effect=fake_run
        ):
            with codex_client.CodexSession(model="gpt-6-luna", reasoning_effort="high", timeout=30.0) as sess:
                r1 = sess.ask("Step 1")
                r2 = sess.ask("Step 2")

        self.assertEqual(r1, '{"orders": []}')
        self.assertEqual(r2, '{"orders": [{"type": "hold"}]}')
        self.assertEqual(calls[0][1:5], ["exec", "--skip-git-repo-check", "--sandbox", "read-only"])
        self.assertIn("--json", calls[0])
        self.assertIn("--output-last-message", calls[0])
        self.assertIn("gpt-6-luna", calls[0])
        self.assertEqual(calls[1][1:3], ["exec", "resume"])
        self.assertIn("tid-123", calls[1])

    def test_cli_features_parses_feature_list(self) -> None:
        out = (
            "apps                stable             true\n"
            "apply_patch_freeform  removed          false\n"
            "code_mode           under development  false\n"
        )
        real = REAL_CLI_FEATURES.__wrapped__  # bypass the lru_cache
        with mock.patch.object(codex_client, "_read_cli_output", return_value=out) as probe:
            self.assertEqual(real("C:/fake/codex.exe"), frozenset({"apps", "code_mode"}))
        probe.assert_called_once_with(["C:/fake/codex.exe", "features", "list"])
        with mock.patch.object(codex_client, "_read_cli_output", return_value=None):
            self.assertEqual(real("C:/fake/codex.exe"), frozenset())

    def test_cli_probe_ignores_mocked_popen_and_missing_executables(self) -> None:
        with mock.patch.object(codex_client.subprocess, "Popen", side_effect=AssertionError("mocked Popen used")):
            self.assertIsNone(codex_client._read_cli_output(["C:/definitely/missing/codex.exe", "features", "list"]))
            self.assertIsNone(agy_client._read_cli_output(["C:/definitely/missing/agy.exe", "--help"]))

    def test_lean_catalog_drops_only_tool_fields(self) -> None:
        raw = json.dumps({"models": [{
            "slug": "gpt-6-luna", "tool_mode": "code_mode_only", "multi_agent_version": "v2",
            "apply_patch_tool_type": "freeform", "experimental_supported_tools": ["clock"],
            "supported_reasoning_levels": [{"effort": "low"}], "context_window": 272000,
        }]})
        model = json.loads(codex_client.lean_catalog_text(raw))["models"][0]
        for key in ("tool_mode", "multi_agent_version", "apply_patch_tool_type"):
            self.assertNotIn(key, model)
        self.assertEqual(model["experimental_supported_tools"], [])
        self.assertEqual(model["supported_reasoning_levels"], [{"effort": "low"}])
        self.assertEqual(model["context_window"], 272000)
        for bad in ("", "not json", json.dumps({"models": []}), json.dumps({"models": [{"id": "x"}]}), json.dumps([1])):
            self.assertIsNone(codex_client.lean_catalog_text(bad))

    def test_catalog_overrides_writes_file_or_skips_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ov = codex_client.catalog_overrides("C:/fake/codex.exe", td)
            path = Path(td) / codex_client.CATALOG_FILE_NAME
            self.assertEqual(ov, [f"model_catalog_json={json.dumps(str(path))}"])
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), json.loads(FAKE_LEAN_CATALOG))
            with mock.patch.object(codex_client, "lean_model_catalog", return_value=None):
                self.assertEqual(codex_client.catalog_overrides("C:/fake/codex.exe", Path(td) / "other"), [])

    def test_isolation_overrides_only_use_listed_features_and_real_mcp_servers(self) -> None:
        ov = codex_client.isolation_overrides("C:/fake/codex.exe", features=frozenset({"plugins", "nope"}), mcp_servers=("node_repl",))
        self.assertIn('web_search="disabled"', ov)
        self.assertIn("notify=[]", ov)
        self.assertIn("include_environment_context=false", ov)
        self.assertIn("features.plugins=false", ov)
        self.assertNotIn("features.shell_tool=false", ov)  # not listed by this CLI
        self.assertFalse(any("nope" in item for item in ov))
        self.assertIn("mcp_servers.node_repl.enabled=false", ov)

    def test_user_mcp_servers_reads_codex_home_config(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            Path(td, "config.toml").write_text(
                'model = "x"\n[mcp_servers.node_repl]\ncommand = "a"\n'
                '[mcp_servers.off_one]\ncommand = "b"\nenabled = false\n',
                encoding="utf-8",
            )
            with mock.patch.dict(codex_client.os.environ, {"CODEX_HOME": td}):
                self.assertEqual(REAL_USER_MCP_SERVERS(), ("node_repl",))
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(codex_client.os.environ, {"CODEX_HOME": td}):
            self.assertEqual(REAL_USER_MCP_SERVERS(), ())

    def test_send_message_runs_in_empty_temp_dir_with_game_instructions(self) -> None:
        seen: dict[str, object] = {}

        def fake_run(cmd, **kwargs):
            seen["cmd"] = cmd
            seen["cwd"] = kwargs.get("cwd")
            seen["listing"] = sorted(Path(kwargs["cwd"]).iterdir())
            idx = cmd.index("--output-last-message")
            Path(cmd[idx + 1]).write_text("OK", encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with mock.patch.object(codex_client, "find_codex", return_value="C:/fake/codex.exe"), mock.patch.object(
            codex_client.subprocess, "run", side_effect=fake_run
        ):
            self.assertEqual(codex_client.send_message("Ping", model="gpt-6-luna"), "OK")
        cmd = seen["cmd"]
        self.assertEqual([p.name for p in seen["listing"]], [codex_client.CATALOG_FILE_NAME])
        catalog_arg = next(a for a in cmd if a.startswith("model_catalog_json="))
        self.assertIn(Path(seen["cwd"]).name, catalog_arg)
        self.assertFalse(Path(seen["cwd"]).exists())
        self.assertNotEqual(Path(seen["cwd"]).resolve(), REPO_ROOT.resolve())
        self.assertIn(f"instructions={json.dumps(codex_client.GAME_INSTRUCTIONS)}", cmd)
        self.assertIn("features.plugins=false", cmd)
        self.assertIn("mcp_servers.node_repl.enabled=false", cmd)
        self.assertEqual(cmd[cmd.index("--sandbox") + 1], "read-only")

    def test_codex_session_exec_keeps_one_temp_cwd_and_removes_it(self) -> None:
        cwds: list[str] = []
        cmds: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            cmds.append(cmd)
            cwds.append(kwargs.get("cwd"))
            idx = cmd.index("--output-last-message")
            Path(cmd[idx + 1]).write_text("R", encoding="utf-8")
            out = json.dumps({"type": "thread.started", "thread_id": "tid-9"}) + "\n" if len(cmds) == 1 else ""
            return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

        with mock.patch.object(codex_client, "find_codex", return_value="C:/fake/codex.exe"), mock.patch.object(
            codex_client.subprocess, "run", side_effect=fake_run
        ):
            sess = codex_client.CodexSession(model="gpt-6-luna", timeout=30.0)
            sess.ask("Step 1")
            sess.ask("Step 2")
            self.assertTrue(Path(cwds[0]).is_dir())
            sess.close()
        self.assertEqual(cwds[0], cwds[1])
        self.assertFalse(Path(cwds[0]).exists())
        self.assertNotIn("--sandbox", cmds[1])  # `exec resume` does not accept it
        self.assertIn("notify=[]", cmds[1])
        self.assertTrue(any(x.startswith("model_catalog_json=") for x in cmds[1]))  # resume keeps the lean catalog


class TestAgyAgent(unittest.TestCase):
    def setUp(self) -> None:
        _patch_cli_probes(self)

    def test_find_agy_uses_path_first(self) -> None:
        with mock.patch.object(agy_client.shutil, "which", return_value="C:/bin/agy.exe"):
            self.assertEqual(agy_client.find_agy(), "C:/bin/agy.exe")

    def test_find_agy_discovers_gemini_bin_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            exe = home / ".gemini" / "bin" / "agy.exe"
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"MZ")
            with mock.patch.object(agy_client.shutil, "which", return_value=None), mock.patch.object(
                agy_client.Path, "home", return_value=home
            ):
                self.assertEqual(agy_client.find_agy(), str(exe))

    def test_find_agy_fails_when_missing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(agy_client.shutil, "which", return_value=None), mock.patch.object(
                agy_client.Path, "home", return_value=Path(td)
            ), mock.patch.dict(agy_client.os.environ, {"LOCALAPPDATA": td}):
                with self.assertRaises(FileNotFoundError):
                    agy_client.find_agy()

    def test_dry_run_maps_model_and_thinking(self) -> None:
        with mock.patch.object(agy_client, "find_agy", return_value="C:/fake/agy.exe"), mock.patch.object(
            agy_client.subprocess, "run"
        ) as run_mock:
            out = agy_client.send_message(
                "Ping",
                model="gemini-3.8-flash-low",
                thinking="low",
                timeout=45,
                dry_run=True,
            )
        run_mock.assert_not_called()
        args = out["arguments"]
        self.assertIn("--model", args)
        self.assertIn("gemini-3.8-flash-low", args)
        self.assertIn("--effort", args)
        self.assertIn("low", args)
        self.assertIn("45s", args)
        self.assertIn("--disable-slash-commands", args)
        self.assertIn("--sandbox", args)

    def test_game_agent_and_json_schema_flags_are_opt_in_and_need_help_listing(self) -> None:
        full_help = AGY_HELP + "  --agent  Agent for the current CLI session\n  --json-schema  Optional JSON schema\n"
        plain = agy_client.build_command("agy", help_text=full_help)
        self.assertNotIn("--agent", plain)
        self.assertNotIn("--json-schema", plain)
        both = agy_client.build_command("agy", help_text=full_help, game_agent=True, json_schema=True)
        self.assertEqual(both[both.index("--agent") + 1], agy_client.GAME_AGENT_NAME)
        self.assertEqual(json.loads(both[both.index("--json-schema") + 1]), {"type": "object"})
        old = agy_client.build_command("agy", help_text=AGY_HELP, game_agent=True, json_schema=True)
        self.assertNotIn("--agent", old)
        self.assertNotIn("--json-schema", old)

    def test_config_switch_defaults(self) -> None:
        from ai_agent.faction_ai import config

        self.assertTrue(config.AGY_GAME_AGENT)  # on by default since 30 Nov 2026
        self.assertFalse(config.AGY_JSON_SCHEMA)
        self.assertTrue(agy_client.config_flag("AGY_GAME_AGENT"))
        self.assertFalse(agy_client.config_flag("AGY_JSON_SCHEMA"))
        self.assertFalse(agy_client.config_flag("NO_SUCH_SWITCH"))

    def test_send_message_with_game_agent_off_writes_no_agent_file(self) -> None:
        from ai_agent.faction_ai import config

        full_help = AGY_HELP + "  --agent  Agent for the current CLI session\n"
        seen: dict[str, object] = {}

        def fake_run(cmd, **kwargs):
            seen["cmd"] = cmd
            seen["listing"] = list(Path(kwargs["cwd"]).iterdir())
            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "OK"}}), stderr="")

        with mock.patch.object(agy_client, "cli_help", return_value=full_help), mock.patch.object(
            agy_client, "find_agy", return_value="C:/fake/agy.exe"
        ), mock.patch.object(agy_client.subprocess, "run", side_effect=fake_run), mock.patch.object(
            config, "AGY_GAME_AGENT", False
        ):
            self.assertEqual(agy_client.send_message("Ping"), "OK")
        self.assertNotIn("--agent", seen["cmd"])
        self.assertEqual(seen["listing"], [])

    def test_send_message_with_game_agent_writes_agent_file_and_records_usage(self) -> None:
        from ai_agent.faction_ai import config

        full_help = AGY_HELP + "  --agent  Agent for the current CLI session\n"
        result = {"status": "SUCCESS", "response": "OK\n", "usage": {
            "input_tokens": 3326, "output_tokens": 4, "thinking_tokens": 0, "cache_read_tokens": 0, "total_tokens": 3330}}
        seen: dict[str, object] = {}

        def fake_run(cmd, **kwargs):
            agent_file = Path(kwargs["cwd"]) / ".agents" / "agents" / "tw_game.md"
            seen["cmd"] = cmd
            seen["agent_text"] = agent_file.read_text(encoding="utf-8") if agent_file.is_file() else None
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"event": "result", "result": result}), stderr="")

        with mock.patch.object(agy_client, "cli_help", return_value=full_help), mock.patch.object(
            agy_client, "find_agy", return_value="C:/fake/agy.exe"
        ), mock.patch.object(agy_client.subprocess, "run", side_effect=fake_run), mock.patch.object(
            config, "AGY_GAME_AGENT", True
        ):
            self.assertEqual(agy_client.send_message("Reply with only OK"), "OK")
        self.assertIn("--agent", seen["cmd"])
        text = seen["agent_text"]
        self.assertTrue(text.startswith("---\nname: tw_game\n"))
        self.assertIn("tools: []", text)
        self.assertIn(agy_client.GAME_SYSTEM_PROMPT, text)
        self.assertEqual(agy_client.last_usage["input_tokens"], 3326)
        self.assertEqual(agy_client.last_usage["cache_read_tokens"], 0)

    def test_structured_output_is_preferred_only_when_non_empty(self) -> None:
        base = {"status": "SUCCESS", "response": "```json\n{\"orders\": []}\n```"}
        self.assertEqual(
            json.loads(agy_client._extract_result_text({**base, "structured_output": {"orders": [], "note": "hold"}})),
            {"orders": [], "note": "hold"},
        )
        self.assertEqual(agy_client._extract_result_text({**base, "structured_output": {}}), base["response"])
        self.assertEqual(agy_client._extract_result_text(base), base["response"])

    def test_result_usage_parsing(self) -> None:
        self.assertEqual(
            agy_client.result_usage({"usage": {"input_tokens": 7232, "cache_read_tokens": 8581, "output_tokens": 4,
                                               "thinking_tokens": 0, "total_tokens": 7236, "other": "x"}}),
            {"input_tokens": 7232, "cache_read_tokens": 8581, "thinking_tokens": 0, "output_tokens": 4, "total_tokens": 7236},
        )
        self.assertIsNone(agy_client.result_usage({"status": "SUCCESS"}))
        self.assertIsNone(agy_client.result_usage({"usage": "n/a"}))

    def test_agy_session_and_turn_session_expose_last_usage(self) -> None:
        from ai_agent.faction_ai import planner

        out: "queue.Queue[str]" = __import__("queue").Queue()

        class Stdin:
            closed = False

            def write(self, data: str) -> int:
                out.put(json.dumps({"event": "result", "result": {
                    "status": "SUCCESS", "response": "{\"orders\": []}", "usage": {"input_tokens": 50, "output_tokens": 3}}}) + "\n")
                return len(data)

            def flush(self) -> None:
                pass

            def close(self) -> None:
                self.closed = True
                out.put("")

        class Popen:
            def __init__(self, *args, **kwargs) -> None:
                self.stdin, self.stdout, self.stderr = Stdin(), iter(lambda: out.get(), ""), iter(())
                self.returncode = None

            def poll(self):
                return self.returncode

            def wait(self, timeout=None):
                self.returncode = 0
                return 0

            def kill(self) -> None:
                self.returncode = -9

        with mock.patch.object(agy_client, "find_agy", return_value="C:/fake/agy.exe"), mock.patch.object(
            agy_client.subprocess, "Popen", side_effect=Popen
        ):
            ts = planner.TurnSession(agent="agy", model="m", timeout=5.0)
            self.assertIsNone(ts.last_usage)
            ts.plan_prompt("step 1")
            self.assertEqual(ts.last_usage, {"input_tokens": 50, "output_tokens": 3})
            self.assertEqual(len(ts._native.usage_log), 1)
            ts.close()

    def test_build_command_adds_optional_flags_only_when_listed(self) -> None:
        old = agy_client.build_command("agy", model="m", help_text="Usage of agy.exe:\n  --model  Model\n")
        self.assertNotIn("--disable-slash-commands", old)
        self.assertNotIn("--sandbox", old)
        self.assertNotIn("--no-server", old)
        new = agy_client.build_command("agy", model="m", help_text=AGY_HELP + "  --no-server  Embedded server\n")
        self.assertIn("--disable-slash-commands", new)
        self.assertIn("--sandbox", new)
        self.assertIn("--no-server", new)

    def test_agy_cleans_up_temp_conversations_on_success_timeout_and_session_close(self) -> None:
        cid1 = "11111111-2222-3333-4444-555555555555"
        cid2 = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        cid3 = "99999999-8888-7777-6666-555555555555"
        help_with_conv = AGY_HELP + "  --no-server  Embedded server\n  conversations  Manage saved conversations\n"

        # 1) extract_conversation_ids extracts unique valid UUIDs from init/step_update/result
        raw_ndjson = "\n".join([
            json.dumps({"event": "init", "conversation_id": cid1, "init": {"model": "m"}}),
            json.dumps({"event": "step_update", "step_update": {"conversation_id": cid1, "state": "DONE"}}),
            json.dumps({"event": "result", "result": {"conversation_id": "", "status": "ERROR"}}),
            json.dumps({"event": "result", "result": {"conversation_id": "not-a-uuid", "status": "SUCCESS"}}),
        ])
        self.assertEqual(agy_client.extract_conversation_ids(raw_ndjson), [cid1])

        cleaned: list[tuple[str, list[str]]] = []

        def fake_cleanup_now(exe: str, ids: list[str], **_kw) -> None:
            cleaned.append((exe, list(ids)))

        # 2) send_message cleans conversation on normal completion AND on TimeoutExpired
        ok_out = "\n".join([
            json.dumps({"event": "init", "conversation_id": cid1}),
            json.dumps({"event": "result", "result": {"conversation_id": cid1, "status": "SUCCESS", "response": "OK"}}),
        ])
        with mock.patch.object(agy_client, "cli_help", return_value=help_with_conv), \
             mock.patch.object(agy_client, "find_agy", return_value="C:/fake/agy.exe"), \
             mock.patch.object(agy_client, "_cleanup_conversations_now", side_effect=fake_cleanup_now):
            with mock.patch.object(
                agy_client.subprocess,
                "run",
                return_value=subprocess.CompletedProcess([], 0, stdout=ok_out, stderr=""),
            ):
                self.assertEqual(agy_client.send_message("Ping"), "OK")
            agy_client._flush_cleanup_queue(timeout=2.0)
            self.assertIn(("C:/fake/agy.exe", [cid1]), cleaned)

            cleaned.clear()
            init_only = json.dumps({"event": "init", "conversation_id": cid2}) + "\n"
            timeout_exc = subprocess.TimeoutExpired(cmd=["C:/fake/agy.exe"], timeout=10.0, output=init_only)
            with mock.patch.object(agy_client.subprocess, "run", side_effect=timeout_exc):
                with self.assertRaises(subprocess.TimeoutExpired):
                    agy_client.send_message("Strategist high thinking", timeout=5.0)
            agy_client._flush_cleanup_queue(timeout=2.0)
            self.assertIn(("C:/fake/agy.exe", [cid2]), cleaned)

            # 3) AgySession keeps conversation across intra-turn steps and cleans up ONLY on close()
            cleaned.clear()
            import queue as py_queue
            q_out: py_queue.Queue[str] = py_queue.Queue()
            step_n = {"n": 0}

            class SessStdin:
                closed = False

                def write(self, data: str) -> int:
                    step_n["n"] += 1
                    if step_n["n"] == 1:
                        q_out.put(json.dumps({"event": "init", "conversation_id": cid3}) + "\n")
                    q_out.put(json.dumps({
                        "event": "result",
                        "result": {"conversation_id": cid3, "status": "SUCCESS", "response": f"step-{step_n['n']}"},
                    }) + "\n")
                    return len(data)

                def flush(self) -> None:
                    pass

                def close(self) -> None:
                    self.closed = True
                    q_out.put("")

            class SessPopen:
                def __init__(self, *_a, **_kw) -> None:
                    self.stdin = SessStdin()
                    self.stdout = iter(lambda: q_out.get(), "")
                    self.stderr = iter(())
                    self.returncode = None

                def poll(self):
                    return self.returncode

                def wait(self, timeout=None):
                    self.returncode = 0
                    return 0

                def kill(self) -> None:
                    self.returncode = -9

            with mock.patch.object(agy_client.subprocess, "Popen", side_effect=SessPopen):
                sess = agy_client.AgySession(model="m", timeout=5.0)
                self.assertEqual(sess.ask("Part 1"), "step-1")
                self.assertEqual(cleaned, [])  # MUST NOT delete mid-turn while session is open!
                self.assertEqual(sess.ask("Part 2"), "step-2")
                self.assertEqual(cleaned, [])
                sess.close()
            agy_client._flush_cleanup_queue(timeout=2.0)
            self.assertEqual(cleaned, [("C:/fake/agy.exe", [cid3])])

    def test_send_message_and_session_run_in_empty_temp_dir(self) -> None:
        ndjson = json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "OK"}})
        seen: dict[str, object] = {}

        def fake_run(cmd, **kwargs):
            seen["cwd"] = kwargs.get("cwd")
            seen["listing"] = list(Path(kwargs["cwd"]).iterdir())
            return subprocess.CompletedProcess(cmd, 0, stdout=ndjson, stderr="")

        with mock.patch.object(agy_client, "find_agy", return_value="C:/fake/agy.exe"), mock.patch.object(
            agy_client.subprocess, "run", side_effect=fake_run
        ):
            self.assertEqual(agy_client.send_message("Ping"), "OK")
        self.assertEqual(seen["listing"], [])
        self.assertFalse(Path(seen["cwd"]).exists())

        popen_kwargs: dict[str, object] = {}

        class IdlePopen:
            def __init__(self, cmd, **kwargs) -> None:
                popen_kwargs.update(kwargs)
                popen_kwargs["cmd"] = cmd
                self.stdin = io.StringIO()
                self.stdout = iter(())
                self.stderr = iter(())
                self.returncode = None

            def poll(self):
                return self.returncode

            def wait(self, timeout=None):
                self.returncode = 0
                return 0

            def kill(self) -> None:
                self.returncode = -9

        with mock.patch.object(agy_client, "find_agy", return_value="C:/fake/agy.exe"), mock.patch.object(
            agy_client.subprocess, "Popen", side_effect=IdlePopen
        ):
            sess = agy_client.AgySession(timeout=5.0)
            sess.prestart()
            cwd = popen_kwargs["cwd"]
            self.assertTrue(Path(cwd).is_dir())
            self.assertEqual(list(Path(cwd).iterdir()), [])
            sess.close()
        self.assertFalse(Path(cwd).exists())
        self.assertIn("--sandbox", popen_kwargs["cmd"])

    def test_parse_response_and_send_message(self) -> None:
        ndjson = "\n".join(
            [
                json.dumps({"event": "init", "init": {"model": "gemini-3.8-flash-low"}}),
                json.dumps({"event": "step_update", "step_update": {"status": "RUNNING"}}),
                json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "OK"}}),
            ]
        )
        with mock.patch.object(agy_client, "find_agy", return_value="C:/fake/agy.exe"), mock.patch.object(
            agy_client.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout=ndjson, stderr="")
        ):
            self.assertEqual(agy_client.send_message("Ping"), "OK")

        err_ndjson = json.dumps({"event": "result", "result": {"status": "ERROR", "is_error": True}})
        with self.assertRaises(RuntimeError):
            agy_client.parse_response(err_ndjson)

        with self.assertRaises(ValueError):
            agy_client.send_message("   ")
        with self.assertRaises(ValueError):
            agy_client.send_message("Ping", timeout=0)

        with mock.patch.object(agy_client, "find_agy", return_value="C:/fake/agy.exe"), mock.patch.object(
            agy_client.subprocess, "run", return_value=subprocess.CompletedProcess([], 2, stdout="", stderr="auth error")
        ):
            with self.assertRaises(RuntimeError):
                agy_client.send_message("Ping")

    def test_cli_dry_run(self) -> None:
        buf = io.StringIO()
        with mock.patch.object(agy_client, "find_agy", return_value="C:/fake/agy.exe"), contextlib.redirect_stdout(buf):
            rc = agy_client.main(["--dry-run", "--prompt", "Hi", "--model", "gemini-3.8-flash-low", "--thinking", "medium"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue())["thinking"], "medium")

    def test_agy_session_multi_turn_stream_json(self) -> None:
        import queue as py_queue

        written: list[dict[str, object]] = []
        resp_queue: py_queue.Queue[str] = py_queue.Queue()

        class FakeStdin:
            def __init__(self) -> None:
                self.closed = False

            def write(self, data: str) -> int:
                msg = json.loads(data.strip())
                written.append(msg)
                step_num = len(written)
                resp_queue.put(
                    json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": f"reply-{step_num}"}}) + "\n"
                )
                return len(data)

            def flush(self) -> None:
                pass

            def close(self) -> None:
                self.closed = True
                resp_queue.put("")

        class FakeStdout:
            def __iter__(self):
                while True:
                    line = resp_queue.get()
                    if line == "":
                        break
                    yield line

        class FakePopen:
            def __init__(self, *args, **kwargs) -> None:
                self.stdin = FakeStdin()
                self.stdout = FakeStdout()
                self.stderr = iter(())
                self.returncode = None

            def poll(self):
                return self.returncode

            def wait(self, timeout=None):
                self.returncode = 0
                return 0

            def kill(self) -> None:
                self.returncode = -9

        with mock.patch.object(agy_client, "find_agy", return_value="C:/fake/agy.exe"), mock.patch.object(
            agy_client.subprocess, "Popen", side_effect=FakePopen
        ) as popen_mock:
            with agy_client.AgySession(model="gemini-3.8-flash-low", thinking="low", timeout=5.0) as sess:
                self.assertEqual(sess.ask("Turn 1 prompt"), "reply-1")
                self.assertEqual(sess.ask("Turn 2 delta"), "reply-2")

        popen_mock.assert_called_once()
        self.assertEqual(len(written), 2)
        self.assertEqual(written[0]["message"]["content"], "Turn 1 prompt")
        self.assertEqual(written[1]["message"]["content"], "Turn 2 delta")

    def test_agy_session_retries_once_on_initial_broken_pipe(self) -> None:
        calls = {"n": 0}

        class BrokenStdin:
            closed = False

            def write(self, data: str) -> int:
                raise BrokenPipeError(32, "Broken pipe")

            def flush(self) -> None:
                pass

            def close(self) -> None:
                self.closed = True

        class DeadPopen:
            def __init__(self) -> None:
                self.stdin = BrokenStdin()
                self.stdout = iter(())
                self.stderr = iter(["error: failed to start conversation: backend returned an empty conversation id\n"])
                self.returncode = 1

            def poll(self):
                return None if calls["n"] == 1 else 1

            def wait(self, timeout=None):
                return 1

            def kill(self) -> None:
                pass

        class GoodStdin:
            closed = False

            def __init__(self, out_q) -> None:
                self._q = out_q

            def write(self, data: str) -> int:
                self._q.put(json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "recovered"}}) + "\n")
                return len(data)

            def flush(self) -> None:
                pass

            def close(self) -> None:
                self.closed = True
                self._q.put("")

        class GoodPopen:
            def __init__(self) -> None:
                import queue as py_queue

                q: py_queue.Queue[str] = py_queue.Queue()
                self.stdin = GoodStdin(q)
                self.stdout = iter(lambda: q.get(), "")
                self.stderr = iter(())
                self.returncode = None

            def poll(self):
                return self.returncode

            def wait(self, timeout=None):
                self.returncode = 0
                return 0

            def kill(self) -> None:
                self.returncode = -9

        def fake_popen(*args, **kwargs):
            calls["n"] += 1
            return DeadPopen() if calls["n"] == 1 else GoodPopen()

        with mock.patch.object(agy_client, "find_agy", return_value="C:/fake/agy.exe"), mock.patch.object(
            agy_client.subprocess, "Popen", side_effect=fake_popen
        ):
            with agy_client.AgySession(model="gemini-3.8-flash-low", thinking="low", timeout=5.0) as sess:
                self.assertEqual(sess.ask("First prompt"), "recovered")
        self.assertEqual(calls["n"], 2)

    def test_codex_app_server_session_prestart_and_multi_turn(self) -> None:
        import queue as py_queue

        sent_rpcs: list[dict[str, object]] = []
        resp_queue: py_queue.Queue[str] = py_queue.Queue()

        class FakeStdin:
            def __init__(self) -> None:
                self.closed = False

            def write(self, data: str) -> int:
                msg = json.loads(data.strip())
                sent_rpcs.append(msg)
                method = msg.get("method")
                rid = msg.get("id")
                if method == "initialize":
                    resp_queue.put(json.dumps({"id": rid, "result": {"serverInfo": {"name": "codex"}}}) + "\n")
                elif method == "thread/start":
                    resp_queue.put(json.dumps({"id": rid, "result": {"thread": {"id": "thr-app-1"}}}) + "\n")
                elif method == "turn/start":
                    turn_n = sum(1 for r in sent_rpcs if r.get("method") == "turn/start")
                    tid = f"turn-{turn_n}"
                    resp_queue.put(json.dumps({"id": rid, "result": {"turn": {"id": tid, "status": "inProgress"}}}) + "\n")
                    resp_queue.put(
                        json.dumps({
                            "method": "item/completed",
                            "params": {"item": {"type": "agentMessage", "text": f"app-reply-{turn_n}"}},
                        }) + "\n"
                    )
                    resp_queue.put(
                        json.dumps({
                            "method": "turn/completed",
                            "params": {"turn": {"id": tid, "status": "completed"}},
                        }) + "\n"
                    )
                return len(data)

            def flush(self) -> None:
                pass

            def close(self) -> None:
                self.closed = True
                resp_queue.put("")

        class FakeStdout:
            def __iter__(self):
                while True:
                    line = resp_queue.get()
                    if line == "":
                        break
                    yield line

        class FakePopen:
            def __init__(self, *args, **kwargs) -> None:
                self.stdin = FakeStdin()
                self.stdout = FakeStdout()
                self.stderr = iter(())
                self.returncode = None

            def poll(self):
                return self.returncode

            def wait(self, timeout=None):
                self.returncode = 0
                return 0

            def kill(self) -> None:
                self.returncode = -9

        with mock.patch.object(codex_client, "find_codex", return_value="C:/fake/codex.exe"), mock.patch.object(
            codex_client.subprocess, "Popen", side_effect=FakePopen
        ) as popen_mock:
            with codex_client.CodexAppServerSession(model="gpt-6-luna", reasoning_effort="low", timeout=5.0) as sess:
                sess.prestart()
                self.assertEqual(sess.thread_id, "thr-app-1")
                self.assertEqual([r.get("method") for r in sent_rpcs], ["initialize", "initialized", "thread/start"])
                self.assertEqual(sess.ask("Step 1"), "app-reply-1")
                self.assertEqual(sess.ask("Step 2"), "app-reply-2")

        popen_mock.assert_called_once()
        self.assertEqual(
            [r.get("method") for r in sent_rpcs],
            ["initialize", "initialized", "thread/start", "turn/start", "turn/start"],
        )
        cmd = popen_mock.call_args.args[0]
        self.assertEqual(cmd[:4], ["C:/fake/codex.exe", "app-server", "--listen", "stdio://"])
        self.assertIn("features.shell_tool=false", cmd)
        self.assertTrue(any(a.startswith("model_catalog_json=") for a in cmd))
        self.assertIn("mcp_servers.node_repl.enabled=false", cmd)
        cwd = popen_mock.call_args.kwargs["cwd"]
        start = next(r for r in sent_rpcs if r.get("method") == "thread/start")["params"]
        self.assertEqual(start["cwd"], cwd)
        self.assertEqual(start["baseInstructions"], codex_client.GAME_INSTRUCTIONS)
        self.assertEqual(start["sandbox"], "read-only")
        self.assertFalse(Path(cwd).exists())  # removed on close

    def test_windows_no_window_kwargs_passed_to_cli_subprocesses(self) -> None:
        if agy_client.os.name != "nt":
            self.skipTest("Windows-only console suppression check")
        kw_agy = agy_client._no_window_kwargs()
        kw_codex = codex_client._no_window_kwargs()
        for kw in (kw_agy, kw_codex):
            self.assertEqual(kw.get("creationflags"), subprocess.CREATE_NO_WINDOW)
            si = kw.get("startupinfo")
            self.assertIsNotNone(si)
            self.assertTrue(bool(si.dwFlags & subprocess.STARTF_USESHOWWINDOW))
            self.assertEqual(si.wShowWindow, subprocess.SW_HIDE)


if __name__ == "__main__":
    unittest.main()
