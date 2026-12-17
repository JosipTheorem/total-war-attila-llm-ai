"""Offline tests for the Player2 client against a fake local Player2 HTTP server (no real app or credits)."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest import mock

from ai_agent import model_catalog
from ai_agent.faction_ai import config, planner
from ai_agent.player2_agent import client as pc

GAME_KEY = "test-game-client-id"


class FakePlayer2:
    """Stand-in for the Player2 app API: /v1/health, /v1/joules, /v1/catalog/models, /v1/chat/completions."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, dict[str, str], dict[str, Any]]] = []
        self.reply = '{"orders": [], "thought_summary": "hold"}'
        self.chat_status = 200
        self.fail_times = 0  # answer chat_status this many times, then 200
        self.omit_done = False
        self.signed_in = True
        self.patron_tier = ""
        self.finish_reason = "stop"
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                pass

            def _json(self, code: int, body: Any, headers: dict[str, str] | None = None) -> None:
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            def _record(self, body: dict[str, Any]) -> None:
                fake.requests.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))

            def do_GET(self) -> None:  # noqa: N802
                self._record({})
                if self.path == "/v1/health":
                    self._json(200, {"client_version": "0.10.97"})
                elif self.path == "/v1/joules":
                    if not fake.signed_in:
                        self._json(401, {"error": "not authenticated"})
                    else:
                        self._json(200, {"joules": 180, "patron_tier": fake.patron_tier, "user_id": "u1"})
                elif self.path.startswith("/v1/catalog/models"):
                    self._json(200, {"data": [
                        {"id": "gemini_3_8_flash", "name": "Gemini 3.8 Flash", "patron_only": False,
                         "price": {"joules": 1.5, "per": "1k_tokens"}},
                        {"id": "claude-opus-5", "name": "Claude Opus 5", "patron_only": True,
                         "price": {"joules": 4.6, "per": "1k_tokens"}},
                    ]})
                else:
                    self._json(404, {"error": "not found"})

            def do_POST(self) -> None:  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                self._record(body)
                if self.path != "/v1/chat/completions":
                    self._json(404, {"error": "not found"})
                elif fake.chat_status != 200 and fake.fail_times != 0:
                    fake.fail_times -= 1
                    self._json(fake.chat_status, {"error": {"message": "nope"}}, {"Retry-After": "7"})
                elif body.get("stream"):
                    # Server-sent events like the real app: role chunk, content pieces, finish, [DONE].
                    half = len(fake.reply) // 2
                    events = [{"choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]},
                              {"choices": [{"index": 0, "delta": {"content": fake.reply[:half]}}]},
                              {"choices": [{"index": 0, "delta": {"content": fake.reply[half:]},
                                            "finish_reason": fake.finish_reason}],
                               "usage": {"prompt_tokens": 100, "completion_tokens": 12, "total_tokens": 112}}]
                    data = b"".join(b"data: " + json.dumps(e).encode() + b"\n\n" for e in events) + (b"" if fake.omit_done else b"data: [DONE]\n\n")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                else:
                    self._json(200, {"choices": [{"index": 0, "finish_reason": fake.finish_reason,
                                                  "message": {"role": "assistant", "content": fake.reply}}],
                                     "model": "gpt-oss-120b",
                                     "usage": {"prompt_tokens": 100, "completion_tokens": 12, "total_tokens": 112}})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def chats(self) -> list[tuple[dict[str, str], dict[str, Any]]]:
        return [(h, b) for p, h, b in self.requests if p == "/v1/chat/completions"]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class Player2ClientTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fake = FakePlayer2()
        self.tmp = tempfile.TemporaryDirectory()
        port_path = Path(self.tmp.name) / "api.port"
        port_path.write_text(f"{self.fake.port}\n", encoding="utf-8")
        patches = [
            mock.patch.object(pc, "port_file", return_value=port_path),
            mock.patch.object(config, "PLAYER2_GAME_CLIENT_ID", GAME_KEY),
            mock.patch.object(config, "PLAYER2_RESOURCE", "campaign-planning"),
            mock.patch.object(pc, "note_activity"),  # no background heartbeat thread in tests
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.fake.close)
        self.addCleanup(self.tmp.cleanup)

    def test_base_url_reads_port_file_and_uses_ipv4_loopback(self) -> None:
        self.assertEqual(pc.base_url(), f"http://127.0.0.1:{self.fake.port}/v1")

    def test_missing_port_file_falls_back_to_default_port(self) -> None:
        with mock.patch.object(pc, "port_file", return_value=Path(self.tmp.name) / "missing"):
            self.assertEqual(pc.base_url(), "http://127.0.0.1:4315/v1")

    def test_find_player2_reports_signed_in_status(self) -> None:
        status = pc.find_player2()
        self.assertIn("signed in", status)
        self.assertIn("180 Joules", status)

    def test_not_signed_in_is_a_clear_error(self) -> None:
        self.fake.signed_in = False
        with self.assertRaisesRegex(RuntimeError, "not signed in"):
            pc.find_player2()

    def test_chat_sends_game_key_json_mode_and_no_suggestion_by_default(self) -> None:
        text = pc.send_message("Plan.", system_prompt="Be Rome.", timeout=5)
        self.assertIn("orders", text)
        headers, body = self.fake.chats()[-1]
        self.assertEqual(headers["player2-game-key"], GAME_KEY)
        self.assertEqual(headers["player2-resource"], "campaign-planning")
        self.assertNotIn("player2-suggested-model", headers)
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertIs(body["stream"], True)  # unstreamed calls hit Player2's ~60 s gateway timeout
        self.assertNotIn("model", body)
        self.assertEqual(body["messages"][0], {"role": "system", "content": "Be Rome."})

    def test_chosen_model_is_sent_as_suggestion(self) -> None:
        pc.send_message("Plan.", model="gemini_3_8_flash", timeout=5)
        headers, _ = self.fake.chats()[-1]
        self.assertEqual(headers["player2-suggested-model"], "gemini_3_8_flash")

    def test_out_of_credits_and_rate_limit_errors(self) -> None:
        self.fake.chat_status, self.fake.fail_times = 402, -1
        with self.assertRaisesRegex(RuntimeError, "out of credits"):
            pc.send_message("Plan.", timeout=5)
        self.fake.chat_status = 429
        with self.assertRaisesRegex(RuntimeError, "Retry after 7s"):
            pc.send_message("Plan.", timeout=5)

    def test_busy_service_is_retried_within_the_deadline(self) -> None:
        self.fake.chat_status, self.fake.fail_times = 500, 1
        with mock.patch.object(config, "PLAYER2_RETRY_DELAYS_S", (10.0,)), mock.patch.object(pc.time, "sleep") as sleep:
            self.assertIn("orders", pc.send_message("Plan.", timeout=300))
        sleep.assert_called_once_with(10.0)
        self.assertEqual(len(self.fake.chats()), 2)

    def test_busy_service_is_not_retried_without_time_left(self) -> None:
        self.fake.chat_status, self.fake.fail_times = 500, -1
        with mock.patch.object(config, "PLAYER2_RETRY_DELAYS_S", (10.0,)), mock.patch.object(pc.time, "sleep"):
            with self.assertRaisesRegex(RuntimeError, "probably busy"):
                pc.send_message("Plan.", timeout=100)  # 10 s wait + 120 s minimum attempt does not fit
        self.assertEqual(len(self.fake.chats()), 1)

    def test_long_retry_after_is_not_slept_past_the_deadline(self) -> None:
        self.fake.chat_status, self.fake.fail_times = 429, 1  # the fake sends Retry-After: 7
        with mock.patch.object(config, "PLAYER2_RETRY_DELAYS_S", (1.0,)), \
             mock.patch.object(config, "PLAYER2_RETRY_MIN_ATTEMPT_S", 120.0), \
             mock.patch.object(pc.time, "sleep") as sleep:
            with self.assertRaisesRegex(RuntimeError, "rate limited"):
                pc.send_message("Plan.", timeout=125)  # 7 s Retry-After + 120 s attempt > 125 s
        sleep.assert_not_called()

    def test_stream_without_done_or_finish_is_an_error(self) -> None:
        self.fake.finish_reason = None
        self.fake.omit_done = True
        with self.assertRaisesRegex(RuntimeError, "ended before the reply finished"):
            pc.send_message("Plan.", timeout=5)

    def test_slow_failure_is_not_retried(self) -> None:
        self.fake.chat_status, self.fake.fail_times = 500, 1
        with mock.patch.object(config, "PLAYER2_RETRY_DELAYS_S", (10.0,)), \
             mock.patch.object(config, "PLAYER2_RETRY_MAX_FAILED_S", -1.0), mock.patch.object(pc.time, "sleep"):
            with self.assertRaisesRegex(RuntimeError, "probably busy"):
                pc.send_message("Plan.", timeout=120)
        self.assertEqual(len(self.fake.chats()), 1)

    def test_plain_json_reply_is_still_accepted(self) -> None:
        text, _finish, usage = pc._stream_chat({"messages": [{"role": "user", "content": "x"}], "stream": False},
                                               timeout=5, resource=None, suggested_model=None)
        self.assertIn("orders", text)
        self.assertEqual(usage["output_tokens"], 12)

    def test_cut_reply_is_an_error(self) -> None:
        self.fake.finish_reason = "length"
        with self.assertRaisesRegex(RuntimeError, "length limit"):
            pc.send_message("Plan.", timeout=5)

    def test_app_not_running_is_a_clear_error(self) -> None:
        self.fake.close()
        with self.assertRaisesRegex(RuntimeError, "not reachable"):
            pc.send_message("Plan.", timeout=5)

    def test_session_keeps_history_and_drops_oldest_beyond_cap(self) -> None:
        with mock.patch.object(config, "PLAYER2_HISTORY_TOKENS", 5000):
            session = pc.Player2Session(timeout=5)
            session.ask("a" * 4000)
            session.ask("b" * 4000)
            sent = [m["content"] for m in self.fake.chats()[-1][1]["messages"]]
            self.assertIn("a" * 4000, sent)
            session.ask("c" * 9000)
            sent = [m["content"] for m in self.fake.chats()[-1][1]["messages"]]
            self.assertNotIn("a" * 4000, sent)
            self.assertEqual(sent[-1], "c" * 9000)
            self.assertEqual(session.last_usage["output_tokens"], 12)
            session.close()
            self.assertFalse(session.is_alive)

    def test_catalog_hides_patron_models_from_free_accounts(self) -> None:
        free = model_catalog.discover_player2()
        self.assertEqual([m["model"] for m in free], ["gemini_3_8_flash"])
        self.assertEqual(free[0]["efforts"], [])
        self.fake.patron_tier = "Patron"
        self.assertEqual([m["model"] for m in model_catalog.discover_player2()], ["gemini_3_8_flash", "claude-opus-5"])

    def test_planner_uses_native_player2_session(self) -> None:
        self.assertIn("player2", config.AGENTS)
        with planner.TurnSession(agent="player2", model=None, thinking=None, timeout=5) as session:
            self.assertEqual(session.session_kind, "player2_session")
            plan = session.plan_prompt("Plan your turn.")["plan"]
            self.assertEqual(plan["orders"], [])
        raw = planner._invoke_agent_text(agent="player2", prompt="Plan.", timeout=5)
        self.assertIn("orders", raw)


class HeartbeatTests(unittest.TestCase):
    def test_heartbeat_stops_after_idle_limit(self) -> None:
        calls: list[int] = []
        with mock.patch.object(config, "PLAYER2_HEARTBEAT_S", 0.0), \
             mock.patch.object(config, "PLAYER2_HEARTBEAT_IDLE_S", 0.0), \
             mock.patch.object(pc, "health", side_effect=lambda: calls.append(1)), \
             mock.patch.object(pc.time, "sleep"):
            pc.note_activity()
            thread = pc._hb_thread
            self.assertIsNotNone(thread)
            thread.join(5)
            self.assertFalse(thread.is_alive())
        self.assertIsNone(pc._hb_thread)

    def test_stop_heartbeat_ends_the_thread(self) -> None:
        with mock.patch.object(config, "PLAYER2_HEARTBEAT_S", 10.0), \
             mock.patch.object(config, "PLAYER2_HEARTBEAT_IDLE_S", 3600.0), \
             mock.patch.object(pc, "health"), mock.patch.object(pc.time, "sleep"):
            pc.note_activity()
            thread = pc._hb_thread
            pc.stop_heartbeat()
            thread.join(5)
            self.assertFalse(thread.is_alive())


if __name__ == "__main__":
    unittest.main()
