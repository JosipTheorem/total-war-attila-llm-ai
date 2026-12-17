"""Python side of the battle file bridge (see battle_script.lua).

Commands are single lines: "<id> <verb> <args...>", appended to runtime/command.txt.
Verbs: ping | speed <f> | end_phase | move <unit> <x> <z> [run] | attack <unit> <target> [run]
       | halt <unit> | withdraw <unit> | fire_at_will <unit> <0|1> | rotate <unit> <deg> | release <unit>
Unit ids are "alliance.army.unit" (1-based), as listed in battle_state.json.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

RUNTIME_DIR = Path(__file__).resolve().parent / "runtime"
VERBS = {"ping", "speed", "end_phase", "move", "attack", "halt", "withdraw", "fire_at_will", "rotate", "release"}
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.\-]+$")


def read_state(runtime_dir: Path = RUNTIME_DIR) -> dict[str, Any] | None:
    try:
        return json.loads((runtime_dir / "battle_state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_results(runtime_dir: Path = RUNTIME_DIR) -> list[dict[str, Any]]:
    out = []
    try:
        text = (runtime_dir / "results.txt").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def send(verb: str, *args: Any, runtime_dir: Path = RUNTIME_DIR, wait_s: float = 5.0) -> dict[str, Any]:
    if verb not in VERBS:
        raise ValueError(f"unknown verb {verb!r}")
    toks = [str(a) for a in args]
    for t in toks:
        if not _TOKEN_RE.fullmatch(t):
            raise ValueError(f"invalid token {t!r}")
    cmd_id = "c" + uuid.uuid4().hex[:10]
    with (runtime_dir / "command.txt").open("a", encoding="utf-8") as fh:
        fh.write(" ".join([cmd_id, verb, *toks]) + "\n")
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        for r in read_results(runtime_dir):
            if r.get("id") == cmd_id:
                return r
        time.sleep(0.25)
    return {"id": cmd_id, "ok": False, "detail": "timeout waiting for battle script"}


def units(state: dict[str, Any], alliance: int | None = None) -> list[dict[str, Any]]:
    out = []
    for a in state.get("alliances", []):
        if alliance is not None and a.get("index") != alliance:
            continue
        for army in a.get("armies", []):
            out.extend(army.get("units", []))
    return out


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2 or sys.argv[1] == "state":
        print(json.dumps(read_state(), indent=1))
    else:
        print(send(sys.argv[1], *sys.argv[2:]))
