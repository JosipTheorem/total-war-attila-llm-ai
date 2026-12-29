"""One-click environment & AI provider diagnostics (inspired by `hyperframes doctor`).

Checks all 5 supported AI providers (Antigravity, Codex, Claude Code, Ollama, Player2)
without sending prompts or spending model quota, and optionally enriches the launcher's
game/bridge preflight checks with plain-language diagnoses and copyable fix commands.

CLI usage:
    python -m ai_agent.doctor
    python -m ai_agent.doctor --json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import threading
import time
from typing import Any

from ai_agent import model_catalog, usage_limits
from ai_agent.agy_agent import client as agy_client
from ai_agent.claude_agent import client as claude_client
from ai_agent.codex_agent import client as codex_client
from ai_agent.ollama_agent import client as ollama_client
from ai_agent.player2_agent import client as player2_client

AGENTS = model_catalog.AGENTS

PROVIDER_META: dict[str, dict[str, str]] = {
    "agy": {
        "name": "Antigravity (Gemini)",
        "subtitle": "Google subscription CLI",
    },
    "codex": {
        "name": "Codex (ChatGPT)",
        "subtitle": "OpenAI subscription CLI",
    },
    "claude": {
        "name": "Claude Code (Claude)",
        "subtitle": "Anthropic subscription CLI",
    },
    "ollama": {
        "name": "Ollama (Local AI)",
        "subtitle": "Free local models on your GPU",
    },
    "player2": {
        "name": "Player2",
        "subtitle": "Free app with daily credits",
    },
}

_AUTH_RE = re.compile(
    r"not (?:logged|signed) in|unauthoriz|forbidden|\b401\b|auth(?:entication)? (?:failed|required|error)|"
    r"please (?:log|sign) in|login required|expired token|credentials|no active account",
    re.IGNORECASE,
)

_BRIDGE_CHECK_LABELS = {
    "TWASE and auto-load",
    "Reader and writer campaign scripts",
    "Writer DLL",
}


def _check_item(
    *,
    item_id: str,
    group: str,
    name: str,
    status: str,
    summary: str,
    detail: str = "",
    diagnosis: str = "",
    fix: str = "",
    command: str | None = None,
    url: str | None = None,
    action: str | None = None,
    action_label: str | None = None,
    subtitle: str = "",
) -> dict[str, Any]:
    return {
        "id": item_id,
        "group": group,
        "name": name,
        "subtitle": subtitle,
        "status": status,  # "ok" | "warn" | "error"
        "summary": summary,
        "detail": detail,
        "diagnosis": diagnosis,
        "fix": fix,
        "command": command,
        "url": url,
        "action": action,
        "action_label": action_label,
    }


def _is_auth_error(text: str) -> bool:
    return bool(_AUTH_RE.search(text or ""))


def _short_err(text: str, limit: int = 240) -> str:
    cleaned = " ".join((text or "").split())
    return cleaned[:limit] + ("…" if len(cleaned) > limit else "")


def check_agy(catalog_entry: dict[str, Any] | None = None, timeout: float = 20.0) -> dict[str, Any]:
    meta = PROVIDER_META["agy"]
    try:
        exe = agy_client.find_agy()
    except FileNotFoundError:
        return _check_item(
            item_id="agy",
            group="ai",
            name=meta["name"],
            subtitle=meta["subtitle"],
            status="error",
            summary="Not installed",
            diagnosis="The Antigravity CLI (agy) was not found on PATH or standard install folders.",
            fix="Install Antigravity CLI, sign in with your Google account, then run Doctor again.",
        )

    info = catalog_entry if catalog_entry is not None else model_catalog.discover_provider("agy", timeout)
    if info.get("ok") and info.get("models"):
        count = len(info["models"])
        return _check_item(
            item_id="agy",
            group="ai",
            name=meta["name"],
            subtitle=meta["subtitle"],
            status="ok",
            summary=f"Ready · {count} model{'s' if count != 1 else ''}",
            detail=exe,
        )

    err = str(info.get("error") or "No models returned by `agy models`.")
    if usage_limits.is_usage_limit(err):
        return _check_item(
            item_id="agy",
            group="ai",
            name=meta["name"],
            subtitle=meta["subtitle"],
            status="warn",
            summary="Usage limit reached",
            detail=exe,
            diagnosis=_short_err(err),
            fix="Wait for your Antigravity quota to reset or pick another AI app.",
        )
    if _is_auth_error(err):
        return _check_item(
            item_id="agy",
            group="ai",
            name=meta["name"],
            subtitle=meta["subtitle"],
            status="warn",
            summary="Not signed in",
            detail=exe,
            diagnosis="Antigravity CLI is installed, but you are not signed in.",
            fix="Open a terminal, sign in to Antigravity, then re-run Doctor.",
            command="agy login",
        )
    return _check_item(
        item_id="agy",
        group="ai",
        name=meta["name"],
        subtitle=meta["subtitle"],
        status="error",
        summary="CLI error",
        detail=exe,
        diagnosis=_short_err(err),
        fix="Run `agy models` in a terminal to see the full error message.",
        command="agy models",
    )


def check_codex(catalog_entry: dict[str, Any] | None = None, timeout: float = 20.0) -> dict[str, Any]:
    meta = PROVIDER_META["codex"]
    try:
        exe = codex_client.find_codex()
    except FileNotFoundError:
        return _check_item(
            item_id="codex",
            group="ai",
            name=meta["name"],
            subtitle=meta["subtitle"],
            status="error",
            summary="Not installed",
            diagnosis="OpenAI Codex CLI (codex) was not found on PATH or VS Code extensions.",
            fix="Install Codex CLI (or the VS Code Codex extension), sign in with ChatGPT, then re-run Doctor.",
            command="npm install -g @openai/codex",
        )

    info = catalog_entry if catalog_entry is not None else model_catalog.discover_provider("codex", timeout)
    if info.get("ok") and info.get("models"):
        count = len(info["models"])
        return _check_item(
            item_id="codex",
            group="ai",
            name=meta["name"],
            subtitle=meta["subtitle"],
            status="ok",
            summary=f"Ready · {count} model{'s' if count != 1 else ''}",
            detail=exe,
        )

    err = str(info.get("error") or "Codex did not return any models.")
    if usage_limits.is_usage_limit(err):
        return _check_item(
            item_id="codex",
            group="ai",
            name=meta["name"],
            subtitle=meta["subtitle"],
            status="warn",
            summary="Usage limit reached",
            detail=exe,
            diagnosis=_short_err(err),
            fix="Wait for your ChatGPT/Codex quota to reset or pick another AI app.",
        )
    if _is_auth_error(err):
        return _check_item(
            item_id="codex",
            group="ai",
            name=meta["name"],
            subtitle=meta["subtitle"],
            status="warn",
            summary="Not signed in",
            detail=exe,
            diagnosis="Codex CLI is installed, but not signed in to a ChatGPT account.",
            fix="Run the login command in a terminal and sign in with your ChatGPT subscription.",
            command="codex login",
        )
    return _check_item(
        item_id="codex",
        group="ai",
        name=meta["name"],
        subtitle=meta["subtitle"],
        status="error",
        summary="CLI error",
        detail=exe,
        diagnosis=_short_err(err),
        fix="Check Codex login status in a terminal.",
        command="codex login status",
    )


def check_claude(catalog_entry: dict[str, Any] | None = None, timeout: float = 20.0) -> dict[str, Any]:
    meta = PROVIDER_META["claude"]
    try:
        exe = claude_client.find_claude()
    except FileNotFoundError:
        return _check_item(
            item_id="claude",
            group="ai",
            name=meta["name"],
            subtitle=meta["subtitle"],
            status="error",
            summary="Not installed",
            diagnosis="Claude Code CLI (claude) was not found on PATH or standard install folders.",
            fix="Install Claude Code, run `claude` once to sign in with your Claude subscription, then re-run Doctor.",
            command="irm https://claude.ai/install.ps1 | iex",
        )

    info = catalog_entry if catalog_entry is not None else model_catalog.discover_provider("claude", timeout)
    if info.get("ok") and info.get("models"):
        count = len(info["models"])
        detail = exe
        if os.environ.get("ANTHROPIC_API_KEY") and not os.environ.get("TW_CLAUDE_ALLOW_API_KEY"):
            detail = f"{exe} · ANTHROPIC_API_KEY ignored (subscription login protected)"
        return _check_item(
            item_id="claude",
            group="ai",
            name=meta["name"],
            subtitle=meta["subtitle"],
            status="ok",
            summary=f"Ready · {count} alias{'es' if count != 1 else ''}",
            detail=detail,
        )

    err = str(info.get("error") or "`claude --help` failed.")
    if _is_auth_error(err):
        return _check_item(
            item_id="claude",
            group="ai",
            name=meta["name"],
            subtitle=meta["subtitle"],
            status="warn",
            summary="Not signed in",
            detail=exe,
            diagnosis="Claude Code is installed, but not signed in.",
            fix="Run `claude` in a terminal to sign in with your Claude subscription.",
            command="claude",
        )
    return _check_item(
        item_id="claude",
        group="ai",
        name=meta["name"],
        subtitle=meta["subtitle"],
        status="error",
        summary="CLI error",
        detail=exe,
        diagnosis=_short_err(err),
        fix="Run `claude --version` in a terminal to verify your installation.",
        command="claude --version",
    )


def check_ollama(catalog_entry: dict[str, Any] | None = None, timeout: float = 20.0) -> dict[str, Any]:
    meta = PROVIDER_META["ollama"]
    try:
        server = ollama_client.find_ollama()
    except Exception as exc:  # noqa: BLE001
        has_binary = bool(shutil.which("ollama"))
        if has_binary:
            return _check_item(
                item_id="ollama",
                group="ai",
                name=meta["name"],
                subtitle=meta["subtitle"],
                status="warn",
                summary="App not running",
                detail=ollama_client.base_url(),
                diagnosis="Ollama is installed on this PC, but the Ollama app/server is not running.",
                fix="Start the Ollama desktop app (or run the command below), then re-run Doctor.",
                command="ollama serve",
            )
        return _check_item(
            item_id="ollama",
            group="ai",
            name=meta["name"],
            subtitle=meta["subtitle"],
            status="error",
            summary="Not installed",
            detail=_short_err(str(exc)),
            diagnosis="Ollama is not installed or not running locally.",
            fix="Install Ollama from ollama.com (free, runs on your GPU), start it, and download a model.",
            command="ollama pull qwen3.5:9b",
            url="https://ollama.com",
        )

    info = catalog_entry if catalog_entry is not None else model_catalog.discover_provider("ollama", timeout)
    models = info.get("models") or []
    if info.get("ok") and models:
        names = ", ".join(str(m.get("model") or "") for m in models[:3])
        if len(models) > 3:
            names += f" (+{len(models) - 3} more)"
        return _check_item(
            item_id="ollama",
            group="ai",
            name=meta["name"],
            subtitle=meta["subtitle"],
            status="ok",
            summary=f"Ready · {len(models)} model{'s' if len(models) != 1 else ''}",
            detail=f"{server} · {names}",
        )

    return _check_item(
        item_id="ollama",
        group="ai",
        name=meta["name"],
        subtitle=meta["subtitle"],
        status="warn",
        summary="No models downloaded",
        detail=server,
        diagnosis="Ollama is running, but no chat models are installed yet.",
        fix="Download a local model in a terminal (qwen3.5:9b is a good fast choice), then re-run Doctor.",
        command="ollama pull qwen3.5:9b",
    )


def check_player2(catalog_entry: dict[str, Any] | None = None, timeout: float = 20.0) -> dict[str, Any]:
    meta = PROVIDER_META["player2"]
    try:
        health_info = player2_client.health()
    except Exception as exc:  # noqa: BLE001
        return _check_item(
            item_id="player2",
            group="ai",
            name=meta["name"],
            subtitle=meta["subtitle"],
            status="warn",
            summary="App not running",
            detail=player2_client.base_url(),
            diagnosis=_short_err(str(exc)),
            fix="Install or start the Player2 desktop app from player2.game and sign in, then re-run Doctor.",
            url="https://player2.game",
        )

    version = health_info.get("client_version") or "?"
    try:
        j_info = player2_client.joules()
    except Exception as exc:  # noqa: BLE001
        err = str(exc)
        if _is_auth_error(err) or getattr(exc, "code", None) == 401:
            return _check_item(
                item_id="player2",
                group="ai",
                name=meta["name"],
                subtitle=meta["subtitle"],
                status="warn",
                summary="Not signed in",
                detail=f"Player2 {version} ({player2_client.base_url()})",
                diagnosis="The Player2 app is running, but you are not signed in.",
                fix="Open the Player2 desktop app, sign in with your account, then re-run Doctor.",
            )
        return _check_item(
            item_id="player2",
            group="ai",
            name=meta["name"],
            subtitle=meta["subtitle"],
            status="error",
            summary="App error",
            detail=f"Player2 {version}",
            diagnosis=_short_err(err),
            fix="Restart the Player2 app and re-run Doctor.",
        )

    balance = j_info.get("joules")
    tier = j_info.get("patron_tier") or "free account"
    detail = f"Player2 {version} · {tier}"
    if isinstance(balance, (int, float)) and balance <= 0:
        return _check_item(
            item_id="player2",
            group="ai",
            name=meta["name"],
            subtitle=meta["subtitle"],
            status="warn",
            summary="Out of Joules (0 credits)",
            detail=detail,
            diagnosis="Your Player2 account has 0 Joules left right now.",
            fix="Wait for Player2's daily credits to refill, top up in the app, or pick another AI app.",
        )

    balance_text = f"{int(balance)} Joules" if isinstance(balance, (int, float)) else "signed in"
    return _check_item(
        item_id="player2",
        group="ai",
        name=meta["name"],
        subtitle=meta["subtitle"],
        status="ok",
        summary=f"Ready · {balance_text}",
        detail=detail,
    )


_PROVIDER_CHECKERS = {
    "agy": check_agy,
    "codex": check_codex,
    "claude": check_claude,
    "ollama": check_ollama,
    "player2": check_player2,
}


def diagnose_preflight_checks(checks: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Convert raw launcher preflight check dicts into Doctor items with diagnosis + fixes."""
    out: list[dict[str, Any]] = []
    for idx, chk in enumerate(checks or []):
        label = str(chk.get("label") or f"Check {idx + 1}")
        ok = bool(chk.get("ok"))
        detail = str(chk.get("detail") or "")
        # Skip per-provider CLI checks here because the dedicated AI section covers all 5 providers.
        if label in ("Player2 app", "Ollama server") or label.endswith(" CLI") or label.startswith("Ollama model"):
            continue
        if ok:
            out.append(_check_item(
                item_id=f"game_{idx}",
                group="game",
                name=label,
                status="ok",
                summary="OK",
                detail=detail,
            ))
            continue

        diagnosis = detail or f"{label} did not pass."
        fix = "Review Settings / Advanced… and press Refresh."
        command: str | None = None
        action: str | None = None
        action_label: str | None = None

        if label in _BRIDGE_CHECK_LABELS:
            diagnosis = f"{label} is missing or outdated ({detail})." if detail else f"{label} is missing or outdated."
            fix = "Close Attila if it is open, then click Fix / Install Bridge (or run the command below)."
            command = "python state_writer/install.py --install --with-state-reader"
            action = "install_bridge"
            action_label = "Fix / Install Bridge"
        elif label == "Steam client":
            diagnosis = "Steam does not appear to be running."
            fix = "Start Steam, sign in and wait for your library to load, then re-run Doctor."
        elif label == "Attila and Steam App ID":
            diagnosis = "Attila.exe or steam_appid.txt was not found in the configured game folder."
            fix = "Open Settings / Advanced… and choose the folder containing Attila.exe."
        elif label == "Compatible game engine":
            diagnosis = "This version of empire.retail.dll does not match the supported Steam build of ATTILA."
            fix = "In Steam, right-click Total War: ATTILA -> Properties -> Installed Files -> Verify integrity of game files."
        elif label == "Active mod list":
            diagnosis = "used_mods.txt is empty or references missing mod packs."
            fix = "For Vanilla / no mods, click Allow Vanilla below. For mods, launch Attila once from Steam first."
            action = "enable_vanilla"
            action_label = "Allow Vanilla / Empty Mods"
        elif label == "Selected save":
            diagnosis = detail or "The selected campaign save file was not found."
            fix = "Pick an existing save in the launcher, or open Attila yourself and click Attach."
        elif label == "Attila save directory":
            diagnosis = "The configured saves folder differs from Attila's default save_games directory."
            fix = "Open Attila yourself, load your campaign, and click Attach — or reset Saves folder in Settings."

        out.append(_check_item(
            item_id=f"game_{idx}",
            group="game",
            name=label,
            status="error",
            summary="Needs attention",
            detail=detail,
            diagnosis=diagnosis,
            fix=fix,
            command=command,
            action=action,
            action_label=action_label,
        ))
    return out


def run_doctor(
    *,
    agents: tuple[str, ...] = AGENTS,
    catalog: dict[str, Any] | None = None,
    preflight_checks: list[dict[str, Any]] | None = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Run all AI provider checks in parallel and combine with optional game/bridge checks."""
    providers_map = (catalog or {}).get("providers") or {}
    results: dict[str, dict[str, Any]] = {}

    def _run_one(agent: str) -> None:
        checker = _PROVIDER_CHECKERS[agent]
        entry = providers_map.get(agent) if catalog is not None else None
        try:
            results[agent] = checker(entry, timeout)
        except Exception as exc:  # noqa: BLE001 - doctor must never crash
            meta = PROVIDER_META.get(agent, {"name": agent, "subtitle": ""})
            results[agent] = _check_item(
                item_id=agent,
                group="ai",
                name=meta["name"],
                subtitle=meta["subtitle"],
                status="error",
                summary="Check failed",
                diagnosis=_short_err(f"{type(exc).__name__}: {exc}"),
                fix="Re-run Doctor or check this tool in a terminal.",
            )

    threads = [threading.Thread(target=_run_one, args=(a,), daemon=True) for a in agents if a in _PROVIDER_CHECKERS]
    for t in threads:
        t.start()
    deadline = time.monotonic() + float(timeout) + 5.0
    for t in threads:
        t.join(max(0.0, deadline - time.monotonic()))

    ai_checks = [
        results.get(a) or _check_item(
            item_id=a,
            group="ai",
            name=PROVIDER_META[a]["name"],
            subtitle=PROVIDER_META[a]["subtitle"],
            status="error",
            summary="Timed out",
            diagnosis=f"Checking {a} did not finish within {timeout:.0f}s.",
            fix="Try running Doctor again.",
        )
        for a in agents if a in _PROVIDER_CHECKERS
    ]
    game_checks = diagnose_preflight_checks(preflight_checks)

    ready_ai = sum(1 for item in ai_checks if item["status"] == "ok")
    total_ai = len(ai_checks)
    failed_game = [item for item in game_checks if item["status"] != "ok"]
    bridge_failed = any(item.get("action") == "install_bridge" for item in failed_game)

    if ready_ai == 0:
        ok = False
        headline = "No AI app is ready yet — set up at least one provider below."
        tone = "error"
    elif failed_game:
        ok = False
        if bridge_failed:
            headline = f"{ready_ai} of {total_ai} AI apps ready · Game bridge needs installation."
            tone = "warn"
        else:
            headline = f"{ready_ai} of {total_ai} AI apps ready · {len(failed_game)} game check(s) need attention."
            tone = "warn"
    else:
        ok = True
        headline = f"All systems ready · {ready_ai} of {total_ai} AI apps available."
        tone = "good"

    return {
        "ok": ok,
        "checked_at": time.time(),
        "ready_ai_count": ready_ai,
        "total_ai_count": total_ai,
        "headline": headline,
        "headline_tone": tone,
        "ai_checks": ai_checks,
        "game_checks": game_checks,
    }


def format_report_text(report: dict[str, Any]) -> str:
    """Format a Doctor report for terminal output (HyperFrames-style checklist)."""
    icons = {"ok": "✓", "warn": "!", "error": "✕"}
    lines = ["ATTILA LLM AI doctor", report.get("headline") or "", ""]

    lines.append("AI Providers:")
    for item in report.get("ai_checks") or []:
        icon = icons.get(item["status"], "?")
        line = f"  {icon} {item['name']}: {item['summary']}"
        if item.get("detail"):
            line += f" ({item['detail']})"
        lines.append(line)
        if item["status"] != "ok":
            if item.get("diagnosis"):
                lines.append(f"      Cause: {item['diagnosis']}")
            if item.get("fix"):
                lines.append(f"      Fix:   {item['fix']}")
            if item.get("command"):
                lines.append(f"      Run:   {item['command']}")

    game_checks = report.get("game_checks") or []
    if game_checks:
        lines.append("")
        lines.append("Game & Bridge:")
        for item in game_checks:
            icon = icons.get(item["status"], "?")
            lines.append(f"  {icon} {item['name']}: {item['summary']}")
            if item["status"] != "ok":
                if item.get("diagnosis"):
                    lines.append(f"      Cause: {item['diagnosis']}")
                if item.get("fix"):
                    lines.append(f"      Fix:   {item['fix']}")
                if item.get("command"):
                    lines.append(f"      Run:   {item['command']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Diagnose AI providers and setup for ATTILA LLM AI.")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON (always exits 0).")
    parser.add_argument("--agent", choices=AGENTS, action="append", help="Only check this provider (repeatable).")
    parser.add_argument("--timeout", type=float, default=20.0)
    args = parser.parse_args(argv)

    report = run_doctor(agents=tuple(args.agent or AGENTS), timeout=args.timeout)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0
    print(format_report_text(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
