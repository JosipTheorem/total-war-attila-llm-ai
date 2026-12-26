"""Play recorded turns again in two parts (two_part_turn.py) without the game.

    python campaign_data/live_test/replay_two_part.py <shadow run label> [--faction KEY] [--turns 96,97] [--workers 2] [--dump DIR]

Part 1 gets the recorded early view, part 2 the recorded view at the faction's turn. Uses the normal Claude login.
Plans go to runs/<label>/replay_plans.jsonl, so `replay_models.py judge` can score them. --dump only writes the prompts.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO_ROOT), str(Path(__file__).resolve().parent)]

from replay_models import RUNS_ROOT, _drop_unlisted_builds, _facts, first_prompts  # noqa: E402
from ai_agent.claude_agent.client import ClaudeSession  # noqa: E402
from ai_agent.faction_ai import two_part_turn as two  # noqa: E402
from ai_agent.faction_ai.planner import extract_json_object  # noqa: E402

RULES_HEAD, MAP_HEAD = "\n=== OUTPUT FORMAT & ENGINE RULES ===", "=== CAMPAIGN TERRAIN & TACTICAL MAP ===\n"
LETTERS_HEAD = "\n\nOptional JSON field diplomatic_messages:"


def recorded_facts(prompt: str) -> two.TurnFacts:
    """Take a recorded turn prompt apart again."""
    before_memory = prompt.split("=== YOUR MEMORY FROM PREVIOUS TURNS ===", 1)
    ruler, _, rules = before_memory[0].partition("=== ACTIVE SITUATIONAL RULES THIS TURN ===")
    briefing = _facts(prompt)
    tail = prompt.partition(LETTERS_HEAD)[2]
    return two.TurnFacts(
        turn=briefing["turn"], briefing=briefing,
        memory=json.JSONDecoder().raw_decode(before_memory[1].lstrip())[0],
        ruler=ruler.strip(), rules=[line for line in rules.splitlines() if line.strip()],
        ascii_map=prompt.partition(MAP_HEAD)[2].partition(LETTERS_HEAD)[0],
        recipients=tail.partition("(one of: ")[2].partition(")")[0].split(", ") if tail else [],
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("label")
    ap.add_argument("--faction")
    ap.add_argument("--turns")
    ap.add_argument("--model", default="claude-sonnet-5-6")
    ap.add_argument("--thinking", default="low")
    ap.add_argument("--gold-share", type=float, default=0.75)
    ap.add_argument("--arm", default="two_part")
    ap.add_argument("--workers", type=int, default=2, help="Turns played at the same time (same number of calls).")
    ap.add_argument("--dump", type=Path)
    args = ap.parse_args()
    turns = {int(t) for t in args.turns.split(",")} if args.turns else None
    out = RUNS_ROOT / args.label / "replay_plans.jsonl"
    jobs = [(key, item) for key, item in first_prompts(args.label).items()
            if item.get("early_prompt") and args.faction in (None, key[0]) and (not turns or key[1] in turns)]

    def play(job: tuple[tuple[str, int], dict]) -> None:
        (faction, turn), item = job
        early, live = recorded_facts(item["early_prompt"]), recorded_facts(item["prompt"])
        personality = item["system"].partition("\n\n")[2].partition(RULES_HEAD)[0]
        system = two.build_system_prompt(personality, max_steps=3)
        gold = int(early.briefing["our_faction"]["treasury"] * args.gold_share)
        first = two.build_economy_prompt(early, gold=gold, gold_share=args.gold_share)
        row = {"arm": args.arm, "faction": faction, "turn": turn, "repeat": 1}

        def second_prompt(economy: dict) -> tuple[str, list]:
            kept, skipped = _drop_unlisted_builds(two.part_orders(economy["orders"], economy=True), live.briefing)
            treasury = live.briefing["our_faction"]["treasury"]
            limit = int(treasury * args.gold_share)
            paid, waiting = [], []
            for order in kept:
                if two.spent_gold([*paid, order], live.briefing) <= limit:
                    paid.append(order)
                else:
                    waiting.append(order)
            left = treasury - two.spent_gold(paid, live.briefing)
            return two.build_military_prompt(live, gold=left, sent=paid, skipped=skipped, waiting=waiting, part_one=early), paid

        if args.dump:
            args.dump.mkdir(parents=True, exist_ok=True)
            for name, text in (("system", system), ("part1", first), ("part2", second_prompt({"orders": []})[0])):
                (args.dump / f"{faction}_{turn}_{name}.txt").write_text(text, encoding="utf-8")
            print(faction, turn, "system", len(system), "part1", len(first), "part2", len(second_prompt({"orders": []})[0]),
                  "| normal:", len(item["system"]), len(item["prompt"]))
            return
        session = ClaudeSession(model=args.model, thinking=args.thinking, timeout=300, system_prompt=system)
        try:
            session.prestart()
            time.sleep(2.0)
            started = time.monotonic()
            economy = extract_json_object(session.ask(first))
            row["part1_seconds"], row["part1_usage"] = round(time.monotonic() - started, 2), session.last_usage or {}
            question, paid = second_prompt(economy)
            started = time.monotonic()
            military = extract_json_object(session.ask(question))
            row["seconds"], row["usage"] = round(time.monotonic() - started, 2), session.last_usage or {}
            row["plan"] = {**two.join_parts(economy, paid, military),
                           "diplomatic_messages": [*(economy.get("diplomatic_messages") or []), *(military.get("diplomatic_messages") or [])]}
            row.update(orders=len(row["plan"]["orders"]), unknown_ids=0, part1=economy, part2=military,
                       skipped=len(economy["orders"]) - len(paid),
                       wrong_part=len(economy["orders"]) - len(two.part_orders(economy["orders"], economy=True))
                       + len(two.part_orders(military["orders"], economy=True)))
        except Exception as exc:  # noqa: BLE001 - one failed call must not end the comparison
            row["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            session.close()
        with out.open("a", encoding="utf-8") as sink:
            sink.write(json.dumps(row, ensure_ascii=False) + "\n")
        print({k: v for k, v in row.items() if k not in ("plan", "part1", "part2")}, flush=True)

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        list(pool.map(play, jobs))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
