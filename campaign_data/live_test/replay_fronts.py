"""Offline test of front_checks.py: repeat recorded army checks with one small agent per changed front.

    python campaign_data/live_test/replay_fronts.py <run label> [--cases eastern:98,...] --dry [--dump DIR]
    python campaign_data/live_test/replay_fronts.py <run label> --cases eastern:98,western:98

The map at the turn is rebuilt from the draft's briefing plus the recorded changes. Results: runs/<label>/replay_fronts.jsonl.
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from replay_army_checks import CHANGES_HEAD, MEMORY_HEAD, apply_changes
from replay_models import RUNS_ROOT, _ask, _facts, _read
from ai_agent.faction_ai import front_checks, two_part_turn
from ai_agent.faction_ai.plan_ahead import apply_review
from ai_agent.faction_ai.planner import extract_json_object

MAP_HEAD = "=== CAMPAIGN TERRAIN & TACTICAL MAP ==="


def load(label: str, cases: set[tuple[str, int]] | None) -> list[dict]:
    rows = _read(RUNS_ROOT / label / "turn-audit.jsonl")
    out = []
    for draft in (r for r in rows if r["event"] == "early_draft"):
        def find(event: str) -> dict:
            return next((r for r in rows if r["event"] == event and r["turn"] == draft["turn"]
                         and r["faction_key"] == draft["faction_key"] and r.get("step", 1) == 1), {})
        name, turn = draft["faction_key"].split("_")[2], draft["turn"]
        if cases and (name, turn) not in cases:
            continue
        text = find("model_request").get("prompt") or ""
        memory = json.JSONDecoder().raw_decode(draft["prompt"].split(MEMORY_HEAD, 1)[1].lstrip())[0]
        before = two_part_turn._military_view(_facts(draft["prompt"]), draft["army_gold"])
        changes = json.JSONDecoder().raw_decode(text.split(CHANGES_HEAD, 1)[1])[0] if CHANGES_HEAD in text else {}
        now = apply_changes(before, {k: v for k, v in changes.items() if k in before})
        orders = two_part_turn.part_orders(draft["plan"]["orders"], economy=False)
        check = find("early_check") or {}
        out.append({
            "name": name, "turn": turn, "before": before, "now": now, "orders": orders, "draft": draft, "memory": memory,
            "holdings": {k: v for k, v in changes.items() if k.endswith(("_lost", "_gained"))},
            "problems": draft["impossible_army_orders"], "map": draft["prompt"].split(MAP_HEAD, 1)[-1],
            "old": (check.get("seconds"), (check.get("usage") or {}).get("output_tokens"), check.get("answer")),
        })
    return out


def prompts(case: dict) -> tuple[list[dict], list[tuple[dict, str]]]:
    given = {"orders": case["orders"], "problems": case["problems"], "holdings": case["holdings"]}
    return front_checks.front_reports(case["before"], case["now"], **given), front_checks.front_prompts(
        case["draft"]["plan"], case["before"], case["now"], **given, gold=case["draft"]["army_gold"], turn=case["turn"],
        memory=case["memory"], ascii_map=case["map"], rules=[])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("label")
    parser.add_argument("--cases")
    parser.add_argument("--dry", action="store_true")
    parser.add_argument("--dump")
    parser.add_argument("--model", default="claude-sonnet-5-6")
    parser.add_argument("--effort", default="low")
    args = parser.parse_args()
    wanted = {(c.split(":")[0], int(c.split(":")[1])) for c in args.cases.split(",")} if args.cases else None
    system = front_checks.build_front_system_prompt()
    print("system prompt", len(system), "characters")
    for case in load(args.label, wanted):
        reports, todo = prompts(case)
        print(f"\n{case['name']} {case['turn']}: old check {case['old'][0] and round(case['old'][0], 1)} s, {case['old'][1]} tokens | fronts",
              [(len(r["armies"]), r["reasons"]) for r in reports], "| prompt sizes", [len(t) for _, t in todo])
        if args.dump:
            Path(args.dump).mkdir(parents=True, exist_ok=True)
            for i, (_, text) in enumerate(todo):
                Path(args.dump, f"{args.label}_{case['name']}_{case['turn']}_{i}.txt").write_text(text, encoding="utf-8")
        if args.dry:
            continue
        with ThreadPoolExecutor(max_workers=max(1, len(todo))) as pool:
            replies = list(pool.map(lambda item: _ask(args.model, args.effort, system, item[1], 120.0), todo))
        answers = []
        for (report, text), reply in zip(todo, replies):
            usage = reply.get("usage") or {}
            answer = extract_json_object(reply["reply"]) if reply.get("reply") else {}
            answers.append((report, answer))
            print("  front", [a.get("name") for a in report["armies"]], reply.get("seconds"), "s", usage.get("output_tokens"), "tokens",
                  reply.get("error") or "", json.dumps(answer)[:600])
        merged = apply_review({**case["draft"]["plan"], "orders": case["orders"]}, front_checks.join_answers(case["draft"]["plan"], answers))
        row = {"case": [case["name"], case["turn"]], "old": case["old"], "replies": replies, "merged": merged,
               "wait": max((r.get("seconds") or 0 for r in replies), default=0)}
        print("  WAIT", row["wait"], "s")
        with (RUNS_ROOT / args.label / "replay_fronts.jsonl").open("a", encoding="utf-8") as sink:
            sink.write(json.dumps(row, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
