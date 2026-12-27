"""Offline test: recorded follow-up calls ("call 2") answered by the agents of the fronts concerned (front_checks.py).

    python campaign_data/live_test/replay_followups.py <run label>[,<label>...] --dry
    python campaign_data/live_test/replay_followups.py <run label> --cases eastern:98,western:97

Each agent first gets its front as at the turn start (not timed), like an agent that already checked it, and then the
recorded report cut to its front. Results: runs/<label>/replay_followups.jsonl.
"""

from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor

from replay_fronts import load
from replay_models import RUNS_ROOT, _read
from ai_agent.claude_agent.client import ClaudeSession
from ai_agent.faction_ai import front_checks
from ai_agent.faction_ai.planner import extract_json_object

DELTA_HEAD = "=== STEP DELTA ===\n"


def cases(label: str, wanted: set[tuple[str, int]] | None) -> list[dict]:
    rows = _read(RUNS_ROOT / label / "turn-audit.jsonl")
    out = []
    for case in load(label, wanted):
        def find(event: str) -> dict | None:
            return next((r for r in rows if r["event"] == event and r.get("step") == 2 and r["turn"] == case["turn"]
                         and case["name"] in r["faction_key"]), None)
        request, result = find("model_request"), find("model_result")
        if request is None or result is None:
            continue
        given = {"orders": case["orders"], "problems": case["problems"], "holdings": case["holdings"], "gold": case["draft"]["army_gold"],
                 "turn": case["turn"], "memory": case["memory"], "ascii_map": case["map"], "rules": []}
        crew = [item for quiet in (False, True)
                for item in front_checks.front_prompts(case["draft"]["plan"], case["before"], case["now"], **given, quiet=quiet)]
        text = request["prompt"].split(DELTA_HEAD, 1)[1]
        delta = json.JSONDecoder().raw_decode(text)[0]
        if "=== REROUTE LOCAL TERRAIN MAP ===" in text:
            delta["ascii_map"] = text.split("=== REROUTE LOCAL TERRAIN MAP ===\n", 1)[1]
        parts = front_checks.split_followup(delta, [report["front"] for report, _ in crew])
        out.append({"name": case["name"], "turn": case["turn"], "delta": delta, "crew": crew, "parts": parts,
                    "old_seconds": result["seconds"], "old": result["plan"], "old_size": len(request["prompt"])})
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("labels")
    parser.add_argument("--cases")
    parser.add_argument("--dry", action="store_true")
    parser.add_argument("--model", default="claude-sonnet-5-6")
    parser.add_argument("--effort", default="low")
    args = parser.parse_args()
    wanted = {(c.split(":")[0], int(c.split(":")[1])) for c in args.cases.split(",")} if args.cases else None
    system = front_checks.build_front_system_prompt()

    def ask(first: str, second: str) -> dict:
        session = ClaudeSession(model=args.model, thinking=args.effort, timeout=120.0, system_prompt=system)
        try:
            session.ask(first)
            started = time.monotonic()
            answer = extract_json_object(session.ask(second))
            return {"seconds": round(time.monotonic() - started, 1), "answer": answer, "usage": session.last_usage}
        except Exception as exc:  # noqa: BLE001 - one failed call must not end the comparison
            return {"error": f"{type(exc).__name__}: {exc}"}
        finally:
            session.close()

    for label in args.labels.split(","):
        for case in cases(label, wanted):
            prompts = [front_checks.build_front_followup(part, step=2, max_steps=3) for _, part in case["parts"]]
            print(f"\n{label} {case['name']} {case['turn']}: one LLM {case['old_seconds']:.1f} s, {case['old_size']} characters,",
                  f"{case['delta']['triggers']} | fronts asked {len(prompts)} of {len(case['crew'])}:",
                  [(p["triggers"], len(t)) for (_, p), t in zip(case["parts"], prompts)])
            if args.dry:
                continue
            with ThreadPoolExecutor(max_workers=max(1, len(prompts))) as pool:
                replies = list(pool.map(ask, [case["crew"][i][1] for i, _ in case["parts"]], prompts))
            print("  one LLM:", json.dumps([o for o in case["old"]["orders"]])[:900], "|", case["old"].get("thought_summary"))
            for (i, _), reply in zip(case["parts"], replies):
                print("  agent", [a.get("name") for a in case["crew"][i][0]["armies"]], reply.get("seconds"), "s",
                      reply.get("error") or json.dumps(reply["answer"])[:900])
            print("  WAIT", max((r.get("seconds") or 0 for r in replies), default=0), "s against", round(case["old_seconds"], 1))
            with (RUNS_ROOT / label / "replay_followups.jsonl").open("a", encoding="utf-8") as sink:
                sink.write(json.dumps({"case": [case["name"], case["turn"]], "old_seconds": case["old_seconds"], "old": case["old"],
                                       "replies": replies}, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
