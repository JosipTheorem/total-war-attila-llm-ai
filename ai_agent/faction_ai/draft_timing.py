"""plan_ahead "early": when to start each LLM faction's draft.

Every round offers a sequence of zero-cost snapshot triggers before a faction's turn:
  1. PLAYER_START  — start of the player's turn (free wall time while the player acts)
  2. CLICK         — when the player clicks End Turn
  3. earlier LLM factions' turns in play order (F_0, F_1, ...)

For each faction, `DraftTiming` learns how long its draft takes and how much time passed between
each earlier trigger and its turn, then picks the LATEST trigger that still leaves
`max(recent_draft_s) + MARGIN_S`. That keeps every draft as fresh as possible while avoiding
`draft_wait` stalls — whether there are 1, 2, 3, or 5+ LLM factions, fast or slow models, or
early- vs late-playing factions.
"""

from __future__ import annotations

import threading
from collections import defaultdict

PLAYER_START = "__player_start__"
CLICK = "__click__"

MARGIN_S = 3.0  # spare time a start must leave on top of the longest recent draft
RECENT = 3  # rounds that count: the campaign and the models change


class DraftTiming:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._draft_seconds: dict[str, list[float]] = defaultdict(list)
        self._gaps: dict[tuple[str, str], list[float]] = defaultdict(list)
        # Events in the current round: (trigger_id, monotonic_time, counts_as_normal_pace, draft_wait_s).
        self._played: list[tuple[str, float, bool, float]] = []
        self._turn: int | None = None

    def reset_round(self) -> None:
        """Clear in-progress round timestamps (e.g. on save reload or Lua VM reset)."""
        with self._lock:
            self._turn = None
            self._played = []

    def draft_took(self, faction: str, seconds: float) -> None:
        """Record execution time until the draft is ready (including any letter exchanges)."""
        if seconds >= 0:
            with self._lock:
                self._draft_seconds[faction].append(float(seconds))

    def usual_seconds(self, faction: str) -> float | None:
        """Median of the faction's last five drafts, so that one hanging call does not count."""
        with self._lock:
            recent = sorted((self._draft_seconds.get(faction) or [])[-5:])
        return recent[len(recent) // 2] if recent else None

    def end_turn_clicked(self, turn: int, now: float) -> None:
        """The player ended turn `turn` at `now`. Anchors the `CLICK -> faction` gap measurements."""
        with self._lock:
            self._turn = turn
            self._played = [(CLICK, now, True, 0.0)]

    def turn_reached(
        self, faction: str, turn: int, now: float, *, drafted: bool, draft_wait_s: float = 0.0,
    ) -> None:
        """The turn of `faction` started at `now`. Learns how much time earlier triggers left.

        Turns that were not played from a draft take much longer and would promise too much time,
        so gaps across an undrafted turn are not recorded. Any `draft_wait_s` spent by earlier
        drafted factions is subtracted so a slow first round does not inflate later gaps.
        """
        with self._lock:
            if turn != self._turn or faction in [name for name, *_ in self._played]:
                self._turn, self._played = turn, []
            extra_wait = 0.0
            for before, started, normal_pace, wait_s in reversed(self._played):
                if not normal_pace:
                    break
                extra_wait += max(0.0, float(wait_s))
                gap = (now - started) - extra_wait
                self._gaps[before, faction].append(max(0.0, gap))
            self._played.append((faction, now, drafted, max(0.0, float(draft_wait_s))))

    def _needed_seconds_unlocked(self, faction: str) -> float | None:
        recent = (self._draft_seconds.get(faction) or [])[-RECENT:]
        if recent:
            return max(recent)
        # Fallback for a newly added / replaced rival: use the median of other known factions' recent maxes.
        others = sorted(max(vals[-RECENT:]) for vals in self._draft_seconds.values() if vals)
        return others[len(others) // 2] if others else None

    def start_for(self, faction: str, before: list[str]) -> str:
        """Return the optimal trigger (`PLAYER_START`, `CLICK`, or an earlier faction key) to start `faction`'s draft.

        - Picks the latest trigger among `[*reversed(before), CLICK]` whose recent minimum gap is
          at least `needed + MARGIN_S`.
        - If `CLICK` has been measured and was too short, promotes `faction` to `PLAYER_START`.
        - Before enough data exists: the first faction (`not before`) defaults to `PLAYER_START`,
          and later factions default to `CLICK` so Round 1/2 quickly measures real gaps.
        """
        with self._lock:
            needed = self._needed_seconds_unlocked(faction)
            if needed is None:
                return PLAYER_START if not before else CLICK
            threshold = needed + MARGIN_S
            for other in reversed(before):
                gaps = (self._gaps.get((other, faction)) or [])[-RECENT:]
                if gaps and min(gaps) >= threshold:
                    return other
            click_gaps = (self._gaps.get((CLICK, faction)) or [])[-RECENT:]
            if click_gaps:
                return CLICK if min(click_gaps) >= threshold else PLAYER_START
            return PLAYER_START if not before else CLICK
