"""Compare strategist thinking levels on the strategy prompts a live test recorded (no game needed).

    python campaign_data/live_test/replay_strategist.py <run label> [--levels low,medium] [--workers 4]

Every level answers every recorded prompt once; then a judge scores the plans blind. Uses the normal Claude app login.
Results: runs/<label>/strategist_plans.jsonl and strategist_scores.jsonl.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
from concurrent.futures import ThreadPoolExecutor

from replay_models import RUNS_ROOT, _ask, _read
from ai_agent.faction_ai.planner import extract_strategic_plan

JUDGE_SYSTEM = (
    "You are an expert Total War: ATTILA campaign player who grades grand strategy plans. You get the instructions and "
    "campaign report one faction's strategist received, then several plans written independently from it, in random order. "
    "Grade how much each plan would help the faction over the next turns: does it pick the right main goal and wars, judge "
    "strengths and distances correctly, give armies useful and feasible roles, protect what is in danger, care for money and "
    "public order, and follow the instructions. Check claims against the report. Length and wording do not matter."
)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("label")
    ap.add_argument("--model", default="claude-sonnet-5-6")
    ap.add_argument("--levels", default="low,medium")
    ap.add_argument("--judge", default="claude-sonnet-5-6:medium")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--timeout", type=float, default=300.0)
    args = ap.parse_args()
    folder = RUNS_ROOT / args.label
    reviews = [r for r in _read(folder / "turn-audit.jsonl") if r["event"] == "strategic_review" and r.get("prompt")]
    print(f"{len(reviews)} recorded strategy prompts")

    def plan(job: tuple[int, str]) -> dict:
        number, level = job
        review = reviews[number]
        row = {"review": number, "faction": review["faction_key"], "turn": review["turn"], "trigger": review["trigger"],
               "level": level, **_ask(args.model, level, review.get("system_prompt") or "", review["prompt"], args.timeout)}
        try:
            row["plan"] = extract_strategic_plan(row["reply"])
        except (KeyError, ValueError) as exc:
            row.setdefault("error", repr(exc))
        return row

    def judge(number: int) -> dict:
        shown = [r for r in plans if r["review"] == number and r.get("plan")]
        random.Random(f"{args.label}{number}").shuffle(shown)
        review = reviews[number]
        prompt = (
            f"=== INSTRUCTIONS THE STRATEGIST HAD ===\n{review.get('system_prompt') or ''}\n\n=== REPORT ===\n{review['prompt']}\n\n"
            + "\n\n".join(f"=== PLAN {i} ===\n{json.dumps(r['plan'], ensure_ascii=False)}" for i, r in enumerate(shown, 1))
            + f"\n\nGrade all {len(shown)} plans from 0 (harmful) to 10 (excellent), using the whole scale. "
            'Return ONLY JSON: {"plans":[{"plan":1,"score":0,"worst_mistake":"short, or empty"}]}'
        )
        row = {"review": number, "faction": review["faction_key"], "turn": review["turn"], "judge": args.judge,
               **_ask(*args.judge.split(":"), JUDGE_SYSTEM, prompt, args.timeout)}
        try:
            text = row["reply"]
            found = json.loads(text[text.find("{"):text.rfind("}") + 1])["plans"]
            row["scores"] = [[shown[g["plan"] - 1]["level"], g["score"], g.get("worst_mistake")] for g in found]
        except (KeyError, ValueError, IndexError, TypeError) as exc:
            row.setdefault("error", repr(exc))
        return row

    levels = args.levels.split(",")
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        plans = list(pool.map(plan, [(n, level) for n in range(len(reviews)) for level in levels]))
        scores = list(pool.map(judge, range(len(reviews))))
    for name, rows in (("strategist_plans.jsonl", plans), ("strategist_scores.jsonl", scores)):
        (folder / name).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    for row in scores:
        print(row["faction"], row["turn"], row.get("scores") or row.get("error"))
    for level in levels:
        done = [r for r in plans if r["level"] == level and r.get("plan")]
        marks = [s[1] for r in scores for s in r.get("scores") or [] if s[0] == level]
        if done and marks:
            print(level, "| plans", len(done), "| median seconds", statistics.median(r["seconds"] for r in done),
                  "| mean output tokens", round(statistics.mean((r["usage"] or {}).get("output_tokens") or 0 for r in done)),
                  "| mean score", round(statistics.mean(marks), 2), marks)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
