"""Unit and edge-case tests for #2 (early background prewarm pool) and #3 (system-prompt & stable-workdir caching)."""

from __future__ import annotations

import json
import os
import queue as py_queue
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ai_agent.agy_agent import client as agy_client  # noqa: E402
from ai_agent.claude_agent import client as claude_client  # noqa: E402
from ai_agent.codex_agent import client as codex_client  # noqa: E402
from ai_agent.ollama_agent import client as ollama_client  # noqa: E402
from ai_agent.faction_ai import config as cfg  # noqa: E402
from ai_agent.faction_ai import executor as ex  # noqa: E402
from ai_agent.faction_ai import memory as mem  # noqa: E402
from ai_agent.faction_ai import planner as pl  # noqa: E402
from ai_agent.faction_ai import run_turn as rt  # noqa: E402
from ai_agent.faction_ai import watch_turns as wt  # noqa: E402


def _sample_state(turn: int = 4, *, at_war: bool = True) -> dict:
    return {
        "turn": turn,
        "season": 2,
        "campaign_name": "main_attila",
        "player_faction": "mk_fact_england",
        "factions": [
            {
                "key": "mk_fact_scotland",
                "name": "Kingdom of Scotland",
                "treasury": 3500,
                "at_war_with": ["mk_fact_england"] if at_war else [],
                "allied_with": [],
                "trading_with": [],
                "regions": ["att_reg_eildon"],
            },
            {
                "key": "mk_fact_england",
                "name": "Kingdom of England",
                "treasury": 5000,
                "at_war_with": ["mk_fact_scotland"] if at_war else [],
                "allied_with": [],
                "trading_with": [],
                "regions": ["att_reg_eboracum"],
            },
        ],
        "regions": [
            {
                "key": "att_reg_eildon",
                "name": "Edinburgh",
                "owner": "mk_fact_scotland",
                "x": 118,
                "y": 632,
                "public_order": 12,
                "garrison_unit_count": 6,
                "slots": [{"slot_index": 0, "type": "primary", "building_key": "mk_bld_castle_1", "health_pct": 100}],
            },
            {
                "key": "att_reg_eboracum",
                "name": "York",
                "owner": "mk_fact_england",
                "x": 140,
                "y": 607,
                "public_order": 5,
                "garrison_unit_count": 8,
                "slots": [],
            },
        ],
        "characters": [
            {
                "cqi": 38,
                "faction": "mk_fact_scotland",
                "name": "William",
                "x": 120,
                "y": 630,
                "region_key": "att_reg_eildon",
                "stance": "DEFAULT",
                "movement_percent": 0,
                "unit_count": 8,
                "men": 900,
                "is_faction_leader": True,
                "units": [{"key": "mk_sco_t1_pikemen", "pct": 100.0}],
            },
        ],
    }


class TestPromptSplitAndStableWorkdir(unittest.TestCase):
    def test_system_prompt_is_byte_identical_across_changing_turns(self) -> None:
        pers = "Rule Scotland boldly and decisively."
        b1 = {
            "turn": 1,
            "directed_movement": True,
            "our_faction": {
                "key": "mk_fact_scotland",
                "treasury": 3000,
                "leader": {"name": "William", "age": 35, "battles_won": 0},
                "regions": [{"key": "att_reg_eildon", "name": "Edinburgh"}],
                "armies": [{"cqi": 38, "name": "William", "unit_count": 10}],
            },
            "notable_factions": [],
        }
        b2 = {
            "turn": 18,
            "directed_movement": True,
            "ascii_map": "!=attrition land\n.H.",
            "our_faction": {
                "key": "mk_fact_scotland",
                "treasury": 25000,
                "imperial_mode": "hybrid",
                "homeless_survival_crisis": False,
                "leader": {"name": "William", "age": 52, "battles_fought": 9, "battles_won": 8},
                "regions": [
                    {
                        "key": "att_reg_eildon",
                        "name": "Edinburgh",
                        "rebellion_risk": True,
                        "exposure_1t": {"enemy_units": 12},
                        "repair_options": [{"slot_index": 1, "building_key": "b1", "cost": 500}],
                    }
                ],
                "armies": [
                    {"cqi": 38, "name": "William", "unit_count": 10, "winter_attrition_risk": True},
                    {"cqi": 99, "name": "Shell", "unit_count": 1},
                ],
            },
            "notable_factions": [],
        }

        sys1, user1 = pl.build_turn_messages(pers, mem.default_memory("mk_fact_scotland"), b1)
        sys2, user2 = pl.build_turn_messages(pers, mem.default_memory("mk_fact_scotland"), b2)

        # Static system prompt MUST be byte-for-byte identical across turns for prompt caching!
        self.assertEqual(sys1, sys2)
        self.assertIn(pers, sys1)
        self.assertIn("=== OUTPUT FORMAT & ENGINE RULES ===", sys1)
        self.assertIn("Prefer named movement goals", sys1)
        self.assertNotIn("=== CURRENT RULER PROFILE ===", sys1)
        self.assertNotIn("repair_building", sys1)
        self.assertNotIn("Large treasury warning", sys1)

        # Dynamic turn cues belong exclusively in user_prompt!
        self.assertNotIn(pers, user2)
        self.assertIn("=== CURRENT RULER PROFILE ===", user2)
        self.assertIn("ACTIVE SITUATIONAL RULES THIS TURN", user2)
        self.assertIn("repair_building", user2)
        # The shell-army disband reminder was removed (15 Dec 2026): a 1-unit army is no longer called unneeded.
        self.assertNotIn("disband_army", user2)
        self.assertIn("Large treasury warning", user2)
        self.assertIn("Attrition & replenishment", user2)
        self.assertIn("On `!` attrition tiles", user2)
        self.assertIn("City exposure", user2)
        self.assertIn("IMPERIAL HYBRID MODE", user2)

        # Calm Turn 1 has no situational rules section noise
        self.assertNotIn("ACTIVE SITUATIONAL RULES THIS TURN", user1)

    def test_stable_cli_workdir_is_deterministic_per_faction_and_prompt(self) -> None:
        w1 = pl.stable_cli_workdir("codex", faction_key="mk_fact_scotland", system_prompt="Prompt A")
        w2 = pl.stable_cli_workdir("codex", faction_key="mk_fact_scotland", system_prompt="Prompt A")
        w_other_fac = pl.stable_cli_workdir("codex", faction_key="mk_fact_england", system_prompt="Prompt A")
        w_other_prompt = pl.stable_cli_workdir("codex", faction_key="mk_fact_scotland", system_prompt="Prompt B")
        self.assertEqual(w1, w2)
        self.assertNotEqual(w1, w_other_fac)
        self.assertNotEqual(w1, w_other_prompt)


class TestClientsSystemPromptAndStableWorkdir(unittest.TestCase):
    def test_agy_custom_system_prompt_and_stable_workdir_preserved(self) -> None:
        full_help = "Usage: agy\n  --agent  Agent\n  --disable-slash-commands\n  --sandbox\n"
        with tempfile.TemporaryDirectory() as td:
            stable_wd = Path(td) / "stable_agy"
            seen: dict[str, object] = {}

            def fake_run(cmd, **kwargs):
                seen["cwd"] = kwargs["cwd"]
                agent_md = Path(kwargs["cwd"]) / ".agents" / "agents" / "tw_game.md"
                seen["md"] = agent_md.read_text(encoding="utf-8")
                return mock.Mock(
                    returncode=0,
                    stdout=json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "OK"}}),
                    stderr="",
                )

            with mock.patch.object(agy_client, "find_agy", return_value="agy.exe"), \
                 mock.patch.object(agy_client, "cli_help", return_value=full_help), \
                 mock.patch.object(agy_client.subprocess, "run", side_effect=fake_run), \
                 mock.patch.object(cfg, "AGY_GAME_AGENT", True):
                out = agy_client.send_message("Turn 4", system_prompt="Custom AGY Rules", workdir=stable_wd)
            self.assertEqual(out, "OK")
            self.assertEqual(Path(seen["cwd"]), stable_wd)
            self.assertIn("Custom AGY Rules", seen["md"])
            self.assertIn("tools: []", seen["md"])
            self.assertTrue(stable_wd.is_dir())  # stable workdir must NOT be deleted!

            # Also verify fallback detection when AGY_GAME_AGENT is False
            with mock.patch.object(cfg, "AGY_GAME_AGENT", False):
                sess = agy_client.AgySession(system_prompt="Custom AGY Rules", workdir=stable_wd)
                self.assertFalse(sess.supports_custom_system_prompt)
                sess.close()
                self.assertTrue(stable_wd.is_dir())

    def test_claude_custom_system_prompt_usage_and_windows_length_guard(self) -> None:
        help_txt = "Usage: claude\n  --system-prompt <prompt>\n  --tools <t>\n"
        cmd = claude_client.build_command("claude", help_text=help_txt, system_prompt="My Faction Rules")
        self.assertEqual(cmd[cmd.index("--system-prompt") + 1], "My Faction Rules")

        # Oversized prompt on Windows safely falls back instead of overflowing CreateProcessW
        huge = "X" * (claude_client.MAX_WIN_SYSTEM_PROMPT_CHARS + 500)
        with mock.patch.object(claude_client.os, "name", "nt"):
            cmd_huge = claude_client.build_command("claude", help_text=help_txt, system_prompt=huge)
            self.assertEqual(cmd_huge[cmd_huge.index("--system-prompt") + 1], claude_client.SYSTEM_PROMPT)
            sess_huge = claude_client.ClaudeSession(system_prompt=huge)
            self.assertFalse(sess_huge.supports_custom_system_prompt)
            sess_huge.close()

        # Usage normalization captures cache_read_tokens and thinking_tokens
        norm = claude_client.result_usage({
            "usage": {
                "input_tokens": 2,
                "cache_read_input_tokens": 5334,
                "cache_creation_input_tokens": 643,
                "output_tokens": 210,
                "output_tokens_details": {"thinking_tokens": 120},
            }
        })
        self.assertEqual(norm["cache_read_tokens"], 5334)
        self.assertEqual(norm["cache_creation_tokens"], 643)
        self.assertEqual(norm["thinking_tokens"], 120)
        self.assertEqual(norm["output_tokens"], 210)

    def test_codex_app_server_custom_base_instructions_usage_and_stable_workdir(self) -> None:
        sent_rpcs: list[dict] = []
        out_q: py_queue.Queue[str] = py_queue.Queue()

        class FakeStdin:
            closed = False

            def write(self, data: str) -> int:
                msg = json.loads(data)
                sent_rpcs.append(msg)
                m = msg.get("method")
                rid = msg.get("id")
                if m == "initialize":
                    out_q.put(json.dumps({"id": rid, "result": {}}) + "\n")
                elif m == "thread/start":
                    out_q.put(json.dumps({"id": rid, "result": {"thread": {"id": "thr-1"}}}) + "\n")
                elif m == "turn/start":
                    out_q.put(json.dumps({"id": rid, "result": {"turn": {"id": "t-1"}}}) + "\n")
                    out_q.put(json.dumps({
                        "method": "thread/tokenUsage/updated",
                        "params": {"tokenUsage": {"last": {
                            "inputTokens": 4007, "cachedInputTokens": 3840,
                            "outputTokens": 67, "reasoningOutputTokens": 12, "totalTokens": 4074,
                        }}},
                    }) + "\n")
                    out_q.put(json.dumps({
                        "method": "item/completed",
                        "params": {"item": {"type": "agentMessage", "text": '{"orders":[]}'}},
                    }) + "\n")
                    out_q.put(json.dumps({
                        "method": "turn/completed",
                        "params": {"turn": {"id": "t-1", "status": "completed"}},
                    }) + "\n")
                return len(data)

            def flush(self) -> None:
                pass

            def close(self) -> None:
                self.closed = True
                out_q.put("")

        class FakeStdout:
            def __iter__(self):
                while (line := out_q.get()) != "":
                    yield line

        class FakePopen:
            def __init__(self, *args, **kwargs):
                self.kwargs = kwargs
                self.stdin, self.stdout, self.stderr = FakeStdin(), FakeStdout(), iter(())
                self.returncode = None

            def poll(self):
                return self.returncode

            def wait(self, timeout=None):
                self.returncode = 0
                return 0

            def kill(self):
                self.returncode = -9

        with tempfile.TemporaryDirectory() as td:
            stable_wd = Path(td) / "stable_codex"
            with mock.patch.object(codex_client, "find_codex", return_value="codex.exe"), \
                 mock.patch.object(codex_client, "isolation_overrides", return_value=[]), \
                 mock.patch.object(codex_client, "catalog_overrides", return_value=[]), \
                 mock.patch.object(codex_client.subprocess, "Popen", side_effect=FakePopen):
                sess = codex_client.CodexAppServerSession(
                    model="gpt-6.1-terra",
                    reasoning_effort="low",
                    system_prompt="Custom Codex System Prompt",
                    workdir=stable_wd,
                )
                reply = sess.ask("Dynamic Turn 4 Briefing")
                self.assertEqual(reply, '{"orders":[]}')
                self.assertEqual(sess.last_usage["cache_read_tokens"], 3840)
                self.assertEqual(sess.last_usage["thinking_tokens"], 12)
                sess.close()
            self.assertTrue(stable_wd.is_dir())  # stable workdir preserved across turns!
            start_rpc = next(m for m in sent_rpcs if m.get("method") == "thread/start")
            self.assertEqual(start_rpc["params"]["baseInstructions"], "Custom Codex System Prompt")
            self.assertEqual(Path(start_rpc["params"]["cwd"]), stable_wd)

    def test_ollama_session_uses_custom_system_prompt(self) -> None:
        sess = ollama_client.OllamaSession(model="qwen3.5:9b", system_prompt="Custom Ollama Rules")
        self.assertTrue(sess.supports_custom_system_prompt)
        self.assertEqual(sess.messages[0], {"role": "system", "content": "Custom Ollama Rules"})
        sess.close()


class TestPrewarmPoolAndWatchTurnsEdgeCases(unittest.TestCase):
    def test_pool_discards_in_flight_session_on_shutdown_without_leaking(self) -> None:
        gate = threading.Event()
        started = threading.Event()
        closed_sessions: list[str] = []

        class SlowSess:
            is_alive = True

            def __init__(self, name: str) -> None:
                self.name = name

            def prestart(self) -> None:
                started.set()
                gate.wait(timeout=3.0)

            def close(self) -> None:
                closed_sessions.append(self.name)

        pool = wt._SessionPrewarmPool(max_workers=2)
        pool.schedule("mk_fact_scotland", key=("agy", "m", "low", "sys", "mk_fact_scotland"), factory=lambda: SlowSess("s1"))
        self.assertTrue(started.wait(timeout=2.0))
        # Shut down while prestart() is STILL running!
        pool.shutdown()
        gate.set()
        # Wait briefly for the worker thread to finish and auto-close the orphaned session
        deadline = time.monotonic() + 2.0
        while not closed_sessions and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(closed_sessions, ["s1"])

    def test_pool_rejects_stale_and_dead_sessions_and_respawns_on_reschedule(self) -> None:
        closed: list[int] = []
        created: list[int] = []

        class StatefulSess:
            def __init__(self, idx: int, *, alive: bool = True, stale: bool = False) -> None:
                self.idx = idx
                self.is_alive = alive
                self._stale = stale
                created.append(idx)

            def is_stale(self) -> bool:
                return self._stale

            def prestart(self) -> None:
                pass

            def close(self) -> None:
                closed.append(self.idx)

        pool = wt._SessionPrewarmPool(max_workers=1)
        try:
            # First session becomes stale before take() -> rejected & closed
            pool.schedule("f1", key=("k1",), factory=lambda: StatefulSess(1, stale=True))
            pool.wait_started("f1", timeout_s=2.0)
            self.assertIsNone(pool.take("f1", wait_s=1.0))
            self.assertEqual(closed, [1])

            # Dead session is replaced when re-scheduled with the same key
            pool.schedule("f1", key=("k1",), factory=lambda: StatefulSess(2, alive=False))
            pool.wait_started("f1", timeout_s=2.0)
            pool.schedule("f1", key=("k1",), factory=lambda: StatefulSess(3, alive=True))
            pool.wait_started("f1", timeout_s=2.0)
            got = pool.take("f1", wait_s=1.0)
            self.assertIsNotNone(got)
            self.assertEqual(got.idx, 3)
            self.assertIn(2, closed)
        finally:
            pool.shutdown()

    def test_run_turn_rejects_mismatched_prewarmed_session_on_war_model_upgrade(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            prompt_path = td_path / "p.txt"
            mem_path = td_path / "m.json"
            state_path = td_path / "s.json"
            prompt_path.write_text("Fight well.", encoding="utf-8")
            state_path.write_text(json.dumps(_sample_state(at_war=True)), encoding="utf-8")

            created: list[dict] = []
            closed_prewarm = {"closed": False}

            class MismatchedPrewarm:
                is_alive = True
                session_kind = "codex_session"
                uses_custom_system_prompt = True

                def matches_config(self, *, agent, model, thinking, system_prompt=None) -> bool:
                    return model == "peacetime-model"  # does NOT match WAR_MODEL!

                def is_stale(self) -> bool:
                    return False

                def close(self) -> None:
                    closed_prewarm["closed"] = True

            class FreshTurnSess:
                is_alive = True
                session_kind = "codex_session"
                uses_custom_system_prompt = True
                last_usage = {"input_tokens": 100, "cache_read_tokens": 80, "output_tokens": 20}

                def __init__(self, **kw) -> None:
                    created.append(kw)

                def __enter__(self):
                    return self

                def __exit__(self, *_a):
                    pass

                def plan_prompt(self, prompt: str) -> dict:
                    created[-1]["user_prompt"] = prompt
                    return {
                        "prompt": prompt,
                        "raw_reply": '{"thought_summary":"At war","orders":[]}',
                        "plan": {"thought_summary": "At war", "orders": []},
                    }

                def close(self) -> None:
                    pass

            with mock.patch.object(cfg, "WAR_MODEL", "war-upgrade-model"), \
                 mock.patch.object(cfg, "WAR_THINKING", "medium"), \
                 mock.patch.object(cfg, "STRATEGIC_PLAN_INTERVAL", 0), \
                 mock.patch.object(rt, "TurnSession", FreshTurnSess), \
                 mock.patch.object(rt, "refresh_live_state"), \
                 mock.patch.object(rt, "load_or_probe_terrain_map", return_value=None), \
                 mock.patch.object(rt, "submit_batches", return_value=[]), \
                 mock.patch.object(rt, "_probe_live_recruit_pools", return_value={}), \
                 mock.patch.object(rt, "_probe_live_sieges", return_value=({}, {})), \
                 mock.patch.object(rt, "_probe_force_management", return_value=None):
                rt.run_faction_turn(
                    agent="codex",
                    model="peacetime-model",
                    thinking="low",
                    faction_key="mk_fact_scotland",
                    player_faction_key="mk_fact_england",
                    state_file=state_path,
                    prompt_file=prompt_path,
                    memory_file=mem_path,
                    execute=True,
                    mid_turn=True,
                    strategic_review=False,
                    prewarmed_session=MismatchedPrewarm(),
                )

            self.assertTrue(closed_prewarm["closed"])
            self.assertEqual(len(created), 1)
            self.assertEqual(created[0]["model"], "war-upgrade-model")
            self.assertEqual(created[0]["thinking"], "medium")
            self.assertIn("Fight well.", created[0]["system_prompt"])
            # Personality & static schema are NOT duplicated inside the user prompt when separated!
            self.assertNotIn("Fight well.", created[0]["user_prompt"])
            self.assertNotIn("=== OUTPUT FORMAT & ENGINE RULES ===", created[0]["user_prompt"])
            self.assertIn("=== TURN 4 BRIEFING ===", created[0]["user_prompt"])

    def test_watch_turns_prewarms_before_wait_hold_and_codex_does_not_block_wait_phase(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            p_path = td_path / "p.txt"
            m_path = td_path / "m.json"
            s_path = td_path / "s.json"
            p_path.write_text("Rule well.", encoding="utf-8")
            s_path.write_text(json.dumps(_sample_state()), encoding="utf-8")

            events: list[str] = []
            codex_gate = threading.Event()
            prestart_entered = threading.Event()

            class FakeSlowCodex:
                is_alive = True
                supports_custom_system_prompt = True
                last_usage = None

                def __init__(self, **kw) -> None:
                    self.kw = kw
                    events.append("init")

                def prestart(self) -> None:
                    events.append("prestart_begin")
                    prestart_entered.set()
                    codex_gate.wait(timeout=3.0)
                    events.append("prestart_end")

                def ask(self, _prompt: str) -> str:
                    events.append("ask")
                    return '{"thought_summary":"Done","orders":[]}'

                def close(self) -> None:
                    events.append("close")

            def fake_wait_hold(*_a, **_kw):
                # Early prewarm MUST already have started while waiting for the hold!
                self.assertTrue(prestart_entered.wait(timeout=2.0))
                events.append("hold_fired")
                return {"status": "held", "hold_result": {"after": {"turn_number": 4}}}

            def fake_wait_phase(_fkey, **_kw):
                # Crucial: wait_phase MUST run while codex prestart is STILL in flight (non-blocking!).
                events.append("wait_phase")
                codex_gate.set()
                return {"status": "ready"}

            with mock.patch.object(cfg, "STRATEGIC_PLAN_INTERVAL", 0), \
                 mock.patch.object(cfg, "STRATEGIC_PLAN_ASYNC", False), \
                 mock.patch.object(pl, "send_codex_message", pl._ORIG_SEND_CODEX), \
                 mock.patch.object(pl.codex_client, "CodexSession", FakeSlowCodex), \
                 mock.patch.object(rt, "refresh_live_state"), \
                 mock.patch.object(rt, "load_or_probe_terrain_map", return_value=None), \
                 mock.patch.object(rt, "submit_batches", return_value=[]), \
                 mock.patch.object(ex.sw_write, "write_command"), \
                 mock.patch.object(ex.sw_write, "wait_for_result", return_value={"status": "executed", "actions": [{}]}), \
                 mock.patch.object(rt, "_probe_live_recruit_pools", return_value={}), \
                 mock.patch.object(rt, "_probe_live_sieges", return_value=({}, {})), \
                 mock.patch.object(rt, "_probe_force_management", return_value=None):
                res = wt.watch_turns(
                    agent="codex",
                    model="gpt-6.1-terra",
                    thinking="low",
                    faction_key="mk_fact_scotland",
                    player_faction_key="mk_fact_england",
                    prompt_file=p_path,
                    memory_file=m_path,
                    state_file=s_path,
                    max_turns=1,
                    lock_native_diplomacy=False,
                    check_running=False,
                    arm_fn=lambda *_a, **_kw: ({"command_id": "h-1"}, {}),
                    wait_hold_fn=fake_wait_hold,
                    wait_phase_fn=fake_wait_phase,
                    release_fn=lambda *_a, **_kw: {"status": "released"},
                    probe_fn=lambda *_a, **_kw: ({"turn_number": 4, "is_player_turn": False, "blocking_ui": []}, {}),
                    sleep_fn=lambda _s: None,
                )

            self.assertEqual(res["status"], "completed")
            # Prestart started BEFORE hold_fired, overlapped with wait_phase, finished before ask, and closed cleanly!
            self.assertLess(events.index("prestart_begin"), events.index("hold_fired"))
            self.assertLess(events.index("wait_phase"), events.index("prestart_end"))
            self.assertLess(events.index("prestart_end"), events.index("ask"))
            self.assertEqual(events.count("init"), 1)  # Reused the prewarmed session without respawning!
            self.assertIn("close", events)

    def test_multi_model_ollama_skips_early_prewarm_to_avoid_vram_thrashing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            p1, p2 = td_path / "p1.txt", td_path / "p2.txt"
            m1, m2 = td_path / "m1.json", td_path / "m2.json"
            s_path = td_path / "s.json"
            p1.write_text("P1", encoding="utf-8")
            p2.write_text("P2", encoding="utf-8")
            s_path.write_text(json.dumps(_sample_state()), encoding="utf-8")

            prestarted_models: list[str] = []

            class FakeOllama:
                is_alive = True
                supports_custom_system_prompt = True

                def __init__(self, *, model=None, **_kw) -> None:
                    self.model = model

                def prestart(self) -> None:
                    prestarted_models.append(str(self.model))

                def close(self) -> None:
                    pass

            def fake_wait_any(*_a, **_kw):
                time.sleep(0.05)
                # Neither model should have been prestarted early because 2 distinct Ollama models are configured!
                self.assertEqual(prestarted_models, [])
                return {"status": "game_exited", "reason": "done"}

            with mock.patch.object(pl, "send_ollama_message", pl._ORIG_SEND_OLLAMA), \
                 mock.patch.object(pl.ollama_client, "OllamaSession", FakeOllama), \
                 mock.patch.object(wt.sw_write, "write_command"), \
                 mock.patch.object(wt.sw_write, "wait_for_result", return_value={"status": "executed", "before": {}}):
                res = wt.watch_turns(
                    agent="ollama",
                    model="qwen3.5:9b",
                    faction_key="mk_fact_scotland",
                    player_faction_key="mk_fact_england",
                    prompt_file=p1,
                    memory_file=m1,
                    state_file=s_path,
                    additional_factions={"mk_fact_wales": (p2, m2)},
                    ai_settings_by_faction={
                        "mk_fact_scotland": cfg.AISettings("ollama", "qwen3.5:9b", "none"),
                        "mk_fact_wales": cfg.AISettings("ollama", "llama3:8b", None),
                    },
                    lock_native_diplomacy=False,
                    check_running=False,
                    arm_fn=lambda fk, **_kw: ({"command_id": f"h-{fk}"}, {}),
                    wait_any_hold_fn=fake_wait_any,
                    probe_fn=lambda *_a, **_kw: ({"turn_number": 4, "is_player_turn": True, "blocking_ui": []}, {}),
                    sleep_fn=lambda _s: None,
                )
            self.assertEqual(res["status"], "game_exited")
            self.assertEqual(prestarted_models, [])

    def test_watch_turns_caps_early_prewarm_at_max_factions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            s_path = td_path / "s.json"
            s_path.write_text(json.dumps(_sample_state()), encoding="utf-8")
            p0, m0 = td_path / "p0.txt", td_path / "m0.json"
            p0.write_text("P0", encoding="utf-8")
            additional = {}
            for i in range(1, 8):
                pf, mf = td_path / f"p{i}.txt", td_path / f"m{i}.json"
                pf.write_text(f"P{i}", encoding="utf-8")
                additional[f"mk_fact_extra_{i}"] = (pf, mf)

            started: list[str] = []
            closed: list[str] = []

            class FakeAgy:
                is_alive = True
                supports_custom_system_prompt = True

                def __init__(self, *, workdir=None, **_kw) -> None:
                    self.wd = str(workdir or "")

                def prestart(self) -> None:
                    started.append(self.wd)

                def close(self) -> None:
                    closed.append(self.wd)

            def fake_wait_any(*_a, **_kw):
                deadline = time.monotonic() + 2.0
                while len(started) < wt.MAX_EARLY_PREWARM_FACTIONS and time.monotonic() < deadline:
                    time.sleep(0.01)
                time.sleep(0.05)
                return {"status": "game_exited", "reason": "done"}

            with mock.patch.object(pl, "send_agy_message", pl._ORIG_SEND_AGY), \
                 mock.patch.object(pl.agy_client, "AgySession", FakeAgy), \
                 mock.patch.object(wt.sw_write, "write_command"), \
                 mock.patch.object(wt.sw_write, "wait_for_result", return_value={"status": "executed", "before": {}}):
                res = wt.watch_turns(
                    agent="agy",
                    model="gemini-4-hydrogen-low",
                    thinking="low",
                    faction_key="mk_fact_scotland",
                    player_faction_key="mk_fact_england",
                    prompt_file=p0,
                    memory_file=m0,
                    state_file=s_path,
                    additional_factions=additional,
                    parallel_fanout=False,
                    lock_native_diplomacy=False,
                    check_running=False,
                    arm_fn=lambda fk, **_kw: ({"command_id": f"h-{fk}"}, {}),
                    wait_any_hold_fn=fake_wait_any,
                    probe_fn=lambda *_a, **_kw: ({"turn_number": 4, "is_player_turn": True, "blocking_ui": []}, {}),
                    sleep_fn=lambda _s: None,
                )
            self.assertEqual(res["status"], "game_exited")
            self.assertEqual(len(started), wt.MAX_EARLY_PREWARM_FACTIONS)
            self.assertEqual(len(closed), wt.MAX_EARLY_PREWARM_FACTIONS)

    def test_agy_falls_back_to_combined_prompt_when_game_agent_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            p_path = td_path / "p.txt"
            m_path = td_path / "m.json"
            s_path = td_path / "s.json"
            p_path.write_text("Hold Edinburgh at all costs.", encoding="utf-8")
            s_path.write_text(json.dumps(_sample_state()), encoding="utf-8")

            seen_prompts: list[str] = []

            class FakeNoGameAgentAgy:
                is_alive = True
                supports_custom_system_prompt = False
                last_usage = None

                def __init__(self, **_kw) -> None:
                    pass

                def ask(self, prompt: str) -> str:
                    seen_prompts.append(prompt)
                    return '{"thought_summary":"Holding","orders":[]}'

                def close(self) -> None:
                    pass

            with mock.patch.object(cfg, "STRATEGIC_PLAN_INTERVAL", 0), \
                 mock.patch.object(pl, "send_agy_message", pl._ORIG_SEND_AGY), \
                 mock.patch.object(pl.agy_client, "AgySession", FakeNoGameAgentAgy), \
                 mock.patch.object(rt, "refresh_live_state"), \
                 mock.patch.object(rt, "load_or_probe_terrain_map", return_value=None), \
                 mock.patch.object(rt, "submit_batches", return_value=[]), \
                 mock.patch.object(rt, "_probe_live_recruit_pools", return_value={}), \
                 mock.patch.object(rt, "_probe_live_sieges", return_value=({}, {})), \
                 mock.patch.object(rt, "_probe_force_management", return_value=None):
                rt.run_faction_turn(
                    agent="agy",
                    model="gemini-4-hydrogen-low",
                    thinking="low",
                    faction_key="mk_fact_scotland",
                    player_faction_key="mk_fact_england",
                    state_file=s_path,
                    prompt_file=p_path,
                    memory_file=m_path,
                    execute=True,
                    mid_turn=True,
                    strategic_review=False,
                )
            self.assertEqual(len(seen_prompts), 1)
            # When custom system prompt is unsupported, full personality + engine rules MUST be included in user prompt!
            self.assertIn("Hold Edinburgh at all costs.", seen_prompts[0])
            self.assertIn("=== OUTPUT FORMAT & ENGINE RULES ===", seen_prompts[0])
            self.assertIn("=== TURN 4 BRIEFING ===", seen_prompts[0])

    def test_pool_take_while_prestart_in_flight_returns_live_session(self) -> None:
        """Regression for review #1: take() waiting on an in-flight _build() must NOT kill the session."""
        gate = threading.Event()
        entered = threading.Event()
        closed: list[str] = []

        class InFlightSess:
            is_alive = True

            def prestart(self) -> None:
                entered.set()
                gate.wait(timeout=3.0)

            def close(self) -> None:
                closed.append("closed")

        pool = wt._SessionPrewarmPool(max_workers=2)
        try:
            pool.schedule("f1", key=("codex", "m", "low"), factory=InFlightSess)
            self.assertTrue(entered.wait(timeout=2.0))

            # Release the gate AFTER take() has already claimed the entry and entered fut.result().
            def _release_soon() -> None:
                time.sleep(0.08)
                gate.set()

            threading.Thread(target=_release_soon, daemon=True).start()
            got = pool.take("f1", wait_s=3.0)
            self.assertIsNotNone(got)
            self.assertEqual(closed, [])
        finally:
            pool.shutdown()

    def test_windows_cmd_wrapper_and_escaped_length_guards(self) -> None:
        """Regression for review #3: .cmd wrappers and escaped list2cmdline overflow disable CLI system prompt."""
        with mock.patch.object(claude_client.os, "name", "nt"), \
             mock.patch.object(codex_client.os, "name", "nt"):
            self.assertFalse(claude_client._fits_system_prompt_arg("Short", executable=r"C:\npm\claude.cmd"))
            self.assertFalse(codex_client._fits_exec_instructions_arg("Short", executable=r"C:\npm\codex.cmd"))
            # Unicode em-dashes expand 6x under json.dumps(ensure_ascii=True)
            unicode_heavy = "—" * 5000  # len=5000, json-escaped len=30,002 > 28,000!
            self.assertFalse(codex_client._fits_exec_instructions_arg(unicode_heavy, executable=r"C:\bin\codex.exe"))

    def test_codex_app_server_fallback_to_exec_preserves_oversized_system_prompt_on_stdin(self) -> None:
        """Regression for review #2: falling back from app-server to codex exec never drops system_prompt."""
        seen_inputs: list[str] = []

        def fake_run(cmd, **kwargs):
            seen_inputs.append(kwargs["input"])
            idx = cmd.index("--output-last-message")
            Path(cmd[idx + 1]).write_text('{"orders":[]}', encoding="utf-8")
            return mock.Mock(returncode=0, stdout="", stderr="")

        huge_sys = "CUSTOM_RULE_MARKER " + ("—" * 5000)
        with mock.patch.object(codex_client.os, "name", "nt"), \
             mock.patch.object(codex_client, "find_codex", return_value=r"C:\npm\codex.cmd"), \
             mock.patch.object(codex_client, "isolation_overrides", return_value=[]), \
             mock.patch.object(codex_client, "catalog_overrides", return_value=[]), \
             mock.patch.object(codex_client.subprocess, "run", side_effect=fake_run):
            sess = codex_client.CodexSession(model="gpt-6.1-terra", system_prompt=huge_sys)
            reply = sess.ask("DYNAMIC_TURN_BRIEFING")
            sess.close()
        self.assertEqual(reply, '{"orders":[]}')
        self.assertEqual(len(seen_inputs), 1)
        self.assertIn("CUSTOM_RULE_MARKER", seen_inputs[0])
        self.assertIn("DYNAMIC_TURN_BRIEFING", seen_inputs[0])

    def test_agy_atomic_write_handles_windows_permission_error_contention(self) -> None:
        """Regression for review #4: concurrent os.replace PermissionError succeeds if target matches."""
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "tw_game.md"
            target.write_text("same-content", encoding="utf-8")
            # Even if read check raced and os.replace throws PermissionError, matching content succeeds cleanly.
            real_replace = os.replace
            calls = {"n": 0}

            def flaky_replace(src, dst):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise PermissionError("WinError 5 simulated contention")
                return real_replace(src, dst)

            target.write_text("old-content", encoding="utf-8")
            with mock.patch.object(agy_client.os, "replace", side_effect=flaky_replace):
                agy_client._atomic_write_text(target, "new-content")
            self.assertEqual(target.read_text(encoding="utf-8"), "new-content")
            self.assertEqual(calls["n"], 2)


if __name__ == "__main__":
    unittest.main()
