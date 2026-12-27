"""Discover which models and thinking levels each installed AI provider really offers.

Nothing here is a hand-maintained model list. Each provider is asked directly:

* codex  - `codex app-server` JSON-RPC `model/list` (models + supported reasoning efforts).
* agy    - `agy models` for model names; thinking levels from `agy --help` (`--effort`).
* claude - Claude Code has no model-list command, so models are the aliases its own
           `--help` names plus Claude Code's always-available aliases (sonnet, opus,
           haiku), which resolve to the newest model of that family. Thinking levels
           come from `claude --help` (`--effort`).
* ollama - the running Ollama app's `/api/tags` (installed models) and `/api/show`
           (capabilities). Embedding-only models are skipped; thinking levels are offered
           only for models with the "thinking" capability.
* player2 - the running Player2 app's `/v1/catalog/models?kind=llm`: models this player may
           suggest (patron-only ones only for patrons). "CLI default" = the app's own choice.

None of these discovery steps sends a prompt or uses model quota.
Results are cached in JSON so the launcher opens instantly and still works offline.
"""

from __future__ import annotations

import json
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from ai_agent.agy_agent import client as agy_client
from ai_agent.claude_agent import client as claude_client
from ai_agent.codex_agent import client as codex_client
from ai_agent.ollama_agent import client as ollama_client
from ai_agent.player2_agent import client as player2_client

AGENTS = ("agy", "codex", "claude", "ollama", "player2")
# Ollama's `think` field: false, or a level (verified with qwen3.5 on Ollama 0.35.1).
OLLAMA_THINKING_LEVELS = ("none", "low", "medium", "high")
# Only used to recognise effort words when reading `--help` text, never as the offered list.
_EFFORT_WORDS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
_EFFORT_SUFFIX = re.compile(r"-(minimal|low|medium|high|xhigh|max)$")
_MODEL_TOKEN = re.compile(r"^[a-z0-9][a-z0-9._:/\[\]-]*$")
# Claude Code's documented family aliases; each always resolves to the newest model of that family.
CLAUDE_ALIASES = ("sonnet", "opus", "haiku")


def _model(model: str, *, efforts: list[str], default_effort: str | None = None,
           label: str | None = None, is_default: bool = False) -> dict[str, Any]:
    return {
        "model": model,
        "label": label or model,
        "efforts": list(dict.fromkeys(e for e in efforts if e)),
        "default_effort": default_effort,
        "is_default": bool(is_default),
    }


def efforts_from_help(help_text: str, flag: str = "--effort") -> list[str]:
    """Read the allowed values of a flag such as `--effort` from CLI help text."""
    lines = (help_text or "").splitlines()
    for idx, line in enumerate(lines):
        if re.search(rf"(?<![\w-]){re.escape(flag)}(?![\w-])", line):
            chunk = " ".join(lines[idx:idx + 3]).lower()
            found = [w for w in re.findall(r"[a-z]+", chunk) if w in _EFFORT_WORDS]
            return list(dict.fromkeys(found))
    return []


# ----------------------------------------------------------------------------- codex
def parse_codex_models(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    models: list[dict[str, Any]] = []
    for entry in entries:
        if entry.get("hidden") is True:
            continue
        name = next((entry[k] for k in ("model", "id", "slug", "name")
                     if isinstance(entry.get(k), str) and entry[k].strip()), None)
        if not name:
            continue
        efforts: list[str] = []
        for item in entry.get("supportedReasoningEfforts") or entry.get("reasoningEfforts") or []:
            if isinstance(item, str):
                efforts.append(item)
            elif isinstance(item, dict):
                val = next((item[k] for k in ("reasoningEffort", "effort", "value", "id")
                            if isinstance(item.get(k), str)), None)
                if val:
                    efforts.append(val)
        default = entry.get("defaultReasoningEffort") or entry.get("default_reasoning_effort")
        label = entry.get("displayName") if isinstance(entry.get("displayName"), str) else None
        models.append(_model(name.strip(), efforts=efforts, default_effort=default if isinstance(default, str) else None,
                             label=label, is_default=bool(entry.get("isDefault"))))
    return models


def discover_codex(timeout: float = 30.0) -> list[dict[str, Any]]:
    session = codex_client.CodexAppServerSession(timeout=timeout)
    try:
        return parse_codex_models(session.list_models())
    finally:
        session.close(kill=True)


# ----------------------------------------------------------------------------- agy
def parse_agy_models(stdout: str) -> list[dict[str, Any]]:
    """Parse `agy models` output: JSON (list/dict) or one model per line with optional markers."""
    raw = (stdout or "").strip()
    rows: list[tuple[str, bool, str | None]] = []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        data = None
    if isinstance(data, dict):
        data = next((data[k] for k in ("models", "data", "items") if isinstance(data.get(k), list)), None)
    if isinstance(data, list):
        for item in data:
            if isinstance(item, str):
                rows.append((item, False, None))
            elif isinstance(item, dict):
                name = next((item[k] for k in ("id", "model", "name", "slug") if isinstance(item.get(k), str)), None)
                if name:
                    label = item.get("displayName") or item.get("display_name")
                    rows.append((name, bool(item.get("default") or item.get("isDefault")),
                                 label if isinstance(label, str) else None))
    else:
        for line in raw.splitlines():
            text = line.strip()
            if not text:
                continue
            is_default = "default" in text.lower() or text.startswith(("*", ">", "●", "✓"))
            text = text.lstrip("*>-•●✓ \t")
            token = re.split(r"[\s|,(]+", text, maxsplit=1)[0].strip()
            if _MODEL_TOKEN.match(token) and re.search(r"[a-z]", token) and re.search(r"[\d-]", token):
                rows.append((token, is_default, None))
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for name, is_default, label in rows:
        if name in seen:
            continue
        seen.add(name)
        out.append({"model": name, "is_default": is_default, "label": label})
    return out


def discover_agy(timeout: float = 30.0) -> list[dict[str, Any]]:
    exe = agy_client.find_agy()
    res = _run([exe, "models"], timeout)
    if res.returncode != 0:
        raise RuntimeError(f"`agy models` failed (exit {res.returncode}): {(res.stderr or res.stdout or '').strip()[-300:]}")
    help_efforts = efforts_from_help(_run([exe, "--help"], timeout).stdout or "")
    models = []
    for row in parse_agy_models(res.stdout):
        suffix = _EFFORT_SUFFIX.search(row["model"])
        # agy bakes the thinking level into names like gemini-x-flash-low; offer only that level for them.
        efforts = [suffix.group(1)] if suffix else help_efforts
        models.append(_model(row["model"], efforts=efforts, default_effort=suffix.group(1) if suffix else None,
                             label=row["label"], is_default=row["is_default"]))
    if not models:
        raise RuntimeError(f"`agy models` listed no models: {(res.stdout or '').strip()[:300]}")
    return models


# ----------------------------------------------------------------------------- claude
def claude_aliases_from_help(help_text: str) -> list[str]:
    for line in (help_text or "").splitlines():
        if re.search(r"(?<![\w-])--model(?![\w-])", line):
            quoted = re.findall(r"['\"`]([a-z][a-z0-9\[\]-]*)['\"`]", line)
            return [q for q in quoted if not re.search(r"\d", q)]
    return []


def discover_claude(timeout: float = 30.0) -> list[dict[str, Any]]:
    exe = claude_client.find_claude()
    help_text = claude_client.cli_help(exe)
    if not help_text.strip():
        raise RuntimeError("`claude --help` returned nothing; is Claude Code installed and working?")
    efforts = efforts_from_help(help_text)
    if not efforts:
        # Older CLIs without --effort: the client maps these to MAX_THINKING_TOKENS.
        efforts = ["low", "medium", "high"]
    aliases = list(dict.fromkeys([*claude_aliases_from_help(help_text), *CLAUDE_ALIASES]))
    return [_model(a, efforts=efforts, label=f"{a} (newest {a})") for a in aliases]


# ----------------------------------------------------------------------------- ollama
def discover_ollama(timeout: float = 30.0) -> list[dict[str, Any]]:  # noqa: ARG001 - HTTP calls have own timeouts
    ollama_client.find_ollama()
    models = [
        _model(m["model"], efforts=list(OLLAMA_THINKING_LEVELS) if m.get("thinking") else [],
               label=m.get("label"))
        for m in ollama_client.list_models()
    ]
    if not models:
        raise RuntimeError("Ollama is running but has no chat models installed. Run `ollama pull <model>` first.")
    return models


# ----------------------------------------------------------------------------- player2
def discover_player2(timeout: float = 30.0) -> list[dict[str, Any]]:  # noqa: ARG001 - HTTP calls have own timeouts
    player2_client.health()
    patron = bool(player2_client.joules().get("patron_tier"))
    return [_model(m["model"], efforts=[], label=m.get("label")) for m in player2_client.list_models(patron=patron)]


from ai_agent.proc_utils import run_with_tree_timeout

_ORIG_SUBPROCESS_RUN = subprocess.run


# ----------------------------------------------------------------------------- shared
def _run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return run_with_tree_timeout(cmd, timeout=timeout, orig_run=_ORIG_SUBPROCESS_RUN)


DISCOVERERS: dict[str, Callable[[float], list[dict[str, Any]]]] = {
    "agy": discover_agy,
    "codex": discover_codex,
    "claude": discover_claude,
    "ollama": discover_ollama,
    "player2": discover_player2,
}


def discover_provider(agent: str, timeout: float = 30.0) -> dict[str, Any]:
    try:
        models = DISCOVERERS[agent](timeout)
        return {"ok": True, "error": None, "models": models, "checked_at": time.time()}
    except Exception as exc:  # noqa: BLE001 - a missing CLI must not break the launcher
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:500], "models": [], "checked_at": time.time()}


def _clear_cli_probe_caches() -> None:
    for fn in (
        getattr(agy_client, "cli_help", None),
        getattr(claude_client, "cli_help", None),
        getattr(codex_client, "cli_features", None),
        getattr(codex_client, "lean_model_catalog", None),
    ):
        clear = getattr(fn, "cache_clear", None)
        if callable(clear):
            try:
                clear()
            except Exception:  # noqa: BLE001
                pass


def discover_all(agents: tuple[str, ...] = AGENTS, timeout: float = 30.0) -> dict[str, Any]:
    """Query every provider in parallel with one shared deadline. Never raises; failures are recorded per provider."""
    _clear_cli_probe_caches()
    results: dict[str, Any] = {}
    threads = [threading.Thread(target=lambda a=a: results.__setitem__(a, discover_provider(a, timeout)), daemon=True)
               for a in agents]
    for t in threads:
        t.start()
    deadline = time.monotonic() + float(timeout) + 15.0
    for t in threads:
        t.join(max(0.0, deadline - time.monotonic()))
    return {"updated": time.time(), "providers": {a: results.get(a) or {"ok": False, "error": "timed out", "models": []}
                                                  for a in agents}}


# Mid-size model families per provider, best match first. The CLIs do not report a model's size, so
# this is the one hand-kept list here; version numbers are not part of it. Later names are used only
# when an account does not offer the earlier ones. Checked December 2026:
# codex Luna < Terra < Sol < Astra, agy Hydrogen < Neon < Carbon, claude Haiku < Sonnet < Opus.
# Helium comes first for agy because the live tests ran on it.
MEDIUM_FAMILIES: dict[str, tuple[str, ...]] = {
    "agy": ("helium", "neon", "hydrogen", "flash"),
    "codex": ("terra", "sol", "luna"),
    "claude": ("sonnet", "opus", "haiku"),
}


def _version(name: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", name))


def _parameter_count(model: dict[str, Any]) -> float:
    found = re.search(r"(\d+(?:\.\d+)?)\s*([bm])\b", f"{model.get('label') or ''} {model['model']}".lower())
    return float(found.group(1)) * (0.001 if found.group(2) == "m" else 1.0) if found else 0.0


def newest_medium(catalog: dict[str, Any], agent: str) -> tuple[str | None, str | None]:
    """Return (model, thinking): the newest mid-size model this account offers, on low thinking.

    Unknown families fall back to the provider's own default model (None = let the CLI choose).
    Ollama gets the middle one of the installed models without thinking: on qwen3.5:9b even low
    thinking took 111 s for a turn that took 10 s without it.
    """
    models = models_for(catalog, agent)
    if agent == "ollama":
        ranked = sorted(models, key=_parameter_count)
        return (ranked[(len(ranked) - 1) // 2]["model"] if ranked else None), "none"
    if agent == "player2":
        return None, None
    for family in MEDIUM_FAMILIES.get(agent, ()):
        members = [
            m for m in models
            if family in (words := re.split(r"[-_. ]", m["model"].lower())) and "orchestrator" not in words
        ]
        if members:
            newest = max(_version(m["model"]) for m in members)
            latest = [m for m in members if _version(m["model"]) == newest]
            best = next(
                (m for m in latest if "low" in m["efforts"]),
                next((m for m in latest if "medium" in m["efforts"]), latest[0]),
            )
            effort = "low" if "low" in best["efforts"] else ("medium" if "medium" in best["efforts"] else None)
            return best["model"], effort
    default = next((m for m in models if m.get("is_default")), None)
    if not default:
        return None, "low"
    effort = "low" if "low" in default["efforts"] else ("medium" if "medium" in default["efforts"] else None)
    return default["model"], effort


def merge_catalog(old: dict[str, Any] | None, new: dict[str, Any]) -> dict[str, Any]:
    """Keep the last good model list for providers that failed this time (e.g. offline)."""
    merged = {"updated": new.get("updated"), "providers": {}}
    old_providers = (old or {}).get("providers") or {}
    for agent, info in (new.get("providers") or {}).items():
        prev = old_providers.get(agent) or {}
        if not info.get("ok") and prev.get("models"):
            info = {**prev, "ok": False, "error": info.get("error"), "stale": True}
        merged["providers"][agent] = info
    return merged


def load_cache(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_cache(path: Path, catalog: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(catalog, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def models_for(catalog: dict[str, Any], agent: str) -> list[dict[str, Any]]:
    return list(((catalog.get("providers") or {}).get(agent) or {}).get("models") or [])


def efforts_for(catalog: dict[str, Any], agent: str, model: str | None) -> list[str]:
    """Thinking levels for one model; with no model, every level any of that provider's models offers."""
    models = models_for(catalog, agent)
    if model:
        for m in models:
            if m.get("model") == model:
                return list(m.get("efforts") or [])
        return []
    return list(dict.fromkeys(e for m in models for e in (m.get("efforts") or [])))


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="List the models and thinking levels each AI CLI offers.")
    parser.add_argument("--agent", choices=AGENTS, action="append", help="Only check this provider (repeatable).")
    parser.add_argument("--timeout", type=float, default=30.0)
    args = parser.parse_args(argv)
    print(json.dumps(discover_all(tuple(args.agent or AGENTS), args.timeout), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
