"""LLM vs LLM: one model commands an allied army, another the enemy army, in the same battle.

    python -m ai_agent.battle_ai.run_versus --agent-a claude --model-a haiku --agent-b claude --model-b haiku

Default spec (battle_bridge/specs/versus_ally_vs_enemy.json, deployment on): the player's alliance holds
only the general (1.1.1, teleported to a corner during deployment and halted there) plus an allied
faction's army (1.2, model A); the enemy army (2.1) is model B. Both loops run at once; battle speed is
not changed (two loops changing it would fight each other). Logs: runtime/versus_a.jsonl, versus_b.jsonl.
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from ai_agent.battle_ai.run_battle import SYSTEM_PROMPT, run_loop  # noqa: E402
from ai_agent.faction_ai.planner import TurnSession  # noqa: E402
from battle_bridge import client  # noqa: E402
from battle_bridge import launch_battle as lb  # noqa: E402

RT = client.RUNTIME_DIR


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", default=str(REPO / "battle_bridge/specs/versus_ally_vs_enemy.json"))
    for side in ("a", "b"):
        ap.add_argument(f"--agent-{side}", default="claude", choices=["claude", "codex", "agy", "ollama"])
        ap.add_argument(f"--model-{side}", default=None)
        ap.add_argument(f"--thinking-{side}", default=None)
    ap.add_argument("--side-a", default="1.2", help="alliance.army for model A (default: the ally)")
    ap.add_argument("--side-b", default="2.1", help="alliance.army for model B (default: the enemy)")
    ap.add_argument("--general", default="1.1.1", help="player general parked in a corner, or 'none'")
    ap.add_argument("--corner", default="-850,-850", help="x,z for the general")
    ap.add_argument("--interval", type=float, default=10.0)
    ap.add_argument("--max-rounds", type=int, default=40)
    ap.add_argument("--timeout", type=float, default=90.0)
    args = ap.parse_args()

    results: dict[str, dict] = {}
    with lb.launched(lb.battle_xml(args.spec)) as battle:
        if args.general != "none":  # place during deployment (XML positions get clamped), then hold
            x, z = args.corner.split(",")
            print(json.dumps({"general": client.send("teleport", args.general, x, z, "45")}), flush=True)
        print(json.dumps({"start_battle": client.start_battle()}), flush=True)
        if args.general != "none":
            client.send("halt", args.general)
        stop = threading.Event()

        def side(label: str, spec: str, agent: str, model: str | None, thinking: str | None) -> None:
            alliance, army = (int(x) for x in spec.split("."))
            log = RT / f"versus_{label}.jsonl"
            log.unlink(missing_ok=True)
            try:
                with TurnSession(agent=agent, model=model, thinking=thinking, timeout=args.timeout,
                                 system_prompt=SYSTEM_PROMPT, steps_budget=args.max_rounds + 2) as session:
                    results[label] = run_loop(session, interval_s=args.interval, max_rounds=args.max_rounds,
                                              think_speed=None, proc=battle.proc, own_alliance=alliance,
                                              own_army=army, log_path=log, stop=stop, label=label)
            except Exception as exc:  # one side failing must not leave the other running blind
                results[label] = {"stop": "error", "error": f"{type(exc).__name__}: {exc}"}
            finally:
                stop.set()

        threads = [threading.Thread(target=side, args=("a", args.side_a, args.agent_a, args.model_a, args.thinking_a)),
                   threading.Thread(target=side, args=("b", args.side_b, args.agent_b, args.model_b, args.thinking_b))]
        for t in threads:
            t.start()
            time.sleep(2)  # stagger the first prompts
        for t in threads:
            t.join()
        final = client.read_state(RT) or {}
        general = next((u for u in client.units(final) if u["id"] == args.general), None)
        print(json.dumps({"results": results, "standing": client.standing(final),
                          "general": general and {"pos": general["pos"], "men": general["men"]}}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
