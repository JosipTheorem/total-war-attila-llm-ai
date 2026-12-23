"""Player2 wrapper over the Player2 desktop app's local HTTP API (stdlib `urllib` only).

Player2 (https://player2.game) is a free desktop app: each player signs in once in the app and
then mods use that player's own free model / daily credits ("Joules"). There is no API key:
every request carries this project's Game Client ID in the `player2-game-key` header.

Documented API (the app's own OpenAPI at http://127.0.0.1:<port>/v1/openapi.json, read on
15 Dec 2026, Player2 app 0.10.97):

* The port is in `%APPDATA%/game.player2.client/api.port` (macOS/Linux paths below); the file
  exists only while the app runs. Default 4315. Always use 127.0.0.1 (localhost has IPv6 issues).
* `POST /v1/chat/completions` (OpenAI-style, no `model` field: the model is the one the player
  picked in the app). `response_format: {"type": "json_object"}` is supported.
* `GET /v1/health` should be pinged every 60 s while the game is really being played: Player2
  uses it to count time spent (part of its creator revenue share).
* `GET /v1/joules` returns the player's credit balance and patron tier.
* `player2-resource` names the feature a call is for; `player2-suggested-model` suggests a
  catalogue model for it. Both only take effect once Player2 has registered the feature for
  this game; an unknown feature is served as if the header were absent (never refused).

Measured live (15 Dec 2026): a tiny JSON chat call answered in 3-4 s from `gpt-oss-120b`
(the account's default model) with valid JSON.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

SYSTEM_PROMPT = (
    "You are a strategy AI for a faction in the game Total War: ATTILA. "
    "Follow the user's instructions exactly. Reply with only one valid JSON object."
)
DEFAULT_PORT = 4315
_CHARS_PER_TOKEN = 2.5  # same conservative estimate as the Ollama client

last_usage: dict[str, int] | None = None


def _setting(name: str, default: Any) -> Any:
    """Read a PLAYER2_* setting from ai_agent.faction_ai.config (default when unavailable)."""
    try:
        from ai_agent.faction_ai import config
    except Exception:  # noqa: BLE001 - the client also runs standalone
        return default
    return getattr(config, name, default)


def game_client_id() -> str:
    value = str(_setting("PLAYER2_GAME_CLIENT_ID", "") or os.environ.get("PLAYER2_GAME_CLIENT_ID", "")).strip()
    if not value:
        raise RuntimeError("PLAYER2_GAME_CLIENT_ID is not set in ai_agent/faction_ai/config.py.")
    return value


def port_file() -> Path:
    if sys.platform == "win32":
        root = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return root / "game.player2.client" / "api.port"


def base_url() -> str:
    """http://127.0.0.1:<port>/v1 from the app's api.port file (default port when unreadable)."""
    port = DEFAULT_PORT
    try:
        text = port_file().read_text(encoding="utf-8").strip()
        if text.isdigit() and 0 < int(text) < 65536:
            port = int(text)
    except OSError:
        pass
    return f"http://127.0.0.1:{port}/v1"


def _headers(*, resource: str | None = None, suggested_model: str | None = None) -> dict[str, str]:
    headers = {"Content-Type": "application/json", "Accept": "application/json",
               "player2-game-key": game_client_id()}
    if resource:
        headers["player2-resource"] = resource
        if suggested_model:
            headers["player2-suggested-model"] = suggested_model
    return headers


def _error_detail(body: str) -> str:
    try:
        data = json.loads(body)
    except ValueError:
        return body.strip()[:300]
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err)[:300]
        return str(err or data.get("message") or data.get("detail") or data)[:300]
    return str(data)[:300]


class Player2HTTPError(RuntimeError):
    """An HTTP error from the Player2 app, with its status code and Retry-After (seconds) when given."""

    def __init__(self, message: str, code: int, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after


def _http_error(code: int, body: str, retry_after: str | None) -> Player2HTTPError:
    detail = _error_detail(body)
    try:
        wait_s = float(retry_after) if retry_after else None
    except ValueError:
        wait_s = None
    if code == 401:
        msg = f"Player2: not signed in. Open the Player2 app and sign in, then try again. ({detail})"
    elif code == 402:
        msg = ("Player2: out of credits (Joules). Wait for Player2's daily credits or pick a cheaper model in the "
               f"Player2 app. ({detail})")
    elif code == 429:
        wait = f" Retry after {retry_after}s." if retry_after else ""
        msg = f"Player2: rate limited.{wait} ({detail})"
    elif code in (500, 502, 503):
        msg = f"Player2 error (HTTP {code}): {detail}. Player2's AI service was probably busy; try again shortly."
    else:
        msg = f"Player2 error (HTTP {code}): {detail}"
    return Player2HTTPError(msg, code, wait_s)


def _offline_error(exc: BaseException) -> RuntimeError:
    running = port_file().is_file()
    hint = ("The Player2 app looks open but did not answer." if running
            else "Start the Player2 app (https://player2.game) and sign in.")
    return RuntimeError(f"Player2 is not reachable at {base_url()} ({exc}). {hint}")


def _request(method: str, path: str, payload: dict[str, Any] | None = None, *, timeout: float = 10.0,
             resource: str | None = None, suggested_model: str | None = None) -> Any:
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(base_url() + path, data=data, method=method,
                                 headers=_headers(resource=resource, suggested_model=suggested_model))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        raise _http_error(exc.code, exc.read().decode("utf-8", "replace"), exc.headers.get("Retry-After")) from exc
    except (socket.timeout, TimeoutError) as exc:
        raise TimeoutError(f"Player2 timed out after {timeout:.0f}s ({method} {path})") from exc
    except (urllib.error.URLError, ConnectionError) as exc:
        raise _offline_error(exc) from exc
    try:
        return json.loads(body or "null")
    except ValueError as exc:
        raise RuntimeError(f"Player2 returned non-JSON from {path}: {body[:200]!r}") from exc


def health() -> dict[str, Any]:
    data = _request("GET", "/health", timeout=5.0)
    if not isinstance(data, dict):
        raise RuntimeError(f"Unexpected Player2 /health reply: {data!r}")
    return data


def joules() -> dict[str, Any]:
    """{'joules': int, 'patron_tier': str, 'user_id': str}; raises when not signed in."""
    data = _request("GET", "/joules", timeout=5.0)
    if not isinstance(data, dict) or "joules" not in data:
        raise RuntimeError(f"Unexpected Player2 /joules reply: {data!r}")
    return data


def find_player2() -> str:
    """Return a status line when the app answers and the player is signed in; raise otherwise."""
    version = health().get("client_version") or "?"
    info = joules()
    tier = info.get("patron_tier") or "free account"
    return f"{base_url()} (Player2 {version}, signed in, {info.get('joules')} Joules, {tier})"


def list_models(*, patron: bool = False) -> list[dict[str, Any]]:
    """Chat models this player can be suggested: [{model, label}]. Patron-only models need a patron."""
    data = _request("GET", "/catalog/models?kind=llm", timeout=10.0)
    items = data.get("data", []) if isinstance(data, dict) else (data or [])
    out = []
    for m in items:
        if not isinstance(m, dict) or not m.get("id") or (m.get("patron_only") and not patron):
            continue
        price = m.get("price") or {}
        cost = f", {price.get('joules')} J/{price.get('per', '1k_tokens')}" if price.get("joules") is not None else ""
        out.append({"model": str(m["id"]), "label": f"{m.get('name') or m['id']}{cost}"})
    return out


# --------------------------------------------------------------------------- heartbeat
_hb_lock = threading.Lock()
_hb_thread: threading.Thread | None = None
_hb_last_activity = 0.0


def _heartbeat_loop() -> None:
    global _hb_thread
    interval = max(10.0, float(_setting("PLAYER2_HEARTBEAT_S", 60.0)))
    idle_limit = float(_setting("PLAYER2_HEARTBEAT_IDLE_S", 1800.0))
    while True:
        with _hb_lock:
            if time.monotonic() - _hb_last_activity > idle_limit:
                _hb_thread = None
                return
        try:
            health()
        except Exception:  # noqa: BLE001 - a missed heartbeat must never disturb a turn
            pass
        time.sleep(interval)


def stop_heartbeat() -> None:
    """Stop the /health heartbeat now (the LLM session ended); the next Player2 call restarts it."""
    global _hb_last_activity
    with _hb_lock:
        _hb_last_activity = float("-inf")


def note_activity() -> None:
    """Mark real play activity and keep the 60 s /health heartbeat running.

    The heartbeat stops by itself after PLAYER2_HEARTBEAT_IDLE_S without a Player2 call, so only
    sessions where the AI is really playing are reported as time spent.
    """
    global _hb_thread, _hb_last_activity
    with _hb_lock:
        _hb_last_activity = time.monotonic()
        if _hb_thread is None or not _hb_thread.is_alive():
            _hb_thread = threading.Thread(target=_heartbeat_loop, name="player2_heartbeat", daemon=True)
            _hb_thread.start()


# --------------------------------------------------------------------------- chat
def estimate_tokens(text: str) -> int:
    return int(len(text or "") / _CHARS_PER_TOKEN) + 1


def _usage(data: dict[str, Any]) -> dict[str, int] | None:
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return None
    p, o = int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
    return {"input_tokens": p, "output_tokens": o, "total_tokens": int(usage.get("total_tokens") or p + o)}


_BUSY_CODES = (429, 500, 502, 503)


def _stream_chat(payload: dict[str, Any], *, timeout: float, resource: str | None,
                 suggested_model: str | None) -> tuple[str, str | None, dict[str, int] | None]:
    """POST a streamed chat completion and return (text, finish_reason, usage).

    Streaming is required: Player2's cloud gateway cuts a silent request after ~60 s (504 Gateway Timeout,
    HTML body), while a streamed reply keeps data flowing (measured 15 Dec 2026: the same DeepSeek prompt
    failed 3 x 60 s unstreamed and succeeded in 63 s streamed, never more than 1.1 s between lines).
    A plain JSON reply is accepted too. `timeout` is an end-to-end deadline.
    """
    deadline = time.monotonic() + timeout
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(base_url() + "/chat/completions", data=body, method="POST",
                                 headers=_headers(resource=resource, suggested_model=suggested_model))
    parts: list[str] = []
    finish: str | None = None
    usage: dict[str, int] | None = None
    done = False
    try:
        with urllib.request.urlopen(req, timeout=max(1.0, deadline - time.monotonic())) as resp:
            if "text/event-stream" not in (resp.headers.get("Content-Type") or ""):
                data = json.loads(resp.read().decode("utf-8", "replace") or "null")
                choice = ((data or {}).get("choices") or [{}])[0] if isinstance(data, dict) else {}
                return (str((choice.get("message") or {}).get("content") or ""), choice.get("finish_reason"),
                        _usage(data) if isinstance(data, dict) else None)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"Player2 timed out after {timeout:.0f}s (POST /chat/completions)")
                sock = getattr(getattr(getattr(resp, "fp", None), "raw", None), "_sock", None)
                if sock is not None:
                    sock.settimeout(max(0.5, remaining))
                line = resp.readline()
                if not line:
                    break
                line = line.strip()
                if not line.startswith(b"data:"):
                    continue
                raw = line[5:].strip()
                if raw == b"[DONE]":
                    done = True
                    break
                try:
                    evt = json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if not isinstance(evt, dict):
                    continue
                if evt.get("error"):
                    raise RuntimeError(f"Player2 stream error: {_error_detail(json.dumps(evt))}")
                usage = _usage(evt) or usage
                for ch in evt.get("choices") or []:
                    if not isinstance(ch, dict):
                        continue
                    content = (ch.get("delta") or {}).get("content")
                    if isinstance(content, str):
                        parts.append(content)
                    finish = ch.get("finish_reason") or finish
    except urllib.error.HTTPError as exc:
        raise _http_error(exc.code, exc.read().decode("utf-8", "replace"), exc.headers.get("Retry-After")) from exc
    except (socket.timeout, TimeoutError) as exc:
        raise TimeoutError(f"Player2 timed out after {timeout:.0f}s (POST /chat/completions)") from exc
    except (urllib.error.URLError, ConnectionError) as exc:
        raise _offline_error(exc) from exc
    except http.client.HTTPException as exc:
        raise RuntimeError(f"Player2 stream interrupted: {exc}") from exc
    if not done and finish is None:
        raise RuntimeError("Player2 stream ended before the reply finished (no [DONE] or finish_reason).")
    return "".join(parts), finish, usage


def chat(messages: list[dict[str, str]], *, model: str | None, timeout: float) -> tuple[str, dict[str, int] | None]:
    """Streamed chat completion (JSON object mode); returns (reply text, usage).

    Quick "busy" errors are retried within the same deadline. Measured 15 Dec 2026: the app returns HTTP 500
    after its upstream said "The AI service is temporarily busy" three times within ~6 s.
    """
    note_activity()
    payload = {"messages": messages, "response_format": {"type": "json_object"}, "stream": True}
    resource = str(_setting("PLAYER2_RESOURCE", "") or "").strip() or None
    deadline = time.monotonic() + timeout
    delays = [float(d) for d in _setting("PLAYER2_RETRY_DELAYS_S", (10.0, 30.0, 60.0))]
    while True:
        started = time.monotonic()
        try:
            text, finish, usage = _stream_chat(payload, timeout=max(1.0, deadline - time.monotonic()),
                                               resource=resource, suggested_model=model)
            break
        except Player2HTTPError as exc:
            remaining = deadline - time.monotonic()
            # Only a quick "busy" refusal is retried. A slow failure (e.g. an upstream 504 after 184 s)
            # was probably generated and billed anyway (measured 15 Dec 2026), so retrying would pay twice.
            slow = time.monotonic() - started > float(_setting("PLAYER2_RETRY_MAX_FAILED_S", 30.0))
            wait = max(delays[0], float(exc.retry_after or 0)) if delays else 0.0
            # A full turn call takes 30-190 s on Player2, so a retry needs real time left after the wait.
            min_attempt = float(_setting("PLAYER2_RETRY_MIN_ATTEMPT_S", 120.0))
            if exc.code not in _BUSY_CODES or slow or not delays or remaining < wait + min_attempt:
                raise
            delays.pop(0)
            time.sleep(wait)
    text = text.strip()
    if finish == "length":
        raise RuntimeError("Player2 model stopped at its length limit before finishing the reply.")
    if not text:
        raise RuntimeError(f"Player2 returned an empty reply (finish_reason={finish})")
    return text, usage


class Player2Session:
    """Multi-step conversation kept client-side (the chat API is stateless)."""

    def __init__(self, *, model: str | None = None, thinking: str | None = None, timeout: float = 60.0,
                 system_prompt: str | None = None) -> None:
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.model = (model or "").strip() or None  # None = the model chosen in the Player2 app
        self.thinking = thinking  # the Player2 app decides thinking; kept for the shared session interface
        self.timeout = float(timeout)
        self.system_prompt = (system_prompt.strip() if isinstance(system_prompt, str) and system_prompt.strip()
                              else SYSTEM_PROMPT)
        self.messages: list[dict[str, str]] = [{"role": "system", "content": self.system_prompt}]
        self.last_usage: dict[str, int] | None = None
        self.usage_log: list[dict[str, int]] = []
        self._closed = False

    @property
    def supports_custom_system_prompt(self) -> bool:
        return True

    @property
    def is_alive(self) -> bool:
        return not self._closed

    def prestart(self) -> None:
        """Nothing to load (the model runs in the cloud); just start the heartbeat."""
        if not self._closed:
            note_activity()

    def _fit_history(self, prompt: str) -> list[dict[str, str]]:
        """Drop the oldest exchanges beyond PLAYER2_HISTORY_TOKENS (every resent token costs credits)."""
        cap = int(_setting("PLAYER2_HISTORY_TOKENS", 48000))
        system = self.messages[0]
        fixed = estimate_tokens(system["content"]) + estimate_tokens(prompt)
        history = self.messages[1:]
        while history and fixed + sum(estimate_tokens(m["content"]) for m in history) > cap:
            history = history[2:]
        return [system, *history, {"role": "user", "content": prompt}]

    def ask(self, prompt: str, *, timeout: float | None = None) -> str:
        global last_usage
        if self._closed:
            raise RuntimeError("Player2 session is closed")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("prompt must not be empty")
        messages = self._fit_history(prompt)
        call_timeout = float(timeout) if (timeout is not None and timeout > 0) else self.timeout
        text, usage = chat(messages, model=self.model, timeout=call_timeout)
        self.messages = [*messages, {"role": "assistant", "content": text}]
        self.last_usage = last_usage = usage
        if usage:
            self.usage_log.append(usage)
        return text

    def close(self, *, kill: bool = False) -> None:  # noqa: ARG002 - same signature as the CLI sessions
        self._closed = True
        self.messages = self.messages[:1]

    def __enter__(self) -> Player2Session:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


def send_message(prompt: str, *, model: str | None = None, thinking: str | None = None, timeout: float = 60.0,
                 dry_run: bool = False, system_prompt: str | None = None) -> str | dict[str, Any]:
    """Send one prompt through the Player2 app and return the reply text."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("prompt must not be empty")
    if timeout <= 0:
        raise ValueError("timeout must be positive")
    if dry_run:
        return {"server": base_url(), "model": model, "thinking": thinking, "prompt": prompt, "timeout": float(timeout)}
    with Player2Session(model=model, thinking=thinking, timeout=timeout, system_prompt=system_prompt) as session:
        return session.ask(prompt)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Send a prompt through the Player2 app, or show its status.")
    parser.add_argument("--prompt", help="Prompt text, or '-' to read from stdin.")
    parser.add_argument("--model", default=None, help="Suggested catalogue model id (default: the app's choice).")
    parser.add_argument("--timeout", type=float, default=60.0, help="Timeout in seconds.")
    parser.add_argument("--status", action="store_true", help="Show app/sign-in/Joules status and exit.")
    parser.add_argument("--list", action="store_true", help="List suggestible chat models and exit.")
    parser.add_argument("--dry-run", action="store_true", help="Print request details without running.")
    args = parser.parse_args(argv)
    try:
        if args.status:
            print(find_player2())
            return 0
        if args.list:
            print(json.dumps(list_models(), indent=2, ensure_ascii=False))
            return 0
        if not args.prompt:
            parser.error("--prompt is required unless --status or --list is given")
        prompt = sys.stdin.read() if args.prompt == "-" else args.prompt
        out = send_message(prompt, model=args.model, timeout=args.timeout, dry_run=args.dry_run)
    except Exception as exc:  # noqa: BLE001
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(out, indent=2, ensure_ascii=False) if isinstance(out, dict) else out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
