# Manual Live Testing (Opt-In Fallback: Assistant Hand-Plays Turns)

> [!WARNING]
> **THIS IS NOT THE STANDARD WAY TO RUN LIVE TESTS.**
> For normal live campaign testing with real LLM CLIs (`agy`, `codex`, `claude`) running unattended in 5-turn blocks, **always follow [`docs/agents/HOW_TO_RUN_LIVE_TESTS.md`](HOW_TO_RUN_LIVE_TESTS.md)**.
>
> Use this manual mode **only** when the user explicitly asks an assistant to act as the faction planner by hand (`plans/NNN.json`, blocking real model CLIs) to step through a single-turn bug without spending CLI quota. Even then, on Windows run Python directly (`python run_live.py ...`) — **do not use Computer Use, screenshots, or `.bat` files**.

How to run a hand-driven in-game test where a person or an assistant writes each faction plan by hand instead of a model CLI. Everything except the planner is the real pipeline: briefing, validator, writer, readback, watcher. First used on 1 Dec 2026 for directed movement; results are in `docs/agents/experiment-log.md`. A worked example is in `campaign_data/claude_movement_live/`.

## How the pieces talk
- The game and Python exchange plain files in this repo.
  - Read: Python writes `state_reader/request.txt`, the game answers in `state_reader/state.json`.
  - Write: Python writes `state_writer/command.json`, the game answers in `state_writer/result.json` (and `state_writer/results/`, which is large: do not glob it).
- So anything that can read and write these files can drive the game. No screenshot is needed (the game window may be black for screen tools anyway).
- Only Windows can start processes that talk to the game. A Linux shell that sees the files through a mount can read and write them, but cannot start `Attila.exe` or Windows Python.
- `ai_agent/faction_ai/watch_turns.py` holds a watched faction at `FactionAboutToEndTurn`, builds the prompt, calls the planner, executes, reads back and releases the turn.

## Files in `campaign_data/claude_movement_live/`
| File | Purpose |
| --- | --- |
| `run_live.py` | Harness. Replaces `TurnSession` with a file-based `ManualSession`, blocks real LLM providers, runs `watch_turns` for one faction turn. |
| `START_ATTILA_TEST.bat` | *Legacy historical file — do not use on Windows;* launch via `python -m game_controler.start_game_continue.launch_continue` instead. |
| `RUN_HARNESS_DIRECTED.bat` | *Legacy historical file — do not use on Windows;* run `python campaign_data/claude_movement_live/run_live.py` directly instead. |
| `prompts/NNN.txt` | Each prompt the harness saved, numbered across runs. |
| `plans/NNN.json` | The plan you write for prompt NNN. |
| `pending.json` | Metadata (`seq`, `turn`, `faction`) of the prompt waiting for a plan. |
| `logs/harness.jsonl`, `logs/final.json` | Events and the last run's turn result (valid and rejected orders). |
| `backups/`, `hashes_before.txt` | Original `auto_save.save`, `Quick Save.save`, `used_mods.txt` and source checkpoint with SHA-256. |

## Procedure
1. **Pick a checkpoint and copy it.** Never play the original. Copy e.g. `campaign_data/stress30_v2/checkpoints/turn_026.save` to `%APPDATA%\The Creative Assembly\Attila\save_games\<NEW_NAME>.save` (it must be an England-player phase). Record the source hash.
2. **Protect user files.** Copy `auto_save.save`, `Quick Save.save` and `<ATTILA_GAME_ROOT>\used_mods.txt` (where `<ATTILA_GAME_ROOT>` is your Steam `Total War Attila` directory) into the run folder and hash them. The game overwrites `auto_save.save` on End Turn.
3. **Update the bridge while Attila is closed.** Installed Lua copies had drifted from the repo. Run `python state_writer/install.py --install --lua-only --with-state-reader` (also works from a Linux shell with `--game-root <mounted game folder>`). Compare SHA-256 of `state_writer/scripting.lua` and `state_reader/scripting.lua` with the copies under `data/campaigns/main_attila/mods/`. The native `state_writer.dll` hash matched the repo build.
4. **Offline check first.** `python -B -m unittest discover -s tests -p test_directed_movement.py -v`. To inspect a prompt without the game: `run_faction_turn(..., no_ai=True, refresh_state=False, execute=False, directed_movement=True)` on an archived snapshot (terrain cache in `ai_agent/faction_ai/cache/`).
5. **Start the game (Windows Python — no `.bat` or File Explorer needed).** Launch via `python -m game_controler.start_game_continue.launch_continue --save <NEW_NAME>.save --clear-stale-command --timeout 150` and wait until `state_reader/state.json` confirms `turn` equal to the checkpoint turn and `is_player_turn: true`.
6. **Start the harness (Windows Python).** Run `python campaign_data/claude_movement_live/run_live.py --faction mk_fact_hungary --directed --end-player-turn --max-turns 1 --max-steps 5`. It connects, arms the hold for the watched faction, then ends England's turn itself (`--end-player-turn`, three attempts so the end-turn warning gets confirmed) and declines diplomacy popups (`auto_diplomacy="decline"`). One run handles one watched-faction turn (`--max-turns 1`). Drop `--directed` to test `directed_movement=False`. Check that exactly one run is active.
7. **Wait for the prompt.** Poll for `prompts/NNN.txt` (a full round of AI factions can take a few minutes). `pending.json` gives the sequence number, turn and faction.
8. **Read it like a model would.** Read the whole prompt: rules, memory, briefing JSON, ASCII map. Decide orders only from what is there.
9. **Write the plan** to `plans/NNN.json`:
   ```json
   {"_expect": {"turn": 27, "faction": "mk_fact_hungary"},
    "thought_summary": "...",
    "orders": [{"type": "enter_settlement", "cqi": 1479, "target_region_key": "att_reg_pannonia_sirmium"}],
    "memory_update": {"current_goal": "...", "plan_notes": "..."}}
   ```
   `_expect` is checked against the prompt (the harness refuses a plan for another turn or faction). Follow-up steps (`STEP DELTA` prompts, shown as `turn: null`) get their own numbers; answer with `"orders": []` when nothing more is needed. Write the plan only after reading the prompt; the harness waits up to 30 minutes.
10. **Read the real outcome** after the turn is released and the game is back at the player's turn: `python - <<EOF` with `from game_controler.start_game_continue import launch_continue as lc; lc.read_campaign_state(timeout_s=20, focus_factions=['mk_fact_hungary'])` and check position, `in_settlement`, `movement_percent` (percent spent). A writer `queued`/`executed` only proves dispatch. Do not read `state_writer/result.json` for outcomes; the watcher also polls it.
11. **Repeat** from step 6 for the next turn. Remembered goals live in `memory/<faction>.json` (`_movement_goals`) and show up as `ongoing_marches` in the briefing.
12. **Clean up.** Restore `auto_save.save` from the backup and verify the hash; confirm `Quick Save.save` and `used_mods.txt` are unchanged; close Attila; delete the disposable save; make sure no hold is left armed. Record results in `docs/agents/experiment-log.md` with prompts, plans and receipts as evidence.

## Useful one-off commands (file channel)
Never run them while a harness is active unless you wait for the command slot as below.
```python
import sys; sys.path.insert(0, "state_writer"); sys.path.insert(0, ".")
import write as sw
cmd = sw.build_command([{"type": "end_turn", "confirm_warning": True}], turn_phase="immediate")
sw.wait_for_command_slot(sw.DEFAULT_COMMAND_PATH, timeout_s=20.0, next_command_id=cmd["command_id"])
sw.write_command(cmd, sw.DEFAULT_COMMAND_PATH)
res = sw.wait_for_result(cmd["command_id"], sw.DEFAULT_RESULT_PATH, timeout_s=30.0)
```
- Confirm the "end turn" warning: `{"type": "end_turn", "confirm_warning": true}` when `blocking_ui` contains `end_turn_warning`.
- Clear a diplomacy popup: `{"type": "respond_diplomacy", "choice": "decline"}`.
- Current phase: `result.json` → `after.turn_number`, `active_faction`, `active_phase`, `blocking_ui`.

## Gotchas learned
- On Windows, run `launch_continue` and `run_live.py` directly from Python — never use Computer Use, screenshots, File Explorer double-clicks, or `.bat` wrappers. (If an agent is running inside a Linux VM container without a Windows shell, stop and ask the user to run the Windows Python command rather than clicking icons via Computer Use.)
- The first End Turn only opens the warning popup; the second call with `confirm_warning` confirms it.
- An unanswered diplomacy popup stalls the AI turn order.
- Coordinates in orders are map tiles (x east, y north). Plans must use `cqi` and region keys exactly as in the briefing.
- Hungary in this checkpoint has zero treasury and strength fell about 6–8 points per turn even in cities; ignore that when judging movement.
- `settlement_not_entered` with 0 AP left used to trigger `stuck_move`; fixed on 1 Dec 2026 (see experiment log).

## Scope of the 1 Dec manual-mode session
That manual session did not exercise real model CLIs (`--agent codex|agy|claude`), long unattended runs, or `directed_movement=False` (those were later verified through automated live tests; see `experiment-log.md`).
