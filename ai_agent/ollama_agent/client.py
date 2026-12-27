"""Local Ollama model wrapper over Ollama's localhost HTTP API (stdlib `urllib` only).

Ollama runs models on the player's own machine, so there is no login, quota or bill.
The wrapper talks to the documented REST API of the running Ollama app
(`/api/version`, `/api/tags`, `/api/show`, `/api/chat`). It never pulls or deletes models.

Choices made for the game AI (verified against Ollama 0.35.1, 4 Dec 2026):

* Ollama loads models with a 4096-token context by default and silently drops the start
  of longer prompts. Turn prompts are ~5k-18k tokens, so every call sets `num_ctx` to ONE
  fixed size per model (OLLAMA_NUM_CTX, capped by the model's own limit). A different
  num_ctx makes Ollama reload the model, so sizes are never mixed between factions, turns,
  strategic reviews or the prestart load.
* Prompt sizes are estimated conservatively (no tokenizer API): the oldest exchanges are
  dropped client-side before they could overflow, a prompt that cannot fit is refused
  before sending, and a reply cut by the context (done_reason "length") is an error.
  `prompt_eval_count` is not proof that nothing was cut (cached prefixes are not counted).
* Every game prompt expects one JSON object, so requests use `format: "json"`.
* Thinking maps to Ollama's `think`: "none"/"off" -> false, low/medium/high -> that level
  (accepted by thinking models; low thinks far less than high), unset -> the model default.
  `think` is only sent to models whose `/api/show` capabilities include "thinking".
* Replies are streamed so the caller's timeout is a real end-to-end deadline even while
  the model is still reading a long prompt. Local models are slower than cloud CLIs and the
  first call also loads the model into memory, so the timeout is at least OLLAMA_MIN_TIMEOUT_S.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import http.client
import json
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

SYSTEM_PROMPT = (
    "You are a strategy AI for a faction in the game Total War: ATTILA. "
    "Follow the user's instructions exactly. Reply with only one valid JSON object."
)
DEFAULT_HOST = "http://127.0.0.1:11434"
_OFF_WORDS = ("none", "off", "false", "minimal")
_USAGE_KEYS = ("input_tokens", "output_tokens", "total_tokens")
# Tokenizer-free estimate with headroom: an MK1212 turn prompt measured 2.98 chars/token
# (52,440 chars = 17,577 tokens, qwen3.5); digit-heavy JSON tokenizes denser, so assume 2.5.
_CHARS_PER_TOKEN = 2.5
_REPLY_RESERVE_TOKENS = 4096
_THINKING_RESERVE_TOKENS = 4096

last_usage: dict[str, int] | None = None


def _setting(name: str, default: Any) -> Any:
    """Read an OLLAMA_* setting from ai_agent.faction_ai.config (default when unavailable)."""
    try:
        from ai_agent.faction_ai import config
    except Exception:  # noqa: BLE001 - the client also runs standalone
        return default
    return getattr(config, name, default)


# Loopback addresses tried in order when no host is configured; the first that answers is remembered.
_LOCAL_CANDIDATES = ("http://127.0.0.1:11434", "http://localhost:11434", "http://[::1]:11434")
_resolved_base: str | None = None


def _configured_host() -> str:
    return str(_setting("OLLAMA_HOST", None) or os.environ.get("OLLAMA_HOST", "") or "").strip()


def base_url() -> str:
    """Ollama server URL: config.OLLAMA_HOST, else the OLLAMA_HOST env var, else the local address that answered."""
    if not _configured_host() and _resolved_base:
        return _resolved_base
    return _normalize_url(_configured_host() or DEFAULT_HOST)


def _normalize_url(raw: str) -> str:
    raw = raw.strip()
    if "://" not in raw:
        raw = "http://" + raw
    parts = urllib.parse.urlsplit(raw)
    host = parts.hostname or "127.0.0.1"
    if host in ("0.0.0.0", "::", "[::]"):
        host = "127.0.0.1"  # a bind-all server address is reached through loopback
    port = parts.port or 11434
    if ":" in host:
        host = f"[{host}]"
    return f"{parts.scheme or 'http'}://{host}:{port}"


def _request(path: str, payload: dict[str, Any] | None = None, *, timeout: float = 10.0) -> Any:
    """Call the Ollama API. Without a configured host, other loopback addresses are tried when the first refuses."""
    global _resolved_base
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    bases = [base_url()]
    if not _configured_host():
        bases += [c for c in _LOCAL_CANDIDATES if c not in bases]
    last_exc: BaseException | None = None
    for base in bases:
        req = urllib.request.Request(base + path, data=data, headers={"Content-Type": "application/json"},
                                     method="GET" if data is None else "POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                result = json.loads(resp.read().decode("utf-8") or "null")
        except urllib.error.HTTPError as exc:
            raise _http_error(exc, payload) from exc
        except (urllib.error.URLError, ConnectionError, socket.timeout, TimeoutError) as exc:
            last_exc = exc
            continue
        if not _configured_host():
            _resolved_base = base
        return result
    assert last_exc is not None
    raise _offline_error(last_exc, tried=bases) from last_exc


def _offline_error(exc: BaseException, *, tried: list[str] | None = None) -> RuntimeError:
    where = ", ".join(tried) if tried else base_url()
    return RuntimeError(
        f"Ollama is not reachable (tried {where}: {exc}). Start the Ollama app and try again. "
        "Check that its icon is in the system tray; if you started it after this launcher, click Refresh models; "
        "if you changed OLLAMA_HOST, use the same address here."
    )


def _http_error(exc: urllib.error.HTTPError, payload: dict[str, Any] | None) -> RuntimeError:
    try:
        detail = json.loads(exc.read().decode("utf-8", "replace")).get("error") or ""
    except Exception:  # noqa: BLE001
        detail = ""
    model = (payload or {}).get("model")
    if exc.code == 404 and model:
        return RuntimeError(f"Ollama model {model!r} is not installed. Run `ollama pull {model}` first.")
    return RuntimeError(f"ollama error (HTTP {exc.code}): {detail or exc.reason}")


def find_ollama() -> str:
    """Return the Ollama server URL when it answers; raise when Ollama is not running."""
    info = _request("/api/version", timeout=5.0)
    if not isinstance(info, dict) or not info.get("version"):
        raise RuntimeError(f"Unexpected /api/version reply from {base_url()}: {info!r}")
    return f"{base_url()} (Ollama {info['version']})"


@functools.lru_cache(maxsize=64)
def _show_cached(server: str, model: str) -> dict[str, Any]:  # noqa: ARG001 - server is part of the cache key
    data = _request("/api/show", {"model": model}, timeout=15.0)
    return data if isinstance(data, dict) else {}


def _show(model: str) -> dict[str, Any]:
    return _show_cached(base_url(), model)


_show.cache_clear = _show_cached.cache_clear  # type: ignore[attr-defined]


def model_capabilities(model: str) -> list[str]:
    return [c for c in (_show(model).get("capabilities") or []) if isinstance(c, str)]


def model_context_limit(model: str) -> int | None:
    for key, value in (_show(model).get("model_info") or {}).items():
        if key.endswith(".context_length") and isinstance(value, int) and value > 0:
            return value
    return None


def list_models() -> list[dict[str, Any]]:
    """Installed chat-capable models: [{model, label, thinking, context_length}].

    Embedding-only models are skipped, and so is a single model whose details cannot be read.
    /api/show calls run in parallel so discovery stays fast with many installed models.
    """
    tags = _request("/api/tags", timeout=10.0)
    entries = [e for e in ((tags.get("models") if isinstance(tags, dict) else None) or []) if isinstance(e, dict)]
    named = [(e, e.get("name") or e.get("model")) for e in entries]
    named = [(e, n) for e, n in named if isinstance(n, str) and n]

    def details(name: str) -> dict[str, Any] | None:
        try:
            return {"caps": model_capabilities(name), "ctx": model_context_limit(name)}
        except Exception:  # noqa: BLE001 - one broken model must not hide the others
            return None

    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=max(1, min(8, len(named)))) as pool:
        infos = list(pool.map(lambda pair: details(pair[1]), named))
    out: list[dict[str, Any]] = []
    for (entry, name), info in zip(named, infos):
        if info is None or (info["caps"] and "completion" not in info["caps"]):
            continue
        size = (entry.get("details") or {}).get("parameter_size")
        out.append({
            "model": name,
            "label": f"{name} ({size})" if size else name,
            "thinking": "thinking" in info["caps"],
            "context_length": info["ctx"],
        })
    return out


def normalize_model_name(name: str) -> str:
    """Ollama treats an untagged name as `<name>:latest`."""
    name = name.strip()
    last = name.rsplit("/", 1)[-1]
    return name if ":" in last else f"{name}:latest"


def think_value(model: str, thinking: str | None) -> bool | str | None:
    """Map a launcher thinking level to Ollama's `think` field (None = leave the model default)."""
    if thinking is None or not str(thinking).strip():
        return None
    if "thinking" not in model_capabilities(model):
        return None
    level = str(thinking).strip().lower()
    if level in _OFF_WORDS:
        return False
    return level if level in ("low", "medium", "high") else True


def estimate_tokens(text: str) -> int:
    return int(len(text or "") / _CHARS_PER_TOKEN) + 1


def reply_reserve(model: str) -> int:
    """Tokens kept free for the reply. Thinking-capable models always get extra room: some
    (e.g. gpt-oss) keep thinking even when asked not to."""
    return _REPLY_RESERVE_TOKENS + (_THINKING_RESERVE_TOKENS if "thinking" in model_capabilities(model) else 0)


def context_size(model: str) -> int:
    """The one num_ctx used for `model`: OLLAMA_NUM_CTX capped by the model's own limit.

    Fixed per model on purpose: Ollama reloads a model whenever num_ctx changes.
    """
    cap = int(_setting("OLLAMA_NUM_CTX", 32768))
    limit = model_context_limit(model)
    if limit:
        cap = min(cap, limit)
    return max(2048, cap)


def _effective_timeout(timeout: float) -> float:
    # Same rule as config.provider_timeout(), which outer waits (watch_turns) use.
    return max(float(timeout), float(_setting("OLLAMA_MIN_TIMEOUT_S", 300.0)))


def _usage(final: dict[str, Any]) -> dict[str, int] | None:
    prompt_tokens, output_tokens = final.get("prompt_eval_count"), final.get("eval_count")
    if not isinstance(prompt_tokens, int) and not isinstance(output_tokens, int):
        return None
    p, o = int(prompt_tokens or 0), int(output_tokens or 0)
    return {"input_tokens": p, "output_tokens": o, "total_tokens": p + o}


# Ollama answers one request at a time. Live 26 Dec 2026: turn calls waited 30-70 s behind our own strategic
# review, so a review is cut off when a turn call arrives and starts again once the turn calls are done.
MAX_REVIEW_INTERRUPTIONS = 3
REVIEW_QUIET_S = 3.0
_traffic = threading.Condition()
_turn_calls = 0
_last_turn_call = float("-inf")
_reviews: set[_Review] = set()
_this_thread = threading.local()


class _Review:
    """One interruptible background request; its socket is known even before Ollama starts to answer."""

    def __init__(self) -> None:
        self.interrupted = False
        self.sock: Any = None
        review = self

        class Connection(http.client.HTTPConnection):
            def connect(self) -> None:
                super().connect()
                review.sock = self.sock
                if review.interrupted:
                    review.interrupt()

        class SslConnection(http.client.HTTPSConnection):
            def connect(self) -> None:
                super().connect()
                review.sock = self.sock
                if review.interrupted:
                    review.interrupt()

        class Handler(urllib.request.HTTPHandler):
            def http_open(self, req: urllib.request.Request) -> Any:
                return self.do_open(Connection, req)

        class SslHandler(urllib.request.HTTPSHandler):
            def https_open(self, req: urllib.request.Request) -> Any:
                return self.do_open(SslConnection, req)

        self.open = urllib.request.build_opener(Handler, SslHandler).open

    def interrupt(self) -> None:
        self.interrupted = True
        if self.sock is not None:
            with contextlib.suppress(OSError):
                self.sock.shutdown(socket.SHUT_RDWR)


@contextlib.contextmanager
def background_calls() -> Any:
    """Calls made by this thread inside the block give way to turn calls."""
    prev = getattr(_this_thread, "background", False)
    _this_thread.background = True
    try:
        yield
    finally:
        _this_thread.background = prev


def stream_chat(
    model: str,
    messages: list[dict[str, str]],
    *,
    thinking: str | None,
    num_ctx: int,
    timeout: float,
) -> tuple[str, dict[str, int] | None]:
    """Ask the model; a background call is interrupted by turn calls and repeated afterwards."""
    global _turn_calls, _last_turn_call
    ask = functools.partial(_stream_chat, model, messages, thinking=thinking, num_ctx=num_ctx, timeout=timeout)
    if not getattr(_this_thread, "background", False):
        with _traffic:
            _turn_calls += 1
            for review in _reviews:
                review.interrupt()
        try:
            return ask()
        finally:
            with _traffic:
                _turn_calls -= 1
                _last_turn_call = time.monotonic()
                _traffic.notify_all()
    for attempt in range(MAX_REVIEW_INTERRUPTIONS + 1):
        review = _Review()
        with _traffic:
            while _turn_calls or time.monotonic() - _last_turn_call < REVIEW_QUIET_S:
                _traffic.wait(0.5)
            if attempt < MAX_REVIEW_INTERRUPTIONS:  # the last attempt is left to finish
                _reviews.add(review)
        try:
            return ask(opener=review.open)
        except Exception:
            if not review.interrupted:
                raise
        finally:
            with _traffic:
                _reviews.discard(review)
    raise AssertionError("the last attempt cannot be interrupted")


def _stream_chat(
    model: str,
    messages: list[dict[str, str]],
    *,
    thinking: str | None,
    num_ctx: int,
    timeout: float,
    opener: Any = None,
) -> tuple[str, dict[str, int] | None]:
    """POST /api/chat (streamed) and return (reply text, usage). Raises TimeoutError at the deadline."""
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": True,
        "format": "json",
        "keep_alive": str(_setting("OLLAMA_KEEP_ALIVE", "30m")),
        "options": {"num_ctx": int(num_ctx)},
    }
    think = think_value(model, thinking)
    if think is not None:
        payload["think"] = think
    deadline = time.monotonic() + timeout
    req = urllib.request.Request(base_url() + "/api/chat", data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    parts: list[str] = []
    final: dict[str, Any] = {}
    try:
        with (opener or urllib.request.urlopen)(req, timeout=max(1.0, deadline - time.monotonic())) as resp:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"ollama timed out after {timeout:.0f}s waiting for {model}")
                sock = getattr(getattr(getattr(resp, "fp", None), "raw", None), "_sock", None)
                if sock is not None:
                    sock.settimeout(max(0.5, remaining))
                line = resp.readline()
                if not line:
                    break
                try:
                    evt = json.loads(line.decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    continue
                if not isinstance(evt, dict):
                    continue
                if evt.get("error"):
                    raise RuntimeError(f"ollama error: {evt['error']}")
                msg = evt.get("message")
                content = msg.get("content") if isinstance(msg, dict) else None
                if isinstance(content, str):
                    parts.append(content)
                if evt.get("done"):
                    final = evt
                    break
    except urllib.error.HTTPError as exc:
        raise _http_error(exc, payload) from exc
    except (socket.timeout, TimeoutError) as exc:
        raise TimeoutError(f"ollama timed out after {timeout:.0f}s waiting for {model}") from exc
    except (urllib.error.URLError, ConnectionError) as exc:
        raise _offline_error(exc) from exc
    except http.client.HTTPException as exc:
        raise RuntimeError(f"ollama stream interrupted while reading {model}: {exc}") from exc
    if not final:
        raise RuntimeError(f"ollama stream for {model} ended before the reply finished")
    if final.get("done_reason") == "length":
        raise RuntimeError(
            f"{model} ran out of context ({num_ctx} tokens) before finishing its reply. "
            "Use less thinking, raise 'Ollama context' in Settings or pick a model with a longer context."
        )
    usage = _usage(final)
    if usage and usage["input_tokens"] >= num_ctx - 16:
        raise RuntimeError(
            f"Prompt did not fit the {num_ctx}-token context of {model} and was cut. "
            "Raise 'Ollama context' in Settings or use a model with a longer context."
        )
    text = "".join(parts).strip()
    if not text:
        raise RuntimeError(f"ollama returned an empty reply from {model} (done_reason={final.get('done_reason')})")
    return text, usage


def unload_model(model: str) -> bool:
    """Free the model's memory now (keep_alive 0) instead of waiting for OLLAMA_KEEP_ALIVE to expire.

    Used when an LLM session ends: Attila shares the GPU, so idle model weights should not hold VRAM.
    """
    try:
        # Only models that are loaded: a keep_alive-0 request for an idle model could load it first.
        running = _request("/api/ps", timeout=5.0)
        loaded = {normalize_model_name(str(m.get("name") or m.get("model") or ""))
                  for m in ((running or {}).get("models") or []) if isinstance(m, dict)}
        if normalize_model_name(model) not in loaded:
            return False
        _request("/api/generate", {"model": model, "keep_alive": 0}, timeout=15.0)
        return True
    except Exception:  # noqa: BLE001 - best effort; Ollama unloads by itself after keep_alive
        return False


def _require_model(model: str | None) -> str:
    if not model or not str(model).strip():
        raise ValueError("Choose an Ollama model (Ollama has no default model).")
    return str(model).strip()


class OllamaSession:
    """Multi-step conversation kept client-side (Ollama's chat API is stateless)."""

    def __init__(
        self,
        *,
        model: str | None = None,
        thinking: str | None = None,
        timeout: float = 60.0,
        system_prompt: str | None = None,
        enforce_min_timeout: bool = True,
    ) -> None:
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.model = model
        self.thinking = thinking
        self.timeout = _effective_timeout(timeout) if enforce_min_timeout else float(timeout)
        self.system_prompt = (
            system_prompt.strip()
            if isinstance(system_prompt, str) and system_prompt.strip()
            else SYSTEM_PROMPT
        )
        self.messages: list[dict[str, str]] = [{"role": "system", "content": self.system_prompt}]
        self.num_ctx: int | None = None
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
        """Start loading the model in the background (same num_ctx as real turns, no tokens generated)."""
        try:
            model = _require_model(self.model)
        except ValueError:
            return  # the first ask() reports it

        def load() -> None:
            try:
                _request("/api/generate", {"model": model, "keep_alive": str(_setting("OLLAMA_KEEP_ALIVE", "30m")),
                                           "options": {"num_ctx": context_size(model)}}, timeout=self.timeout)
            except Exception:  # noqa: BLE001 - the first ask() reports the real problem
                pass

        threading.Thread(target=load, name="ollama_prestart", daemon=True).start()

    def _fit_history(self, prompt: str, cap: int, reserve: int) -> list[dict[str, str]]:
        """Drop the oldest exchanges when the conversation would no longer fit the context."""
        system = self.messages[0]
        fixed = estimate_tokens(system["content"]) + estimate_tokens(prompt) + reserve
        if fixed > cap:
            raise RuntimeError(
                f"This prompt (~{fixed - reserve} tokens) does not fit the {cap}-token context of {self.model}. "
                "Raise 'Ollama context' in Settings or use a model with a longer context."
            )
        history = self.messages[1:]
        while history and fixed + sum(estimate_tokens(m["content"]) for m in history) > cap:
            history = history[2:]
        return [system, *history, {"role": "user", "content": prompt}]

    def ask(self, prompt: str, *, timeout: float | None = None) -> str:
        global last_usage
        if self._closed:
            raise RuntimeError("Ollama session is closed")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("prompt must not be empty")
        model = _require_model(self.model)
        self.num_ctx = context_size(model)
        messages = self._fit_history(prompt, self.num_ctx, reply_reserve(model))
        call_timeout = float(timeout) if (timeout is not None and timeout > 0) else self.timeout
        text, usage = stream_chat(model, messages, thinking=self.thinking, num_ctx=self.num_ctx, timeout=call_timeout)
        self.messages = [*messages, {"role": "assistant", "content": text}]
        self.last_usage = last_usage = usage
        if usage:
            self.usage_log.append(usage)
        return text

    def close(self, *, kill: bool = False) -> None:  # noqa: ARG002 - same signature as the CLI sessions
        self._closed = True
        self.messages = self.messages[:1]

    def __enter__(self) -> OllamaSession:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


def send_message(
    prompt: str,
    *,
    model: str | None = None,
    thinking: str | None = None,
    timeout: float = 60.0,
    dry_run: bool = False,
    system_prompt: str | None = None,
    enforce_min_timeout: bool = True,
) -> str | dict[str, Any]:
    """Send one prompt to a local Ollama model and return the reply text."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("prompt must not be empty")
    if timeout <= 0:
        raise ValueError("timeout must be positive")
    if dry_run:
        return {"server": base_url(), "model": model, "thinking": thinking, "prompt": prompt,
                "timeout": _effective_timeout(timeout) if enforce_min_timeout else float(timeout)}
    session = OllamaSession(
        model=model,
        thinking=thinking,
        timeout=timeout,
        system_prompt=system_prompt,
        enforce_min_timeout=enforce_min_timeout,
    )
    try:
        return session.ask(prompt)
    finally:
        session.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Send a prompt to a local Ollama model, or list installed models.")
    parser.add_argument("--prompt", help="Prompt text, or '-' to read from stdin.")
    parser.add_argument("--model", default=None, help="Installed Ollama model, e.g. qwen3.5:9b-q4_K_M.")
    parser.add_argument("--thinking", default=None, help="none, low, medium or high (thinking models only).")
    parser.add_argument("--timeout", type=float, default=60.0, help="Timeout in seconds.")
    parser.add_argument("--list", action="store_true", help="List installed chat models and exit.")
    parser.add_argument("--dry-run", action="store_true", help="Print request details without running.")
    args = parser.parse_args(argv)
    try:
        if args.list:
            print(json.dumps(list_models(), indent=2, ensure_ascii=False))
            return 0
        if not args.prompt:
            parser.error("--prompt is required unless --list is given")
        prompt = sys.stdin.read() if args.prompt == "-" else args.prompt
        out = send_message(prompt, model=args.model, thinking=args.thinking, timeout=args.timeout, dry_run=args.dry_run)
    except Exception as exc:  # noqa: BLE001
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(out, indent=2, ensure_ascii=False) if isinstance(out, dict) else out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
