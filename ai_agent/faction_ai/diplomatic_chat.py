"""Campaign-message mailbox & interactive player console. Messages carry text only and never issue game orders."""

from __future__ import annotations

import argparse
import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from . import config


def send(
    folder: Path, sender: str, recipient: str, text: str, *, turn: int | None = None, live: bool = False,
) -> dict[str, Any]:
    text = text.strip()
    if not sender or not recipient or sender == recipient or not text:
        raise ValueError("A message needs distinct factions and nonempty text")
    destination = folder / "read" if live else folder
    destination.mkdir(parents=True, exist_ok=True)
    name = f"{time.time_ns()}-{uuid.uuid4().hex}"
    message: dict[str, Any] = {"sender": sender, "recipient": recipient, "text": text, "turn": turn}
    if live:
        message["live"] = True
    temporary = destination / f"{name}.tmp"
    temporary.write_text(json.dumps(message, ensure_ascii=False), encoding="utf-8")
    temporary.replace(destination / f"{name}.json")
    return message


def _read_messages(paths: list[Path]) -> list[tuple[Path, dict[str, Any]]]:
    found = []
    for path in sorted(paths, key=lambda item: item.name):
        try:
            message = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(message, dict) and isinstance(message.get("text"), str):
            found.append((path, message))
    return found


def messages(folder: Path, recipient: str, *, include_read: bool = False) -> list[tuple[Path, dict[str, Any]]]:
    paths = list(folder.glob("*.json"))
    if include_read:
        paths.extend((folder / "read").glob("*.json"))
    return [(path, message) for path, message in _read_messages(paths) if message.get("recipient") == recipient]


def court_history(
    folder: Path,
    faction: str,
    since_turn: int,
    *,
    until_turn: int | None = None,
) -> list[dict[str, Any]]:
    return [
        message for _, message in _read_messages(list((folder / "read").glob("*.json")))
        if message.get("live") is True and faction in (message.get("sender"), message.get("recipient"))
        and isinstance(message.get("turn"), int) and not isinstance(message.get("turn"), bool)
        and message["turn"] >= since_turn
        and (until_turn is None or message["turn"] <= until_turn)
    ]


def thread(
    folder: Path,
    faction_a: str,
    faction_b: str,
    *,
    since_turn: int | None = None,
    until_turn: int | None = None,
    include_unread: bool = True,
) -> list[dict[str, Any]]:
    """Return ordered messages exchanged between `faction_a` and `faction_b`."""
    pair = {faction_a, faction_b}
    paths = list((folder / "read").glob("*.json"))
    if include_unread:
        paths.extend(folder.glob("*.json"))
    result: list[dict[str, Any]] = []
    for _, message in _read_messages(paths):
        if {message.get("sender"), message.get("recipient")} != pair:
            continue
        msg_turn = message.get("turn")
        if isinstance(msg_turn, int) and not isinstance(msg_turn, bool):
            if since_turn is not None and msg_turn < since_turn:
                continue
            if until_turn is not None and msg_turn > until_turn:
                continue
        result.append(message)
    return result


def mark_read(
    folder: Path,
    inbox: list[tuple[Path, dict[str, Any]]],
    *,
    turn: int | None = None,
) -> None:
    archive = folder / "read"
    archive.mkdir(parents=True, exist_ok=True)
    for path, message in inbox:
        if turn is not None and message.get("turn") is None:
            updated = {**message, "turn": turn}
            tmp = archive / f"{path.stem}.tmp"
            tmp.write_text(json.dumps(updated, ensure_ascii=False), encoding="utf-8")
            tmp.replace(archive / path.name)
            try:
                path.unlink()
            except FileNotFoundError:
                pass
        else:
            try:
                path.replace(archive / path.name)
            except FileNotFoundError:
                pass


def max_recorded_turn(folder: Path) -> int:
    """Return the highest integer turn found in mailbox messages, or 0 if none."""
    if not folder.is_dir():
        return 0
    highest = 0
    candidates = list(folder.glob("*.json"))
    read_dir = folder / "read"
    if read_dir.is_dir():
        candidates.extend(read_dir.glob("*.json"))
    for path in candidates:
        try:
            message = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(message, dict):
            msg_turn = message.get("turn")
            if isinstance(msg_turn, int) and not isinstance(msg_turn, bool) and msg_turn > highest:
                highest = msg_turn
    return highest


def prune_future_turns(folder: Path, reloaded_turn: int) -> int:
    """Remove mailbox messages from turns >= `reloaded_turn` after a save reload."""
    if not folder.is_dir():
        return 0
    removed = 0
    candidates = list(folder.glob("*.json"))
    read_dir = folder / "read"
    if read_dir.is_dir():
        candidates.extend(read_dir.glob("*.json"))
    for path in candidates:
        try:
            message = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(message, dict):
            msg_turn = message.get("turn")
            if isinstance(msg_turn, int) and not isinstance(msg_turn, bool) and msg_turn >= reloaded_turn:
                try:
                    path.unlink()
                    removed += 1
                except OSError:
                    pass
    return removed


def _known_courts(folder: Path, player: str, courts: list[str] | None = None) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()

    def _add(fkey: str) -> None:
        if fkey and fkey != player and fkey not in seen:
            seen.add(fkey)
            ordered.append(fkey)

    for c in courts or [config.FACTION_KEY, *config.FACTION_PROMPTS.keys()]:
        _add(c)
    for path in list(folder.glob("*.json")) + list((folder / "read").glob("*.json")):
        try:
            msg = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(msg, dict):
            continue
        for key in (msg.get("sender"), msg.get("recipient")):
            if isinstance(key, str):
                _add(key)
    return ordered


def _resolve_court_name(token: str, courts: list[str]) -> str | None:
    tok = token.strip().lower()
    if not tok:
        return None
    if tok.isdigit():
        idx = int(tok) - 1
        if 0 <= idx < len(courts):
            return courts[idx]
    for c in courts:
        if c.lower() == tok:
            return c
    matches = [c for c in courts if tok in c.lower()]
    if len(matches) == 1:
        return matches[0]
    return None


def _format_msg(message: dict[str, Any]) -> str:
    turn_label = f"T{message['turn']}" if message.get("turn") is not None else "Live"
    return f"[{turn_label}] {message.get('sender')} -> {message.get('recipient')}: {message.get('text')}"


def run_interactive_console(
    folder: Path,
    *,
    player: str = config.PLAYER_FACTION_KEY,
    courts: list[str] | None = None,
    poll_interval_s: float = 0.35,
) -> None:
    """Run an interactive terminal diplomatic chat console."""
    folder.mkdir(parents=True, exist_ok=True)
    court_list = _known_courts(folder, player, courts)
    if not court_list:
        court_list = [config.FACTION_KEY]
    target = court_list[0]
    stop_event = threading.Event()
    io_lock = threading.Lock()

    def _print_line(line: str, *, bell: bool = False) -> None:
        with io_lock:
            suffix = "\a" if bell else ""
            print(f"\r{line}{suffix}", flush=True)

    def _show_courts() -> None:
        items = "  ".join(f"[{idx}] {key}" for idx, key in enumerate(court_list, 1))
        _print_line(f"Courts: {items}")

    def _show_history(court: str) -> None:
        msgs = thread(folder, player, court, include_unread=True)
        if not msgs:
            _print_line(f"(No messages yet with {court}.)")
            return
        for msg in msgs[-20:]:
            _print_line(_format_msg(msg))

    print(f"=== Diplomatic Console ({player}) ===", flush=True)
    print(f"Mailbox: {folder}", flush=True)
    _show_courts()
    print("Commands: /1 /2 /to <court>, @<court> <msg>, /history, /courts, /quit", flush=True)
    existing_unread = messages(folder, player, include_read=False)
    for _, msg in existing_unread:
        _print_line(_format_msg(msg))
    if existing_unread:
        mark_read(folder, existing_unread)

    def _poll_incoming() -> None:
        while not stop_event.is_set():
            try:
                inbox = messages(folder, player, include_read=False)
                if inbox:
                    for _, msg in inbox:
                        sender = str(msg.get("sender") or "")
                        if sender and sender not in court_list and sender != player:
                            court_list.append(sender)
                        _print_line(_format_msg(msg), bell=True)
                    mark_read(folder, inbox)
                    with io_lock:
                        print(f"[to {target}] > ", end="", flush=True)
            except Exception as exc:  # noqa: BLE001
                _print_line(f"[chat warning] {exc}")
            stop_event.wait(poll_interval_s)

    poller = threading.Thread(target=_poll_incoming, daemon=True)
    poller.start()
    try:
        while not stop_event.is_set():
            with io_lock:
                prompt_text = f"[to {target}] > "
            try:
                raw = input(prompt_text)
            except (EOFError, KeyboardInterrupt):
                break
            line = raw.strip()
            if not line:
                continue
            if line in ("/quit", "/exit", "/q"):
                break
            if line == "/courts":
                court_list = _known_courts(folder, player, court_list)
                _show_courts()
                continue
            if line == "/history":
                _show_history(target)
                continue
            if line == "/help":
                _print_line("Commands: /1 /2 /to <court>, @<court> <msg>, /history, /courts, /quit")
                continue
            if line.startswith("/to ") or (line.startswith("/") and line[1:].isdigit()):
                token = line[4:] if line.startswith("/to ") else line[1:]
                resolved = _resolve_court_name(token, court_list)
                if resolved:
                    target = resolved
                    _print_line(f"Active court -> {target}")
                else:
                    _print_line(f"Unknown court: {token}")
                    _show_courts()
                continue

            recipient = target
            body = line
            if line.startswith("@"):
                parts = line[1:].split(None, 1)
                if len(parts) == 2:
                    resolved = _resolve_court_name(parts[0], court_list)
                    if resolved:
                        recipient, body = resolved, parts[1].strip()
                    else:
                        _print_line(f"Unknown court: {parts[0]}")
                        _show_courts()
                        continue
            sent = send(folder, player, recipient, body)
            _print_line(f"{_format_msg(sent)}  (waiting for court reply...)")
    finally:
        stop_event.set()
        poller.join(timeout=1.0)


def main() -> None:
    parser = argparse.ArgumentParser(description="Read or send campaign diplomacy messages.")
    parser.add_argument("folder", type=Path, help="Same directory as watch_turns --chat-dir")
    parser.add_argument("--player", default=config.PLAYER_FACTION_KEY)
    parser.add_argument("--to")
    parser.add_argument("--text")
    parser.add_argument("--interactive", "-i", action="store_true", help="Open an interactive live chat console.")
    parser.add_argument("--court", action="append", default=[], help="Additional watched court key for interactive mode.")
    args = parser.parse_args()
    if bool(args.to) != bool(args.text):
        parser.error("--to and --text are used together")
    if args.interactive:
        run_interactive_console(args.folder, player=args.player, courts=args.court or None)
    elif args.to:
        send(args.folder, args.player, args.to, args.text)
    else:
        for _, message in messages(args.folder, args.player, include_read=True):
            print(f"{message['sender']} (turn {message.get('turn') or '?'}): {message['text']}")


if __name__ == "__main__":
    main()
