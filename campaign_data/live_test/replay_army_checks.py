"""Repeat the recorded army checks of an "early" run with the full and with the shortened change list (no game needed).

    python campaign_data/live_test/replay_army_checks.py <run label> --dump DIR          # only write both prompts
    python campaign_data/live_test/replay_army_checks.py <run label> --faction KEY [--arms full,short] [--workers 2]

The model gets the recorded draft prompt, its recorded draft and then the check. Uses the normal Claude login.
Results: runs/<label>/replay_army_checks.jsonl. The view at the turn is rebuilt from the draft view plus the recorded
changes, so distances of moved armies are measured to own places with known coordinates only.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO_ROOT), str(Path(__file__).resolve().parent)]

from replay_models import RUNS_ROOT, _facts  # noqa: E402
from ai_agent.claude_agent.client import ClaudeSession  # noqa: E402
from ai_agent.faction_ai.change_filter import army_changes  # noqa: E402
from ai_agent.faction_ai.planner import extract_json_object  # noqa: E402
from ai_agent.faction_ai.early_turn import _military_view  # noqa: E402

CHANGES_HEAD = "=== CHANGES SINCE YOUR DRAFT ===\n"
MEMORY_HEAD = "=== YOUR MEMORY FROM PREVIOUS TURNS ==="


def apply_changes(old: Any, delta: Any) -> Any:
    """Undo plan_ahead.diff_view: the old view with the recorded changes put in."""
    if isinstance(old, list) and isinstance(delta, dict) and set(delta) <= {"new", "gone", "changed"}:
        if all(isinstance(i, str) for i in old):
            return [i for i in old if i not in (delta.get("gone") or [])] + list(delta.get("new") or [])
        field = "cqi" if old and "cqi" in old[0] else "key"
        changed = {row[field]: row for row in delta.get("changed") or []}
        kept = [apply_changes(r, changed[r[field]]) if r[field] in changed else r
                for r in old if r[field] not in (delta.get("gone") or [])]
        return kept + list(delta.get("new") or [])
    if isinstance(old, dict) and isinstance(delta, dict):
        out = copy.deepcopy(old)
        if "x" in delta or "y" in delta:
            out.pop("dist", None)
        for key, value in delta.items():
            if value is None:
                out.pop(key, None)
            else:
                out[key] = apply_changes(old.get(key), value)
        return out
    return delta


def load_checks(label: str) -> list[dict[str, Any]]:
    rows = [json.loads(line) for line in (RUNS_ROOT / label / "turn-audit.jsonl").open(encoding="utf-8")]
    drafts = {(r["faction_key"], r["turn"]): r for r in rows if r["event"] == "early_draft"}
    answers = {(r["faction_key"], r["turn"]): r for r in rows if r["event"] == "model_result" and r.get("step") == 1}
    out = []
    for row in rows:
        key = (row.get("faction_key"), row.get("turn"))
        if row["event"] != "model_request" or row.get("step") != 1 or key not in drafts or CHANGES_HEAD not in row["prompt"]:
            continue
        draft = drafts[key]
        head, _, tail = row["prompt"].partition(CHANGES_HEAD)
        changes = json.JSONDecoder().raw_decode(tail)[0]
        view = _facts(draft["prompt"])
        memory = json.JSONDecoder().raw_decode(draft["prompt"].split(MEMORY_HEAD, 1)[1].lstrip())[0]
        before = {**_military_view(view, draft["army_gold"]), "your_memory": memory}
        now = apply_changes(before, {k: v for k, v in changes.items() if k in before})
        short, left_out = army_changes(changes, before, now, draft["plan"])
        text = head + CHANGES_HEAD + json.dumps(short, ensure_ascii=True, separators=(",", ":"))
        if left_out:
            text += "\n\nMinor or far-away changes are left out for: " + ", ".join(left_out)
        out.append({"faction": key[0], "turn": key[1], "system": row.get("system_prompt") or "", "draft_prompt": draft["prompt"],
                    "draft": draft["plan"], "full": row["prompt"], "short": text, "played": answers.get(key, {}).get("plan")})
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("label")
    ap.add_argument("--faction")
    ap.add_argument("--arms", default="full,short")
    ap.add_argument("--model", default="claude-sonnet-5-6")
    ap.add_argument("--thinking", default="low")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--dump", type=Path)
    args = ap.parse_args()
    checks = [c for c in load_checks(args.label) if args.faction in (None, c["faction"])]
    if args.dump:
        args.dump.mkdir(parents=True, exist_ok=True)
        for c in checks:
            for arm in ("full", "short"):
                (args.dump / f"{c['faction'][9:16]}_{c['turn']}_{arm}.txt").write_text(c[arm], encoding="utf-8")
            print(c["faction"], c["turn"], "full", len(c["full"]), "short", len(c["short"]))
        return 0

    sink_lock = threading.Lock()

    def ask(job: tuple[dict[str, Any], str]) -> None:
        check, arm = job
        row: dict[str, Any] = {"arm": arm, "faction": check["faction"], "turn": check["turn"]}
        session = ClaudeSession(model=args.model, thinking=args.thinking, timeout=200, system_prompt=check["system"])
        try:
            session.prestart()
            time.sleep(2.0)
            started = time.monotonic()
            reply = session.ask(
                f"{check['draft_prompt']}\n\n=== YOU ANSWERED WITH THIS DRAFT ===\n"
                f"{json.dumps(check['draft'], ensure_ascii=False, separators=(',', ':'))}\n\n{check[arm]}")
            row.update(seconds=round(time.monotonic() - started, 2), usage=session.last_usage or {}, answer=extract_json_object(reply))
        except Exception as exc:  # noqa: BLE001 - one failed call must not end the comparison
            row["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            session.close()
        with sink_lock:
            with (RUNS_ROOT / args.label / "replay_army_checks.jsonl").open("a", encoding="utf-8") as sink:
                sink.write(json.dumps(row, ensure_ascii=False) + "\n")
        usage = row.get("usage") or {}
        print(check["faction"][9:16], check["turn"], arm, row.get("seconds"), "output", usage.get("output_tokens"),
              "thinking", usage.get("thinking_tokens"), row.get("error", ""), flush=True)

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        list(pool.map(ask, [(c, arm) for c in checks for arm in args.arms.split(",")]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
