"""Compare early drafts, reviewed drafts and freshly planned turns from a shadow run (no game, no AI calls).

    python campaign_data/live_test/compare_drafts.py <run label> [<run label> ...]
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path
from typing import Any

RUNS_ROOT = Path(__file__).resolve().parent / "runs"
ATTACKS = ("attack_army", "attack_settlement", "maintain_siege")


def signature(order: dict[str, Any]) -> tuple[str, ...]:
    """What an order does and to whom, without details such as exact tiles."""
    target = order.get("target_cqi") or order.get("target_region_key") or order.get("target_faction_key") or order.get("region_key")
    kind = "attack" if order.get("type") in ATTACKS else str(order.get("type"))
    return (kind, str(order.get("cqi") or ""), str(target or ""))


def overlap(reference: list[dict[str, Any]], other: list[dict[str, Any]], *, attacks_only: bool = False) -> tuple[int, int]:
    def keys(orders: list[dict[str, Any]]) -> set[tuple[str, ...]]:
        found = {signature(o) for o in orders if isinstance(o, dict)}
        return {(k[0], k[2]) for k in found if k[0] == "attack"} if attacks_only else found

    ref = keys(reference)
    return len(ref & keys(other)), len(ref)


def main() -> int:
    totals: dict[str, list[tuple[int, int]]] = {}
    seconds: dict[str, list[float]] = {}
    for label in sys.argv[1:]:
        fresh: dict[tuple[str, int], tuple[dict[str, Any], float]] = {}
        asked: dict[tuple[str, int], float] = {}
        with (RUNS_ROOT / label / "turn-audit.jsonl").open(encoding="utf-8") as fh:
            for line in fh:
                row = json.loads(line)
                key = (str(row.get("faction_key")), int(row.get("turn") or 0))
                if row["event"] == "model_request" and row.get("step") == 1 and row.get("round") == 1:
                    asked[key] = row["recorded_at_unix"]
                elif row["event"] == "model_result" and row.get("step") == 1 and row.get("round") == 1:
                    fresh[key] = (row["plan"], row["recorded_at_unix"] - asked.get(key, row["recorded_at_unix"]))
                elif row["event"] == "shadow_review" and key in fresh:
                    plan, fresh_s = fresh[key]
                    merged, draft = row.get("merged") or {}, row["draft_plan"]
                    result = {
                        "all: draft": overlap(plan["orders"], draft["orders"]),
                        "all: reviewed": overlap(plan["orders"], merged.get("orders") or []),
                        "attacks: draft": overlap(plan["orders"], draft["orders"], attacks_only=True),
                        "attacks: reviewed": overlap(plan["orders"], merged.get("orders") or [], attacks_only=True),
                    }
                    for name, pair in result.items():
                        totals.setdefault(name, []).append(pair)
                    for name, value in (("fresh plan", fresh_s), ("draft", row["draft_seconds"]), ("review", row["seconds"])):
                        seconds.setdefault(name, []).append(float(value or 0))
                    print(f"{label} t{key[1]} {key[0][9:32]:24} fresh {len(plan['orders']):2} orders {fresh_s:5.1f}s | draft "
                          f"{len(draft['orders']):2} {row['draft_seconds']:5.1f}s | review {row['seconds']:5.1f}s "
                          f"{merged.get('draft_review')} {row.get('error') or ''} | "
                          + ", ".join(f"{n} {a}/{b}" for n, (a, b) in result.items()))
    for name, pairs in totals.items():
        hit, ref = sum(a for a, _ in pairs), sum(b for _, b in pairs)
        print(f"{name:20} {hit}/{ref} of the fresh plan's orders ({100 * hit / max(ref, 1):.0f}%)")
    for name, values in seconds.items():
        print(f"{name:20} median {statistics.median(values):.1f} s, mean {statistics.mean(values):.1f} s, n={len(values)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
