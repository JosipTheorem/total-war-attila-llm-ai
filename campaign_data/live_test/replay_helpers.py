"""Offline test: one turn planned by three planners at the same time (economy, two army groups), from recorded drafts.

    python campaign_data/live_test/replay_helpers.py <run label> --cases eastern:98,western:98

Every planner gets the full recorded prompt, so no information or order type is missing; only its share of the
decisions differs. Compare with the recorded single draft of the same prompt. Results: runs/<label>/replay_helpers.jsonl.
Uses the normal Claude app login and the plan's quota: three calls per case.
"""

from __future__ import annotations

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from replay_models import RUNS_ROOT, _ask, _facts, _read
from ai_agent.faction_ai import config
from ai_agent.faction_ai.planner import extract_json_object


def army_groups(armies: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Two groups by position, around the two armies that stand farthest apart."""
    a, b = max(((p, q) for p in armies for q in armies),
               key=lambda pq: math.dist((pq[0]["x"], pq[0]["y"]), (pq[1]["x"], pq[1]["y"])))
    groups: list[list[dict[str, Any]]] = [[], []]
    for army in armies:
        here = (army["x"], army["y"])
        groups[math.dist(here, (a["x"], a["y"])) > math.dist(here, (b["x"], b["y"]))].append(army)
    return groups


def shares(facts: dict[str, Any]) -> dict[str, str]:
    own = facts["our_faction"]
    gold = int(own.get("treasury") or 0)
    build = int(gold * config.ECONOMY_GOLD_SHARE)
    first, second = army_groups(own["armies"])
    names = [", ".join(f'{a["name"]} ({a["cqi"]})' for a in group) for group in (first, second)]
    army_gold = [int((gold - build) * len(g) / len(own["armies"])) for g in (first, second)]
    intro = ("\n\n=== THIS TURN IS PLANNED BY THREE PLANNERS AT THE SAME TIME ===\nEach has the full briefing above and "
             "decides only its own share. The three answers are sent together as one turn. Your share: ")
    return {
        "economy": intro + f"buildings, repairs, demolition, all diplomacy and letters, and `memory_update`. Gold for it: {build}. "
                           "The other two planners decide everything the armies do, recruitment and new armies.",
        "armies_1": intro + f"every order of these armies: {names[0]}, and new armies near them. Gold for recruitment: "
                            f"{army_gold[0]}. Another planner decides these armies: {names[1]}. The third decides buildings, "
                            "diplomacy and `memory_update`.",
        "armies_2": intro + f"every order of these armies: {names[1]}, and new armies near them. Gold for recruitment: "
                            f"{army_gold[1]}. Another planner decides these armies: {names[0]}. The third decides buildings, "
                            "diplomacy and `memory_update`.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("label")
    parser.add_argument("--cases", default="eastern:98,western:98")
    parser.add_argument("--model", default="claude-sonnet-5-6")
    parser.add_argument("--effort", default="low")
    parser.add_argument("--timeout", type=float, default=180.0)
    args = parser.parse_args()
    audit = _read(RUNS_ROOT / args.label / "turn-audit.jsonl")
    jobs = []
    for case in args.cases.split(","):
        name, turn = case.split(":")
        draft = next(r for r in audit if r["event"] == "early_draft" and name in r["faction_key"] and r["turn"] == int(turn))
        system = next(r["system_prompt"] for r in audit if r["event"] == "model_request" and r.get("system_prompt")
                      and r["faction_key"] == draft["faction_key"])
        print(case, "recorded single draft:", round(draft["seconds"], 1), "s", (draft["usage"] or {}).get("output_tokens"), "tokens")
        jobs += [(case, share, system, draft["prompt"] + text) for share, text in shares(_facts(draft["prompt"])).items()]

    def work(job: tuple[str, str, str, str]) -> dict[str, Any]:
        case, share, system, prompt = job
        row = {"case": case, "share": share, **_ask(args.model, args.effort, system, prompt, args.timeout)}
        if "reply" in row:
            try:
                row["plan"] = extract_json_object(row.pop("reply"))
            except Exception as exc:  # noqa: BLE001
                row["error"] = f"{type(exc).__name__}: {exc}"
        return row

    with ThreadPoolExecutor(max_workers=3) as pool, (RUNS_ROOT / args.label / "replay_helpers.jsonl").open("a", encoding="utf-8") as sink:
        for row in pool.map(work, jobs):
            sink.write(json.dumps(row, ensure_ascii=False) + "\n")
            sink.flush()
            usage = row.get("usage") or {}
            print(row["case"], row["share"], row.get("seconds"), "s", usage.get("output_tokens"), "tokens, thinking",
                  usage.get("thinking_tokens"), "orders", len((row.get("plan") or {}).get("orders") or []), row.get("error") or "", flush=True)


if __name__ == "__main__":
    main()
