"""Ask the game whether armies have finished moving, instead of always pausing for a fixed time.

Measured on 26 December 2026: marches, stances and attacks were finished within 0.33 s, while the fixed pauses
take 0.85-3.5 s. An army can still stand at its old place in the first reads, so two equal reads prove nothing:
every army must first have left its old place. In any doubt the caller gets the full fixed pause.
"""

from __future__ import annotations

import time
from typing import Any, Callable

import app_paths

app_paths.ensure_runtime_sys_paths()

import write as sw_write  # noqa: E402
from . import config

QUIET_S = 0.2  # nothing may change for this long
MIN_QUIET_READS = 4
READ_GAP_S = 0.03
OPEN_BATTLE_LIMIT_S = 10.0  # an attack sent while a battle is open is lost, and the game still answers ok

_MOVE_ACTIONS = ("move_to", "join_garrison", "attack")
_MOVE_ORDERS = ("move_army", "attack_army", "attack_settlement")
_WAR_ORDERS = ("declare_war", "offer_peace")

Characters = dict[int, dict[str, Any]]


def expected_changes(
    orders: list[dict[str, Any]], acks: list[dict[str, Any]], *, player_key: str | None, player_involved: bool = False,
) -> dict[str, Any] | None:
    """What must be visible before the armies count as finished; None when only the fixed pause is safe."""
    if not config.SETTLE_CHECKS:
        return None
    if any(o.get("is_human_target") for o in orders):
        return None
    if any(o.get("type") in _WAR_ORDERS and (player_key is None or player_involved
                                             or o.get("target_faction_key") in (None, player_key)) for o in orders):
        return None  # a war or peace that touches the player can open a window later
    attacks = [o for o in orders if o.get("type") in ("attack_army", "attack_settlement")]
    if attacks and (player_key is None or player_involved or any(o.get("target_owner") in (None, player_key) for o in attacks)):
        return None  # a battle panel for the player may open later

    left = starting_places(acks, {o.get("cqi") for o in orders if o.get("type") in _MOVE_ORDERS})
    stances = {o.get("cqi"): o.get("stance_key") for o in orders if o.get("type") == "set_stance"}
    if left is None or None in stances.values() or not (left or stances):
        return None
    targets = {o["target_cqi"] for o in attacks if isinstance(o.get("target_cqi"), int)}
    return {"left": left, "stances": stances, "watch": sorted({*left, *stances, *targets})}


def player_has_ties(factions: list[dict[str, Any]], player_key: str | None, orders: list[dict[str, Any]]) -> bool:
    """Whether the player is at war, allied or in a vassal bond with a faction that these orders declare war on or offer peace."""
    targets = {o.get("target_faction_key") for o in orders if o.get("type") in _WAR_ORDERS}
    known = {f.get("key"): f for f in factions}
    if not targets:
        return False
    if player_key not in known or not targets <= set(known):
        return True  # unknown counts as tied
    return any(
        other in (known[key].get(tie) or []) for target in targets for key, other in ((player_key, target), (target, player_key))
        for tie in ("at_war_with", "allied_with", "defensive_allies_with", "military_allies_with", "vassals", "vassal_of")
    )


def starting_places(acks: list[dict[str, Any]], cqis: set[Any]) -> dict[int, tuple[Any, Any]] | None:
    """Where each army stood right before its one march or attack; None if that is unknown for any of them."""
    sent: dict[int, list[dict[str, Any]]] = {}
    for ack in acks:
        for action in ack.get("actions") or []:
            character = (action.get("before") or {}).get("character") or {}
            if action.get("type") in _MOVE_ACTIONS and character.get("cqi") in cqis:
                sent.setdefault(character["cqi"], []).append(action)
    places = {}
    for cqi in cqis:
        actions = sent.get(cqi) or []
        if len(actions) != 1 or actions[0].get("ok") is not True:
            return None  # not sent, refused, or a march in several legs
        start = actions[0]["before"]["character"]
        if start.get("x") is None or start.get("y") is None:
            return None
        places[cqi] = (start["x"], start["y"])
    return places


def siege_cannot_start(
    acks: list[dict[str, Any]], cqis: set[Any], limit_s: float, *, sleep_fn: Callable[[float], None], **paths: Any,
) -> bool:
    """Pause until a siege may have started, but not when every attacker already stands inside a city or is gone."""
    left = starting_places(acks, cqis) if config.SETTLE_CHECKS and cqis else None
    return wait_until_settled(
        {"left": left, "stances": {}, "watch": sorted(left)} if left else None, limit_s, sleep_fn=sleep_fn,
        read=lambda watch: read_characters(watch, **paths),
        accept=lambda now: all(c.get("exists") is False or c.get("in_settlement") is True for c in now.values()),
    )


def attack_started(
    acks: list[dict[str, Any]],
    limit_s: float,
    *,
    read: Callable[[list[int]], tuple[Characters, bool]] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    **paths: Any,
) -> bool:
    """Pause between consecutive attack batches until the previous attacker has left its tile and no battle is open."""
    if not config.SETTLE_CHECKS or limit_s <= 0:
        if limit_s > 0:
            sleep_fn(limit_s)
        return False
    prev_cqi: int | None = None
    prev_xy: tuple[Any, Any] | None = None
    for ack in reversed(acks):
        for action in reversed(ack.get("actions") or []):
            if action.get("type") == "attack" and action.get("ok") is True:
                ch = (action.get("before") or {}).get("character") or {}
                if isinstance(ch.get("cqi"), int) and ch.get("x") is not None and ch.get("y") is not None:
                    prev_cqi, prev_xy = ch["cqi"], (ch["x"], ch["y"])
                    break
        if prev_cqi is not None:
            break
    if prev_cqi is None or prev_xy is None:
        sleep_fn(limit_s)
        return False
    deadline = clock() + limit_s
    reader = read or (lambda watch: read_characters(watch, timeout_s=min(3.0, max(0.3, deadline - clock())), **paths))
    battle_open = False
    while clock() < deadline:
        try:
            chars, pending = reader([prev_cqi])
        except (OSError, RuntimeError, TimeoutError, ValueError, KeyError):
            break
        ch = chars.get(prev_cqi) or {}
        if pending:
            if not battle_open:
                battle_open, deadline = True, clock() + OPEN_BATTLE_LIMIT_S
        elif battle_open or ch.get("exists") is False or (ch.get("x"), ch.get("y")) != prev_xy:
            return True
        if (rest := deadline - clock()) > 0:
            sleep_fn(min(READ_GAP_S, rest))
    if (rest := deadline - clock()) > 0:
        sleep_fn(rest)
    return False


def read_characters(cqis: list[int], *, timeout_s: float = 3.0, **paths: Any) -> tuple[Characters, bool]:
    """Current character facts and whether a battle is pending."""
    command = sw_write.build_command(
        [{"type": "inspect", "character_cqi": cqi} for cqi in cqis], turn_phase="immediate", lite_snap=True, skip_before=True,
    )
    sw_write.write_command(command, paths.get("command_path", sw_write.DEFAULT_COMMAND_PATH))
    receipt = sw_write.wait_for_result(
        command["command_id"], paths.get("result_path", sw_write.DEFAULT_RESULT_PATH), timeout_s=timeout_s,
    )
    found = {}
    for action in receipt.get("actions") or []:
        character = (action.get("return_value") or {}).get("character") or (action.get("after") or {}).get("character") or {}
        if isinstance(character.get("cqi"), int):
            found[character["cqi"]] = character
    after = receipt.get("after") or {}
    if set(found) != set(cqis) or not isinstance(after.get("pending_battle"), dict):
        raise ValueError("incomplete character read")
    return found, after["pending_battle"].get("is_active") is not False


def _finished(expected: dict[str, Any], now: Characters) -> bool:
    for cqi, start in expected["left"].items():
        character = now[cqi]
        if character.get("exists") is not False and (character.get("x"), character.get("y")) == start:
            return False
    return all(now[cqi].get("exists") is False or now[cqi].get("stance") == stance
               for cqi, stance in expected["stances"].items())


def wait_until_settled(
    expected: dict[str, Any] | None,
    limit_s: float,
    *,
    read: Callable[[list[int]], tuple[Characters, bool]] = read_characters,
    accept: Callable[[Characters], bool] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> bool:
    """Return True as soon as everything expected happened and stayed quiet; otherwise pause for `limit_s`."""
    deadline = clock() + limit_s
    last: tuple[Characters, bool] | None = None
    quiet_since, reads = 0.0, 0
    while expected is not None and clock() < deadline:
        try:
            if read is read_characters:
                seen = read_characters(expected["watch"], timeout_s=min(3.0, max(0.3, deadline - clock())))
            else:
                seen = read(expected["watch"])
        except (OSError, RuntimeError, TimeoutError, ValueError, KeyError):
            break
        now = clock()
        if seen != last:
            last, quiet_since, reads = seen, now, 1
        else:
            reads += 1
        characters, battle = seen
        if (not battle and reads >= MIN_QUIET_READS and now - quiet_since >= QUIET_S
                and _finished(expected, characters) and (accept is None or accept(characters))):
            return True
        sleep_fn(READ_GAP_S)
    remaining = deadline - clock()
    if remaining > 0:
        sleep_fn(remaining)
    return False
