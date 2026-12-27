"""Offline tests for the Ollama client against a fake local Ollama HTTP server (no real models)."""

from __future__ import annotations

import json
import os
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from unittest import mock

from ai_agent import model_catalog
from ai_agent.faction_ai import config, planner
from ai_agent.ollama_agent import client as oc


class FakeOllama:
    """Tiny stand-in for the Ollama REST API: /api/version, /api/tags, /api/show, /api/chat, /api/generate."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, dict[str, Any]]] = []
        self.models = {
            "qwen-think:9b": {"capabilities": ["completion", "thinking"], "ctx": 262144, "size": "9.7B"},
            "plain:3b": {"capabilities": ["completion"], "ctx": 8192, "size": "3B"},
            "embed:0.6b": {"capabilities": ["embedding"], "ctx": 32768, "size": "0.6B"},
        }
        self.reply = '{"orders": [], "thought_summary": "hold"}'
        self.prompt_eval_count: int | None = None
        self.done_reason = "stop"
        self.loaded: set[str] = set()
        self.delay_s = 0.0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                pass

            def _json(self, code: int, body: Any) -> None:
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:  # noqa: N802
                fake.requests.append((self.path, {}))
                if self.path == "/api/version":
                    self._json(200, {"version": "0.35.1"})
                elif self.path == "/api/ps":
                    self._json(200, {"models": [{"name": n} for n in sorted(fake.loaded)]})
                elif self.path == "/api/tags":
                    self._json(200, {"models": [{"name": n, "details": {"parameter_size": m["size"]}}
                                                for n, m in fake.models.items()]})
                else:
                    self._json(404, {"error": "not found"})

            def do_POST(self) -> None:  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
                fake.requests.append((self.path, body))
                model = body.get("model")
                if self.path == "/api/show":
                    m = fake.models.get(model)
                    if m is not None and m.get("broken"):
                        self._json(500, {"error": "broken manifest"})
                    elif m is None:
                        self._json(404, {"error": f"model '{model}' not found"})
                    else:
                        self._json(200, {"capabilities": m["capabilities"],
                                         "model_info": {"x.context_length": m["ctx"]}})
                elif self.path == "/api/generate":
                    if body.get("keep_alive") == 0:
                        fake.loaded.discard(model)
                    else:
                        fake.loaded.add(model)
                    self._json(200, {"done": True})
                elif self.path == "/api/chat":
                    if model not in fake.models:
                        self._json(404, {"error": f"model '{model}' not found"})
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-ndjson")
                    self.end_headers()
                    if fake.delay_s:
                        time.sleep(fake.delay_s)
                    try:
                        self._stream(body)
                    except ConnectionError:
                        pass  # the client gave up (timeout test)
                else:
                    self._json(404, {"error": "not found"})

            def _stream(self, body: dict[str, Any]) -> None:
                half = len(fake.reply) // 2
                for chunk in (fake.reply[:half], fake.reply[half:]):
                    self.wfile.write((json.dumps({"message": {"content": chunk}, "done": False}) + "\n").encode())
                    self.wfile.flush()
                prompt_tokens = fake.prompt_eval_count
                if prompt_tokens is None:
                    prompt_tokens = sum(len(m["content"]) for m in body["messages"]) // 3
                self.wfile.write((json.dumps({"done": True, "done_reason": fake.done_reason,
                                              "prompt_eval_count": prompt_tokens, "eval_count": 12}) + "\n").encode())

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def chats(self) -> list[dict[str, Any]]:
        return [body for path, body in self.requests if path == "/api/chat"]


class OllamaClientTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fake = FakeOllama()
        self.addCleanup(self.fake.close)
        patcher = mock.patch.object(config, "OLLAMA_HOST", self.fake.url)
        patcher.start()
        self.addCleanup(patcher.stop)
        oc._show.cache_clear()
        self.addCleanup(oc._show.cache_clear)
        oc._resolved_base = None
        self.addCleanup(setattr, oc, "_resolved_base", None)

    def test_base_url_normalisation(self) -> None:
        with mock.patch.object(config, "OLLAMA_HOST", None), mock.patch.dict("os.environ", {"OLLAMA_HOST": "0.0.0.0:11500"}):
            self.assertEqual(oc.base_url(), "http://127.0.0.1:11500")
        with mock.patch.object(config, "OLLAMA_HOST", None), mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(oc.base_url(), "http://127.0.0.1:11434")

    def test_falls_back_to_another_loopback_address(self) -> None:
        port = self.fake.url.rsplit(":", 1)[1]
        live = f"http://localhost:{port}"
        with mock.patch.object(config, "OLLAMA_HOST", None), mock.patch.dict("os.environ"), \
             mock.patch.object(oc, "DEFAULT_HOST", "http://127.0.0.1:9"), \
             mock.patch.object(oc, "_LOCAL_CANDIDATES", ("http://127.0.0.1:9", live)):
            os.environ.pop("OLLAMA_HOST", None)  # keep the rest: Windows needs SYSTEMROOT to resolve "localhost"
            self.assertIn("0.35.1", oc.find_ollama())
            self.assertEqual(oc.base_url(), live)  # remembered for later calls
            oc._resolved_base = None
            with mock.patch.object(oc, "_LOCAL_CANDIDATES", ("http://127.0.0.1:9", "http://127.0.0.1:8")):
                with self.assertRaisesRegex(RuntimeError, "tried .*127.0.0.1:9.*127.0.0.1:8.*Refresh models"):
                    oc.find_ollama()

    def test_find_and_list_models_skip_embedding_models(self) -> None:
        self.assertIn("0.35.1", oc.find_ollama())
        models = {m["model"]: m for m in oc.list_models()}
        self.assertEqual(set(models), {"qwen-think:9b", "plain:3b"})
        self.assertTrue(models["qwen-think:9b"]["thinking"])
        self.assertFalse(models["plain:3b"]["thinking"])
        self.assertEqual(models["qwen-think:9b"]["label"], "qwen-think:9b (9.7B)")

    def test_catalog_offers_thinking_levels_only_for_thinking_models(self) -> None:
        result = model_catalog.discover_provider("ollama")
        self.assertTrue(result["ok"], result)
        efforts = {m["model"]: m["efforts"] for m in result["models"]}
        self.assertEqual(efforts["qwen-think:9b"], ["none", "low", "medium", "high"])
        self.assertEqual(efforts["plain:3b"], [])

    def test_think_mapping(self) -> None:
        self.assertIsNone(oc.think_value("qwen-think:9b", None))
        self.assertIs(oc.think_value("qwen-think:9b", "none"), False)
        self.assertEqual(oc.think_value("qwen-think:9b", "low"), "low")
        self.assertIsNone(oc.think_value("plain:3b", "high"))  # never sent to non-thinking models

    def test_context_size_is_fixed_per_model(self) -> None:
        # One size per model (a different num_ctx would make Ollama reload the model).
        self.assertEqual(oc.context_size("qwen-think:9b"), config.OLLAMA_NUM_CTX)
        self.assertEqual(oc.context_size("plain:3b"), 8192)  # capped by the model's own limit
        oc.send_message("short", model="qwen-think:9b", timeout=5)
        oc.send_message("x" * 30000, model="qwen-think:9b", timeout=5)
        sizes = {body["options"]["num_ctx"] for body in self.fake.chats()}
        self.assertEqual(sizes, {config.OLLAMA_NUM_CTX})

    def test_context_size_follows_the_profile_setting(self) -> None:
        with mock.patch.object(config, "OLLAMA_NUM_CTX", 16384):
            self.assertEqual(oc.context_size("qwen-think:9b"), 16384)
            oc.send_message("hi", model="qwen-think:9b", timeout=5)
        self.assertEqual(self.fake.chats()[-1]["options"]["num_ctx"], 16384)

    def test_unload_only_touches_loaded_models(self) -> None:
        self.assertFalse(oc.unload_model("plain:3b"))  # not loaded: no keep_alive-0 request
        self.assertFalse(any(p == "/api/generate" for p, _ in self.fake.requests))
        self.fake.loaded.add("plain:3b")
        self.assertTrue(oc.unload_model("plain:3b"))
        self.assertNotIn("plain:3b", self.fake.loaded)
        with mock.patch.object(config, "OLLAMA_HOST", "http://127.0.0.1:9"):
            self.assertFalse(oc.unload_model("plain:3b"))  # offline: best effort, no exception

    def test_untagged_names_match_latest(self) -> None:
        self.assertEqual(oc.normalize_model_name("llama3"), "llama3:latest")
        self.assertEqual(oc.normalize_model_name("qwen3.5:9b"), "qwen3.5:9b")
        self.assertEqual(oc.normalize_model_name("hf.co/user/model"), "hf.co/user/model:latest")

    def test_broken_model_is_skipped_not_fatal(self) -> None:
        self.fake.models["broken:1b"] = {"capabilities": ["completion"], "ctx": 4096, "size": "1B", "broken": True}
        self.assertEqual({m["model"] for m in oc.list_models()}, {"qwen-think:9b", "plain:3b"})

    def test_send_message_streams_json_with_context_and_think(self) -> None:
        reply = oc.send_message("x" * 30000, model="qwen-think:9b", thinking="low", timeout=5)
        self.assertEqual(json.loads(reply)["thought_summary"], "hold")
        body = self.fake.chats()[-1]
        self.assertEqual(body["format"], "json")
        self.assertTrue(body["stream"])
        self.assertEqual(body["think"], "low")
        self.assertEqual(body["options"]["num_ctx"], config.OLLAMA_NUM_CTX)
        self.assertEqual(body["messages"][0]["role"], "system")
        self.assertEqual(oc.last_usage["output_tokens"], 12)

    def test_minimum_timeout_for_local_models(self) -> None:
        self.assertEqual(oc.OllamaSession(model="plain:3b", timeout=60).timeout, config.OLLAMA_MIN_TIMEOUT_S)

    def test_missing_model_and_offline_server_have_clear_errors(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "ollama pull nope:1b"):
            oc.send_message("hi", model="nope:1b", timeout=5)
        with self.assertRaisesRegex(ValueError, "Choose an Ollama model"):
            oc.send_message("hi", model=None, timeout=5)
        with mock.patch.object(config, "OLLAMA_HOST", "http://127.0.0.1:9"):
            with self.assertRaisesRegex(RuntimeError, "Start the Ollama app"):
                oc.find_ollama()

    def test_cut_prompt_is_reported_instead_of_silently_used(self) -> None:
        # Too big for the model's context: refused before sending.
        with self.assertRaisesRegex(RuntimeError, "does not fit"):
            oc.send_message("x" * 30000, model="plain:3b", timeout=5)
        self.assertEqual(self.fake.chats(), [])
        # Server reports the whole context used.
        self.fake.prompt_eval_count = 8192
        with self.assertRaisesRegex(RuntimeError, "did not fit"):
            oc.send_message("hello", model="plain:3b", timeout=5)

    def test_reply_cut_by_context_is_an_error(self) -> None:
        self.fake.done_reason = "length"
        with self.assertRaisesRegex(RuntimeError, "ran out of context"):
            oc.send_message("hello", model="plain:3b", timeout=5)

    def test_prestart_loads_in_background_with_turn_context(self) -> None:
        session = oc.OllamaSession(model="qwen-think:9b", timeout=5)
        session.prestart()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not any(p == "/api/generate" for p, _ in self.fake.requests):
            time.sleep(0.02)
        loads = [body for path, body in self.fake.requests if path == "/api/generate"]
        self.assertEqual(loads[0]["options"]["num_ctx"], config.OLLAMA_NUM_CTX)

    def test_deadline_is_enforced_while_model_is_still_reading(self) -> None:
        self.fake.delay_s = 2.0
        with mock.patch.object(config, "OLLAMA_MIN_TIMEOUT_S", 0.5):
            started = time.monotonic()
            with self.assertRaises(TimeoutError):
                oc.send_message("hello", model="plain:3b", timeout=0.5)
            self.assertLess(time.monotonic() - started, 2.0)

    def test_session_keeps_history_and_trims_oldest_exchange(self) -> None:
        session = oc.OllamaSession(model="plain:3b", timeout=5)
        session.ask("a" * 4000)
        session.ask("b" * 4000)
        self.assertEqual([m["role"] for m in self.fake.chats()[-1]["messages"]], ["system", "user", "assistant", "user"])
        # A third large prompt no longer fits the 8192-token model with history: oldest exchange is dropped.
        session.ask("c" * 9000)
        sent = self.fake.chats()[-1]["messages"]
        self.assertNotIn("a" * 4000, [m["content"] for m in sent])
        self.assertEqual(sent[-1]["content"], "c" * 9000)
        session.close()
        self.assertFalse(session.is_alive)

    def test_turn_call_interrupts_a_background_review_which_then_starts_again(self) -> None:
        self.fake.delay_s = 0.6
        replies: list[str] = []

        def review() -> None:
            with oc.background_calls():
                replies.append(oc.OllamaSession(model="plain:3b", timeout=10).ask("review"))

        with mock.patch.object(oc, "REVIEW_QUIET_S", 0.0):
            worker = threading.Thread(target=review)
            worker.start()
            time.sleep(0.2)
            oc.OllamaSession(model="plain:3b", timeout=10).ask("turn")
            worker.join(10)
        self.assertEqual([c["messages"][-1]["content"] for c in self.fake.chats()], ["review", "turn", "review"])
        self.assertEqual(len(replies), 1)

    def test_planner_uses_native_ollama_session(self) -> None:
        with planner.TurnSession(agent="ollama", model="qwen-think:9b", thinking="none", timeout=5) as session:
            self.assertEqual(session.session_kind, "ollama_session")
            plan = session.plan_prompt("Plan your turn.")["plan"]
            self.assertEqual(plan["orders"], [])
            self.assertEqual(session.last_usage["output_tokens"], 12)
        self.assertIs(self.fake.chats()[-1]["think"], False)
        raw = planner._invoke_agent_text(agent="ollama", prompt="Plan.", model="plain:3b", timeout=5)
        self.assertIn("orders", raw)


if __name__ == "__main__":
    unittest.main()
