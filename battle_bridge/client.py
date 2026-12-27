"""Python side of the battle file bridge (battle_script.lua).

Orders are lines "<id> <verb> <args>" appended to runtime/command.txt; the bridge answers in
runtime/results.txt and writes runtime/battle_state.json every ~1 s.

Unit selector <sel>: "1.1.3" (one unit), "1.1.2+1.1.3" (group, one army) or "1.1.*" (whole army);
ids are "alliance.army.unit" (1-based, alliance 1 = player side). Any alliance can be commanded:
an order takes the units away from the native AI until `release`.

Unit orders: move <sel> x z [run] | attack <sel> <target> [run] | charge <sel> <target> [run] | attack_via <id> <target> x z [run] [charge] | attack_location <sel> x z [run]
  | halt | withdraw [run] | fire_at_will 0/1 | rotate <deg> [run] | formation <key> | melee 0/1
  | run 0/1 | ability <key> | shot <type> | morale default|fearless|rout | teleport x z deg [width]
  | place <id> x|. z|. deg [width|.] [run] | attack_building <i> [run] [piece] | climb <i> [run]
  | occupy_vehicle <i> [run]
Other: ping | speed 0.1..4 | end_phase | release <sel> | reinforce <a.r.R<i>> [0/1]
  | can_ability <id> <k1+k2> | building_names | ui_dump <component|root> [depth] | ui_click <component>
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

RUNTIME_DIR = Path(__file__).resolve().parent / "runtime"
VERBS = {
    "move", "attack", "charge", "attack_via", "attack_location", "halt", "withdraw", "fire_at_will", "rotate", "formation", "melee",
    "run", "ability", "shot", "morale", "teleport", "place", "attack_building", "climb", "occupy_vehicle",
    "ping", "speed", "end_phase", "release", "reinforce", "can_ability", "ability_state", "methods", "try", "try_unit", "building_names", "ui_dump", "ui_click",
}
# Engine group formations (db/formations_to_subcultures, vanilla).
FORMATIONS = {
    "single_line", "single_line_sorted", "double_line_land", "double_line_sorted", "column", "crescent",
    "skirmish", "spear", "wedge", "simplex_acies", "double_acies", "triplex_acies",
    "mel_double_line", "mel_heavy_centre", "mel_light_centre", "mis_double_line", "mis_heavy_centre",
    "mis_light_centre", "triple_line_cavalry", "triple_line_melee", "triple_line_missile",
}
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.\-+*:/]+$")
_SEND_LOCK = threading.Lock()  # run_versus sends from two threads; Windows append is not atomic


def read_state(runtime_dir: Path = RUNTIME_DIR) -> dict[str, Any] | None:
    try:
        return json.loads((runtime_dir / "battle_state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _results(runtime_dir: Path, record_id: str | None = None):
    """Scan newest first for a single reply, or yield the full history in file order."""
    try:
        lines = (runtime_dir / "results.txt").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return
    for line in lines if record_id is None else reversed(lines):
        # Skip unrelated events before decoding. Escaped JSON IDs still need decoding.
        if record_id is not None and record_id not in line and "\\" not in line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue  # e.g. a concurrent writer's incomplete final line
        if isinstance(row, dict) and (record_id is None or row.get("id") == record_id):
            yield row


def read_results(runtime_dir: Path = RUNTIME_DIR) -> list[dict[str, Any]]:
    return list(_results(runtime_dir))


def record(record_id: str, runtime_dir: Path = RUNTIME_DIR) -> dict[str, Any] | None:
    """Latest bridge record with this id (e.g. "_battle_end", "_results_click")."""
    return next(_results(runtime_dir, record_id), None)


def send(verb: str, *args: Any, runtime_dir: Path = RUNTIME_DIR, wait_s: float = 5.0) -> dict[str, Any]:
    if verb not in VERBS:
        raise ValueError(f"unknown verb {verb!r}")
    toks = [str(a) for a in args]
    bad = [t for t in toks if not _TOKEN_RE.fullmatch(t)]
    if bad:
        raise ValueError(f"invalid token {bad[0]!r}")
    cmd_id = "c" + uuid.uuid4().hex[:10]
    with _SEND_LOCK, (runtime_dir / "command.txt").open("a", encoding="utf-8") as fh:
        fh.write(" ".join([cmd_id, verb, *toks]) + "\n")
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        found = record(cmd_id, runtime_dir)
        if found:
            return found
        time.sleep(0.25)
    return {"id": cmd_id, "ok": False, "detail": "timeout waiting for battle script"}


def send_many(cmds: list[tuple[Any, ...]], runtime_dir: Path = RUNTIME_DIR, wait_s: float = 5.0) -> list[dict[str, Any]]:
    """Queue several commands at once (the bridge runs every new line in one tick) and wait for all replies."""
    lines, ids = [], []
    for verb, *args in cmds:
        if verb not in VERBS:
            raise ValueError(f"unknown verb {verb!r}")
        toks = [str(a) for a in args]
        bad = [t for t in toks if not _TOKEN_RE.fullmatch(t)]
        if bad:
            raise ValueError(f"invalid token {bad[0]!r}")
        ids.append("c" + uuid.uuid4().hex[:10])
        lines.append(" ".join([ids[-1], verb, *toks]) + "\n")
    if not lines:
        return []
    with _SEND_LOCK, (runtime_dir / "command.txt").open("a", encoding="utf-8") as fh:
        fh.write("".join(lines))
    found: dict[str, dict[str, Any]] = {}
    deadline = time.monotonic() + wait_s
    while len(found) < len(ids) and time.monotonic() < deadline:
        time.sleep(0.25)
        for row in _results(runtime_dir):
            if row.get("id") in ids:
                found[row["id"]] = row
    return [found.get(i, {"id": i, "ok": False, "detail": "timeout waiting for battle script"}) for i in ids]


def units(state: dict[str, Any], alliance: int | None = None) -> list[dict[str, Any]]:
    return [u for a in state.get("alliances", []) if alliance is None or a.get("index") == alliance
            for army in a.get("armies", []) for u in army.get("units", [])]


# ---------- battle flow ----------
def wait_state(timeout_s: float = 10.0, runtime_dir: Path = RUNTIME_DIR) -> dict[str, Any] | None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        state = read_state(runtime_dir)
        if state:
            return state
        time.sleep(0.3)
    return None


def start_battle(max_steps: int = 8, runtime_dir: Path = RUNTIME_DIR) -> list[tuple[str | None, bool]]:
    """Get to Deployed. Campaign battles open on the weather screen (waiting_panel: "wait" / "start");
    its own button_battle_start must be clicked: skipping the phase underneath with end_phase leaves
    the screen up, and a late click then hangs on a black fade (live, 18 Dec). Otherwise end_phase
    (battles with deployment wait for "start battle")."""
    steps = []
    for _ in range(max_steps):
        phase = (wait_state(runtime_dir=runtime_dir) or {}).get("phase")
        if phase not in ("Loading", "Startup", "Deployment") and not str(phase).startswith("Prebattle"):
            break
        panel = send("ui_dump", "waiting_panel", "3", runtime_dir=runtime_dir, wait_s=6)
        if panel.get("ok") and "button_battle_start" in str(panel.get("detail")):
            steps.append((f"{phase}:waiting_panel", bool(send("ui_click", "button_battle_start", runtime_dir=runtime_dir,
                                                             wait_s=6).get("ok"))))
            time.sleep(8)
            continue
        steps.append((phase, bool(send("end_phase", runtime_dir=runtime_dir, wait_s=6).get("ok"))))
        time.sleep(3)
    return steps


def standing(state: dict[str, Any]) -> dict[int, float]:
    """Men still standing (not routing / shattered) per alliance."""
    return {a["index"]: sum(u.get("men") or 0 for r in a["armies"] for u in r["units"]
                            if not u.get("routing") and not u.get("shattered"))
            for a in state.get("alliances", [])}


def decided(state: dict[str, Any]) -> bool:
    """One side has broken (VictoryCountdown/Complete) or has no standing men left."""
    men = standing(state)
    return state.get("phase") in ("VictoryCountdown", "Complete") or (len(men) > 1 and min(men.values()) <= 0)


def finish_battle(timeout_s: float = 150.0, runtime_dir: Path = RUNTIME_DIR) -> dict[str, Any] | None:
    """End a decided battle and return the bridge's _battle_end record (men per side, winner) plus the
    results screen's faction_flag. VictoryCountdown can last many minutes, so end_phase is sent
    (repeatedly: Complete followed 9-57 s later in live runs). After Complete nothing answers."""
    deadline = time.monotonic() + timeout_s
    next_push = 0.0
    while time.monotonic() < deadline:
        end = record("_battle_end", runtime_dir)
        if end:
            end["results_flag"] = (record("_results_flag", runtime_dir) or {}).get("state")
            return end
        if time.monotonic() >= next_push and (read_state(runtime_dir) or {}).get("phase") != "Complete":
            send("end_phase", runtime_dir=runtime_dir, wait_s=3)
            next_push = time.monotonic() + 20
        time.sleep(1.0)
    return None


def face(unit_id: str, degrees: float, **kw: Any) -> dict[str, Any]:
    """Turn one unit in place."""
    return send("place", unit_id, ".", ".", f"{degrees:.0f}", **kw)


def formation_slots(n: int, shape: str, x: float, z: float, degrees: float,
                    spacing: float = 35.0, depth: float = 40.0) -> list[tuple[float, float]]:
    """Exact positions for n units around (x, z), facing `degrees` (0 = +z, clockwise).

    shape: line (one rank), column (one file), block (two ranks), wedge (point forward).
    Used with `place` per unit: the engine's group formation keys give no checkable shape.
    """
    if shape == "line":
        local = [((i - (n - 1) / 2) * spacing, 0.0) for i in range(n)]
    elif shape == "column":
        local = [(0.0, -i * depth) for i in range(n)]
    elif shape == "block":
        per = math.ceil(n / 2)
        local = [((i % per - (min(per, n - (i // per) * per) - 1) / 2) * spacing, -(i // per) * depth)
                 for i in range(n)]
    elif shape == "wedge":
        local = [(0.0, 0.0)] + [((k + 1) // 2 * spacing * (1 if k % 2 else -1), -((k + 1) // 2) * depth)
                                for k in range(1, n)]
    else:
        raise ValueError(f"unknown shape {shape!r}")
    a = math.radians(degrees)  # local (right, forward) -> world: forward = (sin a, cos a), right = (cos a, -sin a)
    sin, cos = math.sin(a), math.cos(a)
    return [(x + lx * cos + lz * sin, z - lx * sin + lz * cos) for lx, lz in local]


def form(unit_ids: list[str], shape: str, x: float, z: float, degrees: float, run: bool = False,
         spacing: float = 35.0, depth: float = 40.0) -> list[dict[str, Any]]:
    """Put units into an exact shape at (x, z) facing `degrees` (one `place` per unit)."""
    slots = formation_slots(len(unit_ids), shape, x, z, degrees, spacing, depth)
    return [send("place", uid, f"{sx:.0f}", f"{sz:.0f}", f"{degrees:.0f}", ".", "1" if run else "0")
            for uid, (sx, sz) in zip(unit_ids, slots)]


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2 or sys.argv[1] == "state":
        print(json.dumps(read_state(), indent=1))
    else:
        print(send(sys.argv[1], *sys.argv[2:]))
