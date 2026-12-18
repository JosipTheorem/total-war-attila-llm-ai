"""Siege engines without vehicle types: bind crews, classify roles, target gates/walls automatically.

Facts this rests on (live, 18 Dec; replayable from runtime/alex_probe_18.jsonl and ravenna_enemy_18.jsonl):
- A vehicle object exposes only its position. Its crew's officer stays within ~6 m of it and, once
  attached, the crew's ordered width is fixed by the equipment: 9.0 ram, 5.6 ladder, 7.0 tower (both
  fixtures, different unit types). A tower crew's officer stands on the deck (~17 m above the vehicle).
- Before attachment (campaign weather/deployment screen) crew centres coincide with their vehicle.
- attack_building takes a building PIECE index. A wrong piece is acknowledged and changes nothing; the
  right one moves the crew's ordered destination to within ~10 m of the target's anchor on the next tick
  (Alexandria gate piece 2, Ravenna gate piece 5, straight walls piece 1). Out-of-range pieces raise.
- Unit ids are slot indices and shift when the roster shrinks, in campaign battles names shift too.

Everything here is pure (state dicts in, commands out) so the same code runs offline on captures and
live through client.send. Model output never reaches this module except as a validated
(crew id, building index) pair; raw `try` / Lua is never exposed.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Callable

CREW_WIDTHS = {"ram": 9.0, "ladder": 5.6, "tower": 7.0}
WIDTH_TOL = 0.3
OFFICER_R = 8.0          # crew officer to vehicle
ORDERED_R = 6.0          # idle crew's ordered position to vehicle
OVERLAP_R = 0.5          # pre-attachment centre overlap
TOWER_DECK_DY = 10.0     # officer above the vehicle
DEST_R = 18.0            # accepted target: ordered destination this close to the anchor (seen: 7.7-14.1 m)
SEED_PIECES = {          # verified per asset (never per battle-local building index)
    "eastern_fort_small_wall_gateway_a": 2,     # Alexandria, campaign, 18 Dec
    "roman_fort_gateway_e": 5,                  # Ravenna, custom, 18 Dec
}
MAX_PIECE = 8
HINTS_FILE = Path(__file__).resolve().parent / "runtime" / "gate_hints.json"


def _d(a: dict[str, Any], b: dict[str, Any]) -> float:
    a, b = a.get("pos", a), b.get("pos", b)
    return math.hypot(a["x"] - b["x"], a["z"] - b["z"])


def units_of(state: dict[str, Any], alliance: int) -> list[dict[str, Any]]:
    return [u for a in state.get("alliances", []) if a.get("index") == alliance
            for r in a.get("armies", []) for u in r.get("units", [])]


def equipment_role(name: str) -> str | None:
    name = (name or "").lower()
    return "ram" if "ram" in name else "ladder" if "ladder" in name else "tower" if "tower" in name else None


def width_role(width: float | None) -> str | None:
    for role, w in CREW_WIDTHS.items():
        if width is not None and abs(width - w) <= WIDTH_TOL:
            return role
    return None


def _evidence(u: dict[str, Any], v: dict[str, Any]) -> str | None:
    """Why unit u looks like vehicle v's crew in one sample, or None."""
    if (u.get("men") or 0) <= 0:
        return None
    if _d(u, v) < OVERLAP_R:
        return "overlap"
    if u.get("officer") and _d(u["officer"], v) < OFFICER_R:
        return "officer" if width_role(u.get("width")) else "officer_only"
    if width_role(u.get("width")) is None:
        return None
    if u.get("ordered") and not u.get("moving") and _d(u["ordered"], v) < ORDERED_R:
        return "ordered"
    return None


def paired_motion(history: list[dict[str, Any]], alliance: int, uid: str, vi: int) -> float | None:
    """Share of the vehicle's moves (>0.5 m between samples) the unit made in the same direction."""
    same = moves = 0
    for s0, s1 in zip(history, history[1:]):
        v0 = next((v for v in s0.get("vehicles") or [] if int(v["i"]) == vi), None)
        v1 = next((v for v in s1.get("vehicles") or [] if int(v["i"]) == vi), None)
        u0 = next((u for u in units_of(s0, alliance) if u["id"] == uid), None)
        u1 = next((u for u in units_of(s1, alliance) if u["id"] == uid), None)
        if not (v0 and v1 and u0 and u1):
            continue
        dvx, dvz = v1["pos"]["x"] - v0["pos"]["x"], v1["pos"]["z"] - v0["pos"]["z"]
        if math.hypot(dvx, dvz) < 0.5:
            continue
        moves += 1
        p0, p1 = u0.get("officer") or u0["pos"], u1.get("officer") or u1["pos"]
        dux, duz = p1["x"] - p0["x"], p1["z"] - p0["z"]
        n = math.hypot(dvx, dvz) * math.hypot(dux, duz)
        if n and (dvx * dux + dvz * duz) / n > 0.7:
            same += 1
    return same / moves if moves else None


def bind_crews(history: list[dict[str, Any]], alliance: int, equipment: list[str] | None = None,
               min_share: float = 0.6, max_rival: float = 0.2) -> dict[str, Any]:
    """Bind each vehicle to exactly one crew over a window of samples (same roster), or reject it.

    equipment: optional equipment names in XML order. Vehicle index == XML order held in Ravenna only,
    so it is used to cross-check the geometric role, never on its own.
    Returns {"crews": {vi: {"crew", "name", "type", "role", "evidence"}}, "rejected": {vi: reason}}.
    """
    if not history:
        return {"crews": {}, "rejected": {}}
    roster = [(u["id"], u.get("type")) for u in units_of(history[-1], alliance)]
    window = [s for s in history if [(u["id"], u.get("type")) for u in units_of(s, alliance)] == roster]
    last = window[-1]
    crews: dict[int, dict[str, Any]] = {}
    rejected: dict[int, str] = {}
    for v in last.get("vehicles") or []:
        vi = int(v["i"])
        counts: dict[str, dict[str, int]] = {}
        roles: dict[str, set[str]] = {}
        for s in window:
            sv = next((x for x in s.get("vehicles") or [] if int(x["i"]) == vi), None)
            if not sv:
                continue
            for u in units_of(s, alliance):
                why = _evidence(u, sv)
                if why:
                    counts.setdefault(u["id"], {}).setdefault(why, 0)
                    counts[u["id"]][why] += 1
                    r = width_role(u.get("width"))
                    if u.get("officer") and u["officer"]["y"] - sv["pos"]["y"] > TOWER_DECK_DY:
                        r = "tower"
                    if r:
                        roles.setdefault(u["id"], set()).add(r)
        n = len(window)

        def strong(k: str) -> int:
            return counts[k].get("overlap", 0) + counts[k].get("officer", 0)

        def total(k: str) -> int:
            return sum(counts[k].values())

        ranked = sorted(counts, key=lambda k: (-strong(k), -total(k)))
        if not ranked or total(ranked[0]) < min_share * n:
            rejected[vi] = "no crew near the vehicle for most samples"
            continue
        # A rival only competes on the same kind of evidence: overlap / officer-with-crew-width beat
        # an officer that merely stands close (Alexandria: 1.1.4's officer stood by vehicle 5).
        lead_strong = strong(ranked[0]) >= min_share * n
        rival = ranked[1] if len(ranked) > 1 else None
        rival_score = (strong(rival) if lead_strong else total(rival)) if rival else 0
        if rival and rival_score > max_rival * n:
            best = [paired_motion(window, alliance, k, vi) for k in ranked[:2]]
            if not (best[0] is not None and best[0] >= 0.8 and (best[1] or 0) <= 0.2):
                rejected[vi] = f"ambiguous crew {ranked[:2]}"
                continue
        uid = ranked[0]
        u = next(x for x in units_of(last, alliance) if x["id"] == uid)
        geo = roles.get(uid, set())
        role = next(iter(geo)) if len(geo) == 1 else None
        listed = equipment_role(equipment[vi - 1]) if equipment and vi <= len(equipment) else None
        if len(geo) > 1:
            rejected[vi] = f"conflicting geometric roles {sorted(geo)}"
            continue
        if role and listed and role != listed:
            rejected[vi] = f"geometry says {role}, equipment list says {listed}"
            continue
        # Geometry silent (e.g. Dawnless Days ram crews are not 9.0 wide) and nothing contradicts the
        # battle's own equipment list: take the listed role and say so. Campaign battles have no list.
        source = "geometry" if role else "equipment list" if listed else None
        crews[vi] = {"crew": uid, "name": u.get("name"), "type": u.get("type"), "role": role or listed,
                     "role_source": source, "listed_role": listed, "width": u.get("width"),
                     "evidence": counts[uid], "samples": n}
    used: dict[str, int] = {}
    for vi, c in list(crews.items()):
        if c["crew"] in used:  # one unit cannot crew two vehicles
            rejected[vi] = rejected[used[c["crew"]]] = f"unit {c['crew']} matched two vehicles"
            crews.pop(vi)
            crews.pop(used[c["crew"]], None)
        else:
            used[c["crew"]] = vi
    return {"crews": crews, "rejected": rejected}


def rebind(state: dict[str, Any], alliance: int, vi: int, expect_type: str | None) -> str | None:
    """Current id of vehicle vi's crew after the roster changed (one sample, strict), or None."""
    v = next((x for x in state.get("vehicles") or [] if int(x["i"]) == vi), None)
    if not v:
        return None
    found = [u for u in units_of(state, alliance) if _evidence(u, v) in ("officer", "overlap")
             and (expect_type is None or u.get("type") == expect_type)]
    return found[0]["id"] if len(found) == 1 else None


# ---------- piece hints ----------
def load_hints(path: Path = HINTS_FILE) -> dict[str, int]:
    try:
        learned = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        learned = {}
    hints = dict(SEED_PIECES)
    for k, v in learned.items():
        if isinstance(v, int) and v > 0:
            hints[k] = v
        else:              # 0 = invalidated after it failed on a later encounter
            hints.pop(k, None)
    return hints


def save_hint(asset: str, piece: int | None, path: Path = HINTS_FILE) -> None:
    """Learned (piece) or invalidated (None) mapping for a gate asset + context."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if piece is None:
        data[asset] = 0          # 0 = invalidated: load_hints drops it, seed included
    else:
        data[asset] = int(piece)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")


def candidate_pieces(asset: str, hints: dict[str, int], invalid: set[str] = frozenset(),
                     max_piece: int = MAX_PIECE) -> list[int]:
    """Deterministic order: verified hint for this asset first, then 1..max_piece without repeats."""
    first = [] if asset in invalid else [hints[asset]] if asset in hints else []
    return first + [p for p in range(1, max_piece + 1) if p not in first]


def hint_key(building_name: str, context: str = "vanilla") -> str:
    return building_name if context == "vanilla" else f"{context}:{building_name}"


# ---------- automatic targeting ----------
class EngineAssault:
    """Bounded attack_building with automatic piece selection for one crew and one target.

    Feed every fresh state to step(); it returns commands (tuples for client.send). Phases:
    prepare -> probe/await (one piece at a time) -> approach (vehicle progress, waypoint recovery)
    -> contact (gate: attributable damage; wall: crew on the parapet) -> done | failed.
    """

    def __init__(self, alliance: int, crew: str, vehicle: int, target: dict[str, Any], *, role: str,
                 crew_type: str | None = None, hints: dict[str, int] | None = None, context: str = "vanilla",
                 invalid_hints: set[str] = frozenset(), max_piece: int = MAX_PIECE, await_ticks: int = 3,
                 stall_ticks: int = 30, max_recoveries: int = 2, max_ticks: int = 900,
                 on_learn: Callable[[str, int | None], None] | None = None,
                 alternates: list[dict[str, Any]] | None = None):
        self.alliance, self.crew, self.vehicle, self.role, self.crew_type = alliance, crew, vehicle, role, crew_type
        self.target = target
        self.context, self._max_piece = context, max_piece
        self.alternates = list(alternates or []) if "gate" not in target["name"] else []
        self.retargets = 0
        self.reissues, self.contact_tick = 0, None
        self.origin: dict[str, Any] | None = None
        self.track: list[tuple] = []
        self.asset = hint_key(target["name"], context)
        self.is_gate = "gate" in target["name"]
        self.pieces = candidate_pieces(self.asset, hints or {}, invalid_hints, max_piece)
        if not self.is_gate:  # walls: piece 1 verified on both fixtures
            self.pieces = [1] + [p for p in self.pieces if p != 1]
        self.hinted = self.pieces[0] if (hints or {}).get(self.asset) == self.pieces[0] else None
        self.await_ticks, self.stall_ticks, self.max_recoveries, self.max_ticks = (
            await_ticks, stall_ticks, max_recoveries, max_ticks)
        self.on_learn = on_learn
        self.phase = "prepare"
        self.piece: int | None = None
        self.sent_tick = self.start_tick = None
        self.tried: list[dict[str, Any]] = []
        self.hits: list[dict[str, Any]] = []
        self.health = target.get("health")
        self.best = None
        self.best_tick = None
        self.recoveries = 0
        self.contact: dict[str, Any] | None = None
        self.result: dict[str, Any] = {}
        self.log: list[dict[str, Any]] = []
        self._prev_ammo: dict[str, float] | None = None
        self._ordered0: dict[str, Any] | None = None
        self._roster: list[tuple[str, str | None]] | None = None
        self._wp: tuple[float, float] = (0.0, 0.0)
        self.contact_start: dict[str, Any] | None = None

    # -- helpers --
    @property
    def anchor(self) -> dict[str, Any]:
        return self.target.get("anchor") or self.target["pos"]

    def _note(self, tick: Any, what: str, **kw: Any) -> None:
        self.log.append({"tick": tick, "what": what, **kw})

    def _fail(self, tick: Any, reason: str) -> list[tuple]:
        self.phase = "failed"
        self.result = {"ok": False, "reason": reason, "tick": tick}
        self._note(tick, "failed", reason=reason)
        return []

    def _crew_unit(self, s: dict[str, Any]) -> dict[str, Any] | None:
        roster = [(u["id"], u.get("type")) for u in units_of(s, self.alliance)]
        if self._roster is not None and roster != self._roster:
            new = rebind(s, self.alliance, self.vehicle, self.crew_type)
            self._note(s.get("tick"), "roster changed", old=self.crew, new=new)
            if new is None:
                return None
            self.crew = new
        self._roster = roster
        return next((u for u in units_of(s, self.alliance) if u["id"] == self.crew), None)

    def _vehicle(self, s: dict[str, Any]) -> dict[str, Any] | None:
        return next((v for v in s.get("vehicles") or [] if int(v["i"]) == self.vehicle), None)

    def _building(self, s: dict[str, Any]) -> dict[str, Any] | None:
        return next((b for b in s.get("buildings") or [] if int(b["i"]) == int(self.target["i"])), None)

    def _interference(self, s: dict[str, Any]) -> list[str]:
        """Own units that fired (ammo per living man fell) or artillery: such damage is not credited.
        Casualties take their own ammunition with them, so total ammo is not enough."""
        per_man = {u["id"]: (u.get("ammo") or 0) / u["men"] for u in units_of(s, self.alliance) if (u.get("men") or 0) > 0}
        out = [u["id"] for u in units_of(s, self.alliance) if u.get("art") and (u.get("men") or 0) > 0]
        if self._prev_ammo is not None:
            out += [k for k, a in per_man.items() if k in self._prev_ammo and a < self._prev_ammo[k] - 1e-6]
        self._prev_ammo = per_man
        return out

    def report(self) -> dict[str, Any]:
        return {"crew": self.crew, "vehicle": self.vehicle, "role": self.role, "target": self.target["i"],
                "asset": self.asset, "phase": self.phase, "piece": self.piece, "hinted": self.hinted,
                "tried": self.tried, "hits": self.hits, "recoveries": self.recoveries, "retargets": self.retargets, "reissues": self.reissues, "contact": self.contact,
                "result": self.result, "track": self.track, "log": self.log[-20:]}

    # -- state machine --
    def step(self, s: dict[str, Any], last_reply: dict[str, Any] | None = None) -> list[tuple]:
        tick = s.get("tick") or 0
        if self.phase in ("done", "failed"):
            return []
        if self.start_tick is None:
            self.start_tick = tick
        if s.get("phase") == "Complete":
            return self._fail(tick, "battle complete")
        if tick - self.start_tick > self.max_ticks:
            return self._fail(tick, "time limit")
        crew, veh, b = self._crew_unit(s), self._vehicle(s), self._building(s)
        if crew is None:
            return self._fail(tick, "crew identity lost (roster changed, ambiguous rebind)")
        if (crew.get("men") or 0) <= 0 or crew.get("routing") or crew.get("shattered"):
            return self._fail(tick, "crew lost (dead or routing)")
        if veh is None or b is None:
            return self._fail(tick, "vehicle or target missing")
        interference = self._interference(s)
        health = b.get("health")
        if self.origin is None:
            self.origin = dict(veh["pos"])
        if not self.track or tick - self.track[-1][0] >= 10:
            self.track.append((tick, round(veh["pos"]["x"], 1), round(veh["pos"]["z"], 1), self.phase))
        if self.phase == "prepare":
            self._ordered0 = crew.get("ordered")
            if self._ordered0 and _d(self._ordered0, self.anchor) < DEST_R:
                # Native AI already heading there: a response would not be ours. Halt and wait.
                self._note(tick, "pre-existing destination at target; halting")
                self.phase = "settle"
                return [("halt", self.crew), ("fire_at_will", self.crew, "0")]
            self.phase = "probe"
        if self.phase == "settle":
            if crew.get("ordered") and _d(crew["ordered"], self.anchor) >= DEST_R:
                self._ordered0 = crew["ordered"]
                self.phase = "probe"
            else:
                return []
        if self.phase == "probe":
            if not self.pieces:
                return self._fail(tick, "no piece moved the crew toward the target")
            self.piece = self.pieces.pop(0)
            self.sent_tick = tick
            self.phase = "await"
            self._note(tick, "probe", piece=self.piece)
            return [("attack_building", self.crew, int(self.target["i"]), "0", str(self.piece))]
        if self.phase == "await":
            if last_reply is not None and not last_reply.get("ok"):
                detail = str(last_reply.get("detail"))
                self.tried.append({"piece": self.piece, "tick": tick, "outcome": "rejected", "detail": detail[:160]})
                if "out of range" in detail:  # upper bound: larger pieces are out of range too
                    self.pieces = [p for p in self.pieces if p < self.piece]
                self.phase = "probe"
                return self.step(s)
            dest = crew.get("ordered")
            if dest and _d(dest, self.anchor) < DEST_R and (self._ordered0 is None or _d(dest, self._ordered0) > 3):
                self.tried.append({"piece": self.piece, "tick": tick, "outcome": "destination at target",
                                   "dest_m": round(_d(dest, self.anchor), 1)})
                self.phase = "approach"
                self.best, self.best_tick = _d(veh, self.anchor), tick
                self._note(tick, "accepted", piece=self.piece)
                return []
            if tick - self.sent_tick >= self.await_ticks:
                self.tried.append({"piece": self.piece, "tick": tick, "outcome": "no destination change"})
                if self.hinted == self.piece and self.on_learn:
                    self.on_learn(self.asset, None)  # the hint failed here: invalidate it
                self.phase = "probe"
                return self.step(s)
            return []
        dist = _d(veh, self.anchor)
        if self.phase == "approach":
            if dist < self.best - 1.0:
                self.best, self.best_tick = dist, tick
            near = 12.0 if self.is_gate else 20.0
            if dist <= near:
                self.phase = "contact"
                self._note(tick, "at target", dist=round(dist, 1))
            elif tick - self.best_tick > self.stall_ticks:
                if self.recoveries >= self.max_recoveries:
                    if self.alternates:   # walls only: next nearest wall, deterministic order
                        old = self.target["i"]
                        self.target = self.alternates.pop(0)
                        self.asset = hint_key(self.target["name"], self.context)
                        self.recoveries, self.retargets = 0, self.retargets + 1
                        self.pieces = [1] + [p for p in range(2, self._max_piece + 1)]
                        self._ordered0 = crew.get("ordered")
                        self._note(tick, "retarget", old=old, new=self.target["i"], dist=round(dist, 1))
                        self.phase = "probe"
                        return []
                    return self._fail(tick, f"stalled {round(dist, 1)} m from target")
                self.recoveries += 1
                self.best_tick = tick
                wp = self._waypoint(veh)
                self._note(tick, "stall recovery", waypoint=wp, dist=round(dist, 1))
                self.phase = "recover"
                self._wp = wp
                return [("move", self.crew, f"{wp[0]:.0f}", f"{wp[1]:.0f}", "0")]
            return []
        if self.phase == "recover":
            if _d(veh, {"x": self._wp[0], "z": self._wp[1]}) < 10 or tick - self.best_tick > self.stall_ticks:
                self.phase = "approach"
                self.best, self.best_tick = dist, tick
                return [("attack_building", self.crew, int(self.target["i"]), "0", str(self.piece))]
            return []
        if self.phase == "contact":
            if self.is_gate:
                if health is not None and self.health is not None and health < self.health:
                    self.hits.append({"tick": tick, "drop": round(self.health - health, 3), "dist": round(dist, 2),
                                      "attributable": dist <= 12 and not interference, "interference": interference})
                self.health = health
                good = [h for h in self.hits if h["attributable"]]
                if len(good) >= 2 and self.on_learn and not self.result.get("learned"):
                    self.on_learn(self.asset, self.piece)
                    self.result["learned"] = self.piece
                if health == 0:
                    self.phase = "done"
                    self.result.update({"ok": True, "breached": True, "tick": tick, "attributable_hits": len(good),
                                        "all_hits_attributable": len(good) == len(self.hits)})
                    self._note(tick, "breached")
                return []
            on = self.on_wall(crew, veh, s)
            if not on:
                # Londinium, 18 Dec: the tower docked 13.6 m from the wall and its crew stepped off the deck
                # to the ground instead of climbing. Re-issue the attack a bounded number of times.
                self.contact_tick = self.contact_tick or tick
                if tick - self.contact_tick > 40 and self.reissues < 2:
                    self.reissues += 1
                    self.contact_tick = tick
                    self._note(tick, "re-issue at wall", n=self.reissues)
                    return [("attack_building", self.crew, int(self.target["i"]), "0", str(self.piece))]
            if on:
                self.phase = "done"
                self.contact = on
                self.result.update({"ok": True, "on_wall": True, "tick": tick})
            return []
        return []

    def _waypoint(self, veh: dict[str, Any]) -> tuple[float, float]:
        """1st recovery: a point 35 m in front of the target on the engine's side (Ravenna's hand-picked
        ladder waypoint sat in front of its wall). Later ones: sidestep 25 m, 40 m toward the target."""
        if self.recoveries == 1 and self.origin:
            ax, az = self.anchor["x"], self.anchor["z"]
            ox, oz = self.origin["x"] - ax, self.origin["z"] - az
            n = math.hypot(ox, oz) or 1.0
            return ax + ox / n * 35, az + oz / n * 35
        vx, vz = veh["pos"]["x"], veh["pos"]["z"]
        ax, az = self.anchor["x"], self.anchor["z"]
        dx, dz = ax - vx, az - vz
        n = math.hypot(dx, dz) or 1.0
        side = 1 if self.recoveries % 2 else -1
        step = min(40.0, n / 2)
        return vx + dx / n * step - dz / n * 25 * side, vz + dz / n * step + dx / n * 25 * side

    def on_wall(self, crew: dict[str, Any], veh: dict[str, Any], s: dict[str, Any]) -> dict[str, Any] | None:
        """Crew up on the parapet (>=5 m above the vehicle) and moving along it away from the engine.
        A tower crew's officer starts on the deck, so towers count the formation centre only; a ladder
        crew's centre can still project to the ground while its officer is up (Alexandria)."""
        points = (crew.get("pos"),) if self.role == "tower" else (crew.get("pos"), crew.get("officer"))
        top = max((p["y"] for p in points if p), default=None)
        if top is None or top - veh["pos"]["y"] < 5 or _d(crew, self.anchor) > 30:
            return None
        if _d(crew, veh) <= 8:
            return None
        if self.contact_start is None:
            self.contact_start = dict(crew["pos"])
        first = self.contact_start
        if _d(first, crew) >= 5:
            return {"tick": s.get("tick"), "from": first, "to": crew["pos"], "height_above_vehicle": round(top - veh["pos"]["y"], 2)}
        return None


def crossed(unit: dict[str, Any], gate: dict[str, Any], outside: dict[str, Any], depth: float = 15.0) -> bool:
    """Unit centre is `depth` m past the gate anchor on the far side from `outside`, at ground level."""
    a = gate.get("anchor") or gate["pos"]
    ox, oz = a["x"] - outside["x"], a["z"] - outside["z"]
    n = math.hypot(ox, oz) or 1.0
    px, pz = unit["pos"]["x"] - a["x"], unit["pos"]["z"] - a["z"]
    return (px * ox + pz * oz) / n >= depth and abs(unit["pos"]["y"] - a["y"]) < 3


def through_gate(gate: dict[str, Any], outside: dict[str, Any], depth: float = 45.0) -> tuple[float, float]:
    a = gate.get("anchor") or gate["pos"]
    ox, oz = a["x"] - outside["x"], a["z"] - outside["z"]
    n = math.hypot(ox, oz) or 1.0
    return a["x"] + ox / n * depth, a["z"] + oz / n * depth


def run_assault(assaults: list[EngineAssault], send: Callable[..., dict[str, Any]],
                read_state: Callable[[], dict[str, Any] | None], *, sleep: Callable[[float], None],
                timeout_ticks: int = 1200, on_state: Callable[[dict[str, Any]], None] | None = None) -> list[dict[str, Any]]:
    """Drive several assaults from fresh states until each is done/failed (live or replayed)."""
    last_tick, replies = None, {}
    first = None
    while any(a.phase not in ("done", "failed") for a in assaults):
        s = read_state()
        if not s or s.get("tick") == last_tick:
            sleep(0.25)
            continue
        last_tick = s["tick"]
        first = first if first is not None else last_tick
        if on_state:
            on_state(s)
        for a in assaults:
            for cmd in a.step(s, replies.pop(id(a), None)):
                res = send(*cmd)
                if cmd[0] == "attack_building":
                    replies[id(a)] = res
        if last_tick - first > timeout_ticks:
            for a in assaults:
                if a.phase not in ("done", "failed"):
                    a._fail(last_tick, "suite timeout")
    return [a.report() for a in assaults]


class SiegeDesk:
    """Runs validated breach_gate / assault_wall requests in the background (one thread per request).

    request() binds crews over a fresh window of states (same roster), checks that the named unit is
    the unambiguous crew of an engine with the right role (ram for gates; ladder or tower for walls),
    then drives an EngineAssault through client.send. Returns immediately with "started" or a refusal.
    """

    def __init__(self, alliance: int, send: Callable[..., dict[str, Any]],
                 read_state: Callable[[], dict[str, Any] | None], *, equipment: list[str] | None = None,
                 context: str = "vanilla", hints_path: Path = HINTS_FILE, window: int = 5,
                 sleep: Callable[[float], None] | None = None):
        import threading
        import time

        self.alliance, self.send, self.read_state = alliance, send, read_state
        self.equipment, self.context, self.hints_path, self.window = equipment, context, hints_path, window
        self.sleep = sleep or time.sleep
        self.lock = threading.Lock()
        self.active: dict[str, EngineAssault] = {}
        self.done: list[dict[str, Any]] = []
        self._threading = threading

    def _window(self, timeout_s: float = 30.0) -> list[dict[str, Any]]:
        import time

        out, last, deadline = [], None, time.monotonic() + timeout_s
        while len(out) < self.window and time.monotonic() < deadline:
            s = self.read_state()
            if s and s.get("tick") != last:
                last = s.get("tick")
                out.append(s)
            else:
                self.sleep(0.3)
        return out

    def request(self, kind: str, crew: str, target_i: int) -> dict[str, Any]:
        if kind not in ("breach_gate", "assault_wall"):
            return {"ok": False, "detail": f"unknown siege action {kind}"}
        with self.lock:
            if crew in self.active:
                return {"ok": False, "detail": f"{crew} already has a siege task"}
        hist = self._window()
        if not hist:
            return {"ok": False, "detail": "no fresh battle state"}
        bound = bind_crews(hist, self.alliance, self.equipment)
        vi, info = next(((v, c) for v, c in bound["crews"].items() if c["crew"] == crew), (None, None))
        if info is None:
            return {"ok": False, "detail": f"{crew} is not the unambiguous crew of a siege engine",
                    "rejected": bound["rejected"]}
        want = {"breach_gate": {"ram"}, "assault_wall": {"ladder", "tower"}}[kind]
        if info["role"] not in want:
            return {"ok": False, "detail": f"{crew} crews a {info['role'] or 'engine of unknown type'}, not {'/'.join(sorted(want))}"}
        target = next((b for b in hist[-1].get("buildings") or [] if int(b["i"]) == int(target_i)), None)
        if target is None or (target.get("health") or 0) <= 0:
            return {"ok": False, "detail": f"target {target_i} missing or destroyed"}
        alternates = []
        if kind == "assault_wall":
            veh = next(v for v in hist[-1]["vehicles"] if int(v["i"]) == vi)
            walls = [b for b in hist[-1].get("buildings") or [] if "straight" in b["name"] and "gate" not in b["name"]
                     and (b.get("health") or 0) > 0 and int(b["i"]) != int(target_i) and b.get("anchor")
                     and _d(b["anchor"], target.get("anchor") or target["pos"]) < 120]
            alternates = sorted(walls, key=lambda b: (_d(b["anchor"], veh), int(b["i"])))[:3]
        assault = EngineAssault(self.alliance, crew, vi, target, role=info["role"], crew_type=info.get("type"),
                                alternates=alternates,
                                hints=load_hints(self.hints_path), context=self.context,
                                on_learn=lambda asset, piece: save_hint(asset, piece, self.hints_path))
        with self.lock:
            self.active[crew] = assault

        def run() -> None:
            try:
                report = run_assault([assault], self.send, self.read_state, sleep=self.sleep)[0]
            except Exception as exc:  # noqa: BLE001 - record and free the crew slot
                report = {**assault.report(), "error": f"{type(exc).__name__}: {exc}"}
            with self.lock:
                self.active.pop(crew, None)
                self.done.append(report)

        self._threading.Thread(target=run, daemon=True).start()
        return {"ok": True, "detail": f"{kind} {crew} -> {target_i} started (vehicle {vi}, {info['role']})"}

    def status(self) -> list[str]:
        with self.lock:
            lines = [f"{c}: {a.phase} piece={a.piece} target={a.target['i']}" for c, a in self.active.items()]
            lines += [f"{r['crew']}: {r['phase']} {r['result'].get('reason') or ('breached' if r['result'].get('breached') else 'on wall' if r['result'].get('on_wall') else '')}"
                      for r in self.done[-5:]]
        return lines
