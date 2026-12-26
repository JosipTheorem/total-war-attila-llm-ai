"""Ask several models the same recorded turn prompt, then have a judge score the plans blind (no game needed).

    python campaign_data/live_test/replay_models.py ask <run label> --turns 95,97 [--arms model:effort,...] [--repeats 2]
    python campaign_data/live_test/replay_models.py review <run label> --arms model:effort:style,...
    python campaign_data/live_test/replay_models.py judge <run label> [--judge model:effort] [--passes 2]
    python campaign_data/live_test/replay_models.py report <run label>

Prompts come from the run's turn-audit.jsonl. Uses the normal Claude app login and the plan's quota.
`review` needs a shadow run: it repeats draft + review from the recorded early and real prompts. Styles: "patch" returns
only changes to the draft, "full" writes the final plan anew, knowing the draft and the changes.
"Shadow" plans of the same turns (draft, reviewed draft, played plan) can be judged along with --with-shadow.
Results: runs/<label>/replay_plans.jsonl and replay_scores.jsonl.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from read_compact_prompt import expand_facts  # noqa: E402
from ai_agent.claude_agent.client import ClaudeSession  # noqa: E402
from ai_agent.faction_ai.plan_ahead import apply_review, build_review_prompt, diff_view, is_drift  # noqa: E402
from ai_agent.faction_ai.planner import extract_json_object  # noqa: E402

RUNS_ROOT = Path(__file__).resolve().parent / "runs"
ARMS = "claude-opus-5-6:low,claude-sonnet-5-6:medium,claude-sonnet-5-6:low,claude-sonnet-5-5:medium,claude-sonnet-5-5:low"
KEY_FIELDS = ("cqi", "target_cqi", "region_key", "target_region_key", "unit_key", "building_key", "target_faction_key")
JUDGE_SYSTEM = (
    "You are an expert Total War: ATTILA campaign player who grades turn plans. You get the rules and briefing one "
    "faction's planner received, then several plans for that same turn, written independently and listed in random "
    "order. Grade how good each plan is for the faction: does it use good attack chances, avoid bad fights, protect "
    "threatened cities, use idle armies, spend the treasury sensibly, follow the strategic plan while it makes sense, "
    "handle diplomacy, and follow the stated order rules. Check claims against the briefing. Length and wording do "
    "not matter. Do not guess who wrote a plan."
)


def _read(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def first_prompts(label: str) -> dict[tuple[str, int], dict[str, Any]]:
    """The full step-1 prompt of every recorded turn."""
    found: dict[tuple[str, int], dict[str, Any]] = {}
    with (RUNS_ROOT / label / "turn-audit.jsonl").open(encoding="utf-8") as fh:
        for line in fh:
            row = json.loads(line)
            key = (str(row.get("faction_key")), int(row.get("turn") or 0))
            if row["event"] == "model_request" and row.get("step") == 1 and row.get("round") == 1:
                found.setdefault(key, {"system": row.get("system_prompt") or "", "prompt": row["prompt"]})
            elif row["event"] == "model_result" and row.get("step") == 1 and row.get("round") == 1 and key in found:
                found[key].setdefault("played", row["plan"])
            elif row["event"] == "shadow_review" and key in found:
                found[key].update(draft=row["draft_plan"], reviewed=row.get("merged"), early_prompt=row["draft_prompt"])
    return found


def _ask(model: str, effort: str, system: str, prompt: str, timeout: float) -> dict[str, Any]:
    row: dict[str, Any] = {}
    session = ClaudeSession(model=model, thinking=effort, timeout=timeout, system_prompt=system)
    try:
        session.prestart()
        time.sleep(2.0)  # app start-up is not part of the measurement, as in the game
        started = time.monotonic()
        row["reply"] = session.ask(prompt)
        row["seconds"] = round(time.monotonic() - started, 2)
        row["usage"] = session.last_usage or {}
        row["system_prompt_used"] = session.supports_custom_system_prompt
    except Exception as exc:  # noqa: BLE001 - one failed call must not end the comparison
        row["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        session.close()
    return row


def _facts(prompt: str) -> dict[str, Any]:
    """The briefing inside a recorded prompt, as structured data (short text is expanded)."""
    found, start, decoder = [], 0, json.JSONDecoder()
    while (start := prompt.find("\n{", start)) != -1:
        try:
            value, length = decoder.raw_decode(prompt[start + 1:])
            found.append(value)
            start += length
        except ValueError:
            start += 2
    return expand_facts(max(found, key=lambda v: len(json.dumps(v))))


def _drop_unlisted_builds(orders: list[dict[str, Any]], facts: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    listed = {(reg.get("key"), str(opt.get("slot_index")), opt.get("building_key"))
              for reg in facts["our_faction"].get("regions") or [] for opt in reg.get("build_options") or []}
    listed |= {(o.get("region_key"), str(o.get("slot_index")), o.get("building_key"))
               for o in (facts["our_faction"].get("interior_summary") or {}).get("top_interior_upgrades") or []}
    def bad(o: dict[str, Any]) -> bool:
        return o.get("type") == "construct_building" and (
            o.get("region_key"), str(o.get("slot_index")), o.get("building_key")) not in listed
    return [o for o in orders if not bad(o)], [{"order": o, "reason": "not in build_options now"} for o in orders if bad(o)]


FULL_STYLE = (
    "\n\nInstead of patching the draft, now write your final plan for this turn: the complete usual JSON with every order "
    "you want sent. Reuse what still fits from the draft."
)


def review(args: argparse.Namespace) -> None:
    prompts = {k: v for k, v in first_prompts(args.label).items() if v.get("early_prompt")}
    turns = {int(t) for t in args.turns.split(",")} if args.turns else {t for _, t in prompts}
    jobs = [(rep, key, arm) for rep in range(1, args.repeats + 1) for key in prompts if key[1] in turns
            for arm in args.arms.split(",")]

    def work(rep: int, key: tuple[str, int], arm: str) -> dict[str, Any]:
        model, effort, style = arm.split(":")
        item, row = prompts[key], {"arm": arm, "faction": key[0], "turn": key[1], "repeat": rep}
        session = ClaudeSession(model=model, thinking=effort, timeout=args.timeout, system_prompt=item["system"])
        try:
            started = time.monotonic()
            draft = extract_json_object(session.ask(item["early_prompt"]))
            row["draft_seconds"] = round(time.monotonic() - started, 2)
            live = _facts(item["prompt"])
            kept, invalid = _drop_unlisted_builds(draft["orders"], live)
            question = build_review_prompt(diff_view(_facts(item["early_prompt"]), live, is_drift), invalid)
            started = time.monotonic()
            answer = extract_json_object(session.ask(question + (FULL_STYLE if style == "full" else "")))
            row["seconds"] = round(time.monotonic() - started, 2)
            row["usage"] = session.last_usage or {}
            row["plan"] = answer if style == "full" else apply_review({**draft, "orders": kept}, answer)
            row["orders"], row["unknown_ids"] = len(row["plan"]["orders"]), 0
        except Exception as exc:  # noqa: BLE001
            row["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            session.close()
        return row

    print(f"{len(jobs)} draft + review sessions")
    _run_all(jobs, work, RUNS_ROOT / args.label / "replay_plans.jsonl", args.workers)


def _run_all(jobs: list[tuple], work, out: Path, workers: int) -> None:
    with ThreadPoolExecutor(max_workers=workers) as pool, out.open("a", encoding="utf-8") as sink:
        for row in pool.map(lambda job: work(*job), jobs):
            sink.write(json.dumps(row, ensure_ascii=False) + "\n")
            sink.flush()
            print({k: v for k, v in row.items() if k not in ("reply", "usage", "plan", "notes")}, flush=True)


def ask(args: argparse.Namespace) -> None:
    prompts = first_prompts(args.label)
    turns = {int(t) for t in args.turns.split(",")} if args.turns else {t for _, t in prompts}
    jobs = [(rep, key, arm) for rep in range(1, args.repeats + 1) for key in prompts if key[1] in turns
            for arm in args.arms.split(",")]

    def work(rep: int, key: tuple[str, int], arm: str) -> dict[str, Any]:
        model, effort = arm.split(":")
        row = {"arm": arm, "faction": key[0], "turn": key[1], "repeat": rep,
               **_ask(model, effort, prompts[key]["system"], prompts[key]["prompt"], args.timeout)}
        if "reply" in row:
            try:
                row["plan"] = extract_json_object(row["reply"])
                row["orders"] = len(row["plan"]["orders"])
                row["unknown_ids"] = sum(
                    any(not re.search(rf"(?<!\w){re.escape(str(o[k]))}(?!\w)", prompts[key]["prompt"])
                        for k in KEY_FIELDS if o.get(k) not in (None, ""))
                    for o in row["plan"]["orders"] if isinstance(o, dict))
            except ValueError as exc:
                row["error"] = str(exc)
        return row

    print(f"{len(jobs)} calls")
    _run_all(jobs, work, RUNS_ROOT / args.label / "replay_plans.jsonl", args.workers)


def judge(args: argparse.Namespace) -> None:
    prompts = first_prompts(args.label)
    entries: dict[tuple[str, int], list[tuple[str, dict[str, Any]]]] = {}
    for row in _read(RUNS_ROOT / args.label / "replay_plans.jsonl"):
        if row.get("plan"):
            entries.setdefault((row["faction"], row["turn"]), []).append((row["arm"], row["plan"]))
    if args.with_shadow:
        for key, item in prompts.items():
            for name in ("played", "draft", "reviewed"):
                if item.get(name) and item.get("draft"):
                    entries.setdefault(key, []).append((name, item[name]))
    model, effort = args.judge.split(":")
    jobs = [(number, key) for number in range(1, args.passes + 1) for key in entries]

    def work(number: int, key: tuple[str, int]) -> dict[str, Any]:
        plans = list(entries[key])
        random.Random(f"{key}{number}").shuffle(plans)
        shown = "\n\n".join(
            f"=== PLAN {i} ===\n" + json.dumps({k: p.get(k) for k in ("orders", "diplomatic_messages") if p.get(k)},
                                               ensure_ascii=False, separators=(",", ":"))
            for i, (_, p) in enumerate(plans, 1))
        prompt = (
            f"=== ORDER RULES THE PLANNER HAD ===\n{prompts[key]['system']}\n\n=== BRIEFING ===\n{prompts[key]['prompt']}"
            f"\n\n{shown}\n\nGrade all {len(plans)} plans from 0 (harmful) to 10 (excellent), using the whole scale. "
            'Return ONLY JSON: {"plans":[{"plan":1,"score":0,"worst_mistake":"short, or empty"}]}'
        )
        row = {"judge": args.judge, "pass": number, "faction": key[0], "turn": key[1],
               **_ask(model, effort, JUDGE_SYSTEM, prompt, args.timeout)}
        try:
            text = row["reply"]
            found = json.loads(text[text.find("{"):text.rfind("}") + 1])["plans"]
            row["scores"] = [[plans[g["plan"] - 1][0], g["score"], g.get("worst_mistake")] for g in found]
        except (KeyError, ValueError, IndexError, TypeError) as exc:
            row.setdefault("error", repr(exc))
        return row

    print(f"{len(jobs)} judge calls")
    _run_all(jobs, work, RUNS_ROOT / args.label / "replay_scores.jsonl", args.workers)


def report(args: argparse.Namespace) -> None:
    plans = _read(RUNS_ROOT / args.label / "replay_plans.jsonl")
    scores: dict[str, list[float]] = {}
    relative: dict[str, list[float]] = {}
    for row in _read(RUNS_ROOT / args.label / "replay_scores.jsonl"):
        if not row.get("scores"):
            continue
        mean = statistics.mean(s for _, s, _ in row["scores"])
        for arm, score, _ in row["scores"]:
            scores.setdefault(arm, []).append(score)
            relative.setdefault(arm, []).append(score - mean)
    print(f"{'arm':28} {'n':>3} {'median s':>9} {'out tok':>8} {'orders':>7} {'bad ids':>8} {'errors':>7} {'score':>6} {'vs mean':>8}")
    for arm in dict.fromkeys([r["arm"] for r in plans] + list(scores)):
        rows = [r for r in plans if r["arm"] == arm]
        good = [r for r in rows if r.get("plan")]
        med = (lambda get: statistics.median(get(r) for r in good)) if good else (lambda get: 0)
        print(f"{arm:28} {len(rows):>3} {med(lambda r: r['seconds']):>9.1f} "
              f"{med(lambda r: r['usage'].get('output_tokens') or 0):>8.0f} {med(lambda r: r['orders']):>7.0f} "
              f"{sum(r['unknown_ids'] for r in good):>8} {len(rows) - len(good):>7} "
              f"{statistics.mean(scores[arm]) if arm in scores else float('nan'):>6.2f} "
              f"{statistics.mean(relative[arm]) if arm in relative else float('nan'):>+8.2f}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=("ask", "review", "judge", "report"))
    ap.add_argument("label")
    ap.add_argument("--turns", help="Comma-separated campaign turns (default: all recorded).")
    ap.add_argument("--arms", default=ARMS)
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--judge", default="claude-opus-5-6:medium")
    ap.add_argument("--passes", type=int, default=1)
    ap.add_argument("--with-shadow", action="store_true")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--timeout", type=float, default=300.0)
    args = ap.parse_args()
    {"ask": ask, "review": review, "judge": judge, "report": report}[args.action](args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
