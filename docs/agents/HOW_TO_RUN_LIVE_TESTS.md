# How to Run Live Tests in Total War: ATTILA (Canonical Guide)

This is the **single source of truth** for running live in-game LLM tests in **Total War: ATTILA** (Medieval Kingdoms 1212 AD, Vanilla ATTILA, and Dawnless Days / LotR).

---

## Hard Rules — Read Before Doing Anything

1. **NEVER use Computer Use, screenshots, mouse clicking, or File Explorer** to launch or drive Attila tests. Everything is controlled programmatically over plain-file IPC (`state_writer` + `state_reader` + `launch_continue` + `end_turn` + `watch_turns`).
2. **NEVER create `.bat` files on Windows.** If you have a Windows shell (PowerShell / CMD), run Python directly (`python campaign_data/.../run_*.py ...`). One Python process launches `Attila.exe`, runs `watch_turns` in a background thread, steps `end_turn`, collects logs/checkpoints, and cleans up on exit.
3. **NEVER replace real LLM CLIs with manual hand-written JSON plans** (`ManualSession` / `plans/NNN.json`) unless the user explicitly asks you to play the faction yourself without model calls. Standard live testing always runs real official CLIs (`agy`, `codex`, `claude`) through `watch_turns`.
4. **The game runs silently in the background — no visible screen or sound is needed.** Do not try to bring Attila to the foreground, take screenshots of the game, or click UI buttons on screen.

---

## Planning a Test From the User's Request

The user describes *what* to test (e.g. "compare native vs. LLM England over 50 turns", "check whether Ollama plays sensibly", "measure speed with 5 factions"). Turn that into runs yourself:

1. **Pick the runs.** One run = one save + one observer + the factions to play. For a comparison, run each variant from the **same base save and observer**, changing only one thing (native vs. LLM, model A vs. B, a setting on vs. off). Use `--native` for the native-AI baseline. Use `--dry-run` to confirm every run before launching.
2. **Pick saves and factions.** The observer is the save's human faction and is kept at peace; it can never be an LLM faction. To let the LLM play a faction that is the human in the usual save, use a save where another faction is human. If a needed save is missing, ask the user; do not substitute silently.
3. **Settings.** Use the app's defaults unless the user says otherwise: `--plan-ahead early` on, movement goals on, `auto` imperial mode, `llm` construction, re-plans 3, strategic review every 3 turns, 3-turn rolling sessions, compact prompts, and settle checks on. Use the AI app, model and thinking level the user names; if none was named, ask before spending quota.
4. **Run in 5-turn blocks** (`--fresh` for the first block, then `--restore-latest`), up to the requested length with `--target-turn`. Use `--export-final-save` (with clear names, e.g. `COMPARE_<run>_T50.save`) when the user wants to inspect results in the game.
5. **Stop and report, do not push on, if:** the AI app hits a quota or usage limit or several LLM turns in a row fail (they fall back to native AI and invalidate the run), the same crash or stuck End Turn repeats, or protected files are not restored with `sha256_ok=True`.
6. **Analyse from the run's own files only** (Step 4 below): snapshots for outcomes (regions, armies, units, treasury, wars, allies, trade), `turn_logs.jsonl` for decisions and errors, `turn-audit.jsonl` for exact prompts and replies, `turn-timing.jsonl` for speed and token usage (only some apps report tokens). Back every claim with turn numbers and data; label interpretations as such; say when one run per side is only an indication. When evaluating LLM play, cover bugs, passive or "brain-dead" behaviour (idle armies, repeated rejected orders, unused money), biggest mistakes, speed, tokens/quota, order accuracy, and prioritised fix ideas — propose fixes, do not change code unless asked.
7. **Deliver** a report in `docs/agents/reports/<YYYY-MM-DD>_<topic>.md` (commands, models, results, stopped/invalid runs), a short entry with measured results in `docs/agents/experiment-log.md`, the names of any exported saves, and the teardown check from Step 5.

---

## Why Background / Silent Testing Works Without Sound or Visible Video

Everything that made earlier automated runs (`stress100`, `vanilla_roman100`, `speed_bench`, `map_abc_test`, `bosphorus30_test`) fast and effortless is already built into the repository:

1. **Direct Save Launch (`game_controler/start_game_continue/launch_continue.py`):**
   - `build_launch_command(game_root, disposable_save)` builds:
     ```text
     Attila.exe game_startup_mode campaign_load <DISPOSABLE_SAVE> ; used_mods.txt;
     ```
   - Spawning `Attila.exe` directly via `subprocess.Popen(..., cwd=game_root, creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP)` skips the CA Launcher and main menu and loads directly into the campaign map.
   - Because Attila's user config (`%APPDATA%\The Creative Assembly\Attila\scripts\preferences.script.txt`) has `gfx_fullscreen true` and `audio_mute_in_background true`, when Attila stays unfocused / in the background, **there is no game audio and no visible fullscreen window**, while Lua and the campaign simulation continue running normally.

2. **100% File-IPC Bridge (Zero Screen Interaction):**
   - **Read state:** Python writes a UUID to `state_reader/request.txt`; in-game `mods/state_reader/scripting.lua` dumps campaign state to `state_reader/state.json` (`lc_mod.read_campaign_state(...)`).
   - **Execute actions & UI clicks:** Python writes JSON to `state_writer/command.json`; in-game `mods/state_writer/scripting.lua` + native x86 `state_writer.dll` executes it and writes receipts to `state_writer/result.json` and `state_writer/results/<command_id>.json`.

3. **Fully Automated End Turn & Popup Handling (`game_controler/end_turn/end_turn.py`):**
   Calling `et_mod.run_end_turn(...)` with these flags advances a full turn unattended without touching the screen:
   ```python
   et_mod.run_end_turn(
       confirm_warning=True,       # auto-clicks end_turn_warning -> button_tick via SimulateLClick
       auto_diplomacy="decline",   # auto-declines ally_attacked & diplomacy_dropdown (SimulateLClick + non-activating PostMessageW fallback)
       auto_dilemma="last",        # auto-answers dilemmas, events & appoint_new_general locks
       auto_battle="autoresolve",  # auto-resolves popup_pre_battle & closes popup_battle_results
       timeout_s=600.0,
       poll_interval_s=0.8,
   )
   ```
   - Notice that `end_turn.py`'s Win32 fallback uses `PostMessageW(hwnd, ...)` directly on the background HWND — it does **not** call `SetForegroundWindow` or steal focus.

4. **Automatic AI Turn Interception (`ai_agent/faction_ai/watch_turns.py`):**
   - Runs in a background `threading.Thread` inside the same Python process as the End Turn loop.
   - Locks native CAI outgoing diplomacy for each watched faction (`lock_native_diplomacy=True`), arms `FactionTurnStart` holds (`disable_movement_for_faction` + `disable_end_turn(true)`), and pauses each watched faction cleanly at `FactionAboutToEndTurn`.
   - Refreshes state, calls the configured real CLI (`agy` / `codex` / `claude`) via `TurnSession`, validates & submits orders, reads back results, releases the turn (`enable_movement_for_faction` + `disable_end_turn(false)` + `force_end_turn(true)`), and re-arms for `turn + 1`.

5. **Peaceful Observer Protection:**
   - The human-controlled faction in the save acts purely as a passive observer (`mk_fact_england` in `AI_TEST.save`, `att_fact_axum` in `AI_VANILLA_AKSUM.save`, `mk_fact_sicily` in the Sicily save, `rom_fact_rhurim` in `AI_LOTR_TEST.save`).
   - Before starting (and before each End Turn), the harness forces peace for any wars on the observer (`force_make_peace`) and locks war declarations (`force_diplomacy` with `diplomacy="war"`, `can_offer=False`, `can_accept=False`, `bidirectional=True`) so the observer is never wiped out mid-test.

---

## Standard 5-Turn Live Test Procedure (Step by Step)

### Step 1 — Pre-Flight Checks (With `Attila.exe` Closed)

1. Run the offline test suite:
   ```powershell
   python -m unittest discover -s tests -v
   ```
2. If you edited `state_writer/scripting.lua`, `state_reader/scripting.lua`, or rebuilt `state_writer.dll`, re-sync the bridge to all Attila campaign folders:
   ```powershell
   python state_writer/install.py --install --with-state-reader
   ```
   (Use `--lua-only --with-state-reader` if only Lua files changed.)
3. Confirm `<ATTILA_GAME_ROOT>\used_mods.txt` (your Steam Total War Attila folder, auto-detected via `detect_game_root()`) matches the target campaign:
   - **MK 1212 AD:** active 12/13-pack MK 1212 list (`1-1212scripts.pack` first).
   - **Vanilla ATTILA:** back up `used_mods.txt` first, write an empty file for the run, and **always restore it in `finally`**.
   - **Dawnless Days (LotR):** back up `used_mods.txt` first, copy `campaign_data/lotr_smoke/used_mods.lotr.txt`, and **always restore it in `finally`**.

### Step 2 — Pick a Base Save & Protect User Files

Never launch directly on a user campaign save. Always copy a base save from `%APPDATA%\The Creative Assembly\Attila\save_games\` to a disposable filename (`AI_TEST_<RUN>.save`), and back up `auto_save.save`, `Quick Save.save`, and (if changed) `used_mods.txt` before launch (Attila overwrites `auto_save.save` on every End Turn).

Common verified base saves in `%APPDATA%\The Creative Assembly\Attila\save_games\`:

| Base Save | Campaign / Mod | Start Turn | Observer (`player_faction`) | Typical Use |
|---|---|---:|---|---|
| `AI_TEST.save` | MK 1212 AD | 1 | `mk_fact_england` | Standard MK 1212 multi-faction runs (`stress100`, `speed_bench`, `map_abc_test`) |
| `Kingdom of Sicily 1212 AD .save` | MK 1212 AD | 9 | `mk_fact_sicily` | Mid-early MK 1212 runs (e.g., `legend40_20261128_mk1212`) |
| `AI_VANILLA_AKSUM.save` | Vanilla ATTILA (empty `used_mods.txt`) | 1 | `att_fact_axum` | Vanilla WRE/ERE & large-empire Imperial Scaling tests |
| `AI_LOTR_TEST.save` | Dawnless Days (LotR) | 1 | `rom_fact_rhurim` | LotR universality smoke tests |
| `AI_ARMY_IN_OPEN.save` | MK 1212 AD | 4 | `mk_fact_england` | Field-army combat / ambush / winter tests (`mk_fact_scotland` at war) |
| `AI_SUICIDE_TEST.save` | MK 1212 AD | 4 | `mk_fact_england` | Walled-city siege / assault tests (`mk_fact_scotland` near York) |

### Step 3 — Run One 5-Turn Block Directly in Windows Python

**Option A — The public runner in this repository (start here):**

`campaign_data/live_test/run_live_test.py` does the whole procedure in one process: protected backups, disposable save, silent launch, `watch_turns` + `end_turn`, logs, snapshots, checkpoints and the mandatory teardown. It refuses to start while Attila is already running (unless `--kill-running`), and `--dry-run` checks everything without launching.

```powershell
# Check the plan first (game folder, base save, factions, AI app) - launches nothing
python campaign_data/live_test/run_live_test.py --world vanilla --fresh --turns 5 --dry-run

# 5-turn block from the base save, then continue from the latest checkpoint
python campaign_data/live_test/run_live_test.py --world vanilla --fresh --turns 5
python campaign_data/live_test/run_live_test.py --world vanilla --restore-latest --turns 5

# Your own save, factions and AI app
python campaign_data/live_test/run_live_test.py --world mk1212 --fresh --turns 2 --base-save "My Campaign.save" --player-faction mk_fact_sicily --factions mk_fact_venice,mk_fact_milan --agent codex --thinking medium
```

Useful options (run `--help` for all):

| Option | What it does |
|---|---|
| `--native` | Same procedure, but Attila's own AI plays every faction; `--factions` are then only tracked in snapshots. Use it as the baseline when comparing native vs. LLM. |
| `--agent / --model / --thinking` | AI app and model for all LLM factions (`agy`, `codex`, `claude`, `ollama`, `player2`). |
| `--ai FACTION=agent:model:thinking` | Per-faction AI override (repeatable; supports colon-tagged Ollama models like `ollama:qwen3.5:9b:none`). |
| `--plan-ahead off\|early` | Early background drafting mode (`early` by default). |
| `--strategic-thinking LEVEL`, `--player-seconds S`, `--memory-from DIR` | Strategist thinking level (default `high`), simulated player turn wait for `early` drafts (default `0`), and seed memory folder (with `--fresh`). |
| `--imperial-mode auto\|full\|hybrid\|council` | Large-empire mode. `council` runs several model calls per faction turn (Emperor + governors) and uses far more tokens; only use it when asked. |
| `--construction llm\|native` | Who builds in LLM factions' cities. `native`: Attila's own AI builds; the LLM gets no build/repair options and its city orders are refused. Default `llm`. |
| `--max-steps 1-3`, `--no-directed-movement` | Re-plans per turn, multi-turn movement goals (on by default, like the app). |
| `--prompt FILE`, `--timeout S`, `--end-turn-timeout S`, `--kill-running` | Personality prompt file, per-call and per-End-Turn timeouts, and optional kill of an existing `Attila.exe` before launch. |
| `--base-save / --player-faction / --factions / --used-mods` | Your own save, its human (observer) faction, the factions to play or track, and the mod list to apply (`keep`, `empty` or a file). |
| `--export-final-save NAME.save` | Copies the latest checkpoint into Attila's save folder so the user can open it; never overwrites an existing save. |
| `--target-turn N`, `--label NAME` | Never go past campaign turn N; name of the output folder under `campaign_data/live_test/runs/`. |

Presets (`--world vanilla|mk1212|lotr`) use the base saves from the project's own tests (`AI_VANILLA_AKSUM.save`, `AI_TEST.save`, `AI_LOTR_TEST.save`); copy a save under that name or override with `--base-save`, `--player-faction` and `--factions`. Results go to `campaign_data/live_test/runs/<label>/` (not tracked by git).

**Option B — Older benchmark runners (maintainer's machine only, not in the public repository):**

```powershell
# 5-turn MK 1212 AD block (5 watched factions, fresh start)
python campaign_data/stress100/run_stress100.py --fresh --turns 5

# Continue the next 5 turns from the saved checkpoint
python campaign_data/stress100/run_stress100.py --restore-latest --turns 5

# 5-turn Vanilla ATTILA WRE + ERE block (backs up & restores used_mods.txt automatically)
python campaign_data/vanilla_roman100/run_vanilla_roman100.py --fresh --turns 5

# Fast 2-turn MK 1212 A/B speed & strategy benchmark
python campaign_data/speed_bench/run_bench.py --label my_test --turns 2

# Quick 1-2 turn multi-world smoke test (vanilla / vanilla4 / lotr / iberia)
python campaign_data/run_universality_smoke.py --world iberia --turns 2
```

**Option C — Minimal canonical Python harness pattern (for a new targeted test):**

Keep new harnesses **simple and self-contained** like `stress100/run_stress100.py`, `speed_bench/run_bench.py`, and `map_abc_test/run_abc_bench.py`. Do **not** import or monkey-patch `run_legend40.py` (that file has one-off Sicily Lua byte-patching and parked-DLL logic specific to one historical run).

```python
import os, shutil, subprocess, sys, threading, time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
for p in (REPO, REPO / "state_writer", REPO / "game_controler/start_game_continue", REPO / "game_controler/end_turn"):
    sys.path.insert(0, str(p))

import end_turn as et_mod
import launch_continue as lc_mod
import write as sw_write
from ai_agent.faction_ai import config, watch_turns as wt

# 1. Back up auto_save.save & Quick Save.save, copy base save -> disposable save.
# 2. Enable serialized command writes (shared between watch_turns & end_turn).
sw_write.enable_serialized_writes(True, ack_timeout_s=12.0)
for stale in ("command.json", "diplomacy_request.json", "diplomacy_response.json"):
    (REPO / "state_writer" / stale).unlink(missing_ok=True)

# 3. Launch Attila.exe directly in background (no .bat, no Computer Use).
cmd = lc_mod.build_launch_command(lc_mod.DEFAULT_GAME_ROOT, disposable_path)
proc = subprocess.Popen(
    cmd,
    cwd=str(lc_mod.DEFAULT_GAME_ROOT),
    creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
)
ready = lc_mod.wait_for_campaign_ready(timeout_s=180.0, process=proc)
start_turn = int((ready.get("state_reader") or {}).get("turn") or 1)
player_faction = str((ready.get("state_reader") or {}).get("player_faction"))

# 4. Lock peaceful observer (force_make_peace + force_diplomacy war=false bidirectional).
enforce_observer_peace(player_faction, lock_war=True)

# 5. Start watch_turns in a daemon thread and wait until initial holds are armed.
watcher_stop = threading.Event()
first_armed = threading.Event()
# (pass arm_fn wrapper or on_event_fn checking event == "hold_armed" to set first_armed)
w_thread = threading.Thread(
    target=lambda: wt.watch_turns(
        agent="agy",
        model="gemini-3.8-flash-low",
        thinking="low",
        faction_key=primary,
        player_faction_key=player_faction,
        prompt_file=prompt_path,
        memory_file=memory_dir / f"{primary}.json",
        additional_factions=additional,
        ai_settings_by_faction=ai_map,
        chat_dir=chat_dir,
        auto_diplomacy="decline",
        auto_battle="autoresolve",
        continue_on_error=True,
        timeout=120.0,
        on_turn_fn=on_turn,
        on_event_fn=on_event,
        stop_event=watcher_stop,
    ),
    daemon=True,
)
w_thread.start()
assert first_armed.wait(timeout=90.0), "Timed out waiting for initial holds to arm"

# 6. Step 5 End Turns automatically (auto-confirm warning, decline diplomacy, answer dilemmas, autoresolve battles).
try:
    for step in range(5):
        enforce_observer_peace(player_faction, lock_war=False)
        res = et_mod.run_end_turn(
            confirm_warning=True,
            auto_diplomacy="decline",
            auto_dilemma="last",
            auto_battle="autoresolve",
            timeout_s=600.0,
            poll_interval_s=0.8,
        )
        if res.get("status") != "completed":
            break
        # Copy auto_save.save as rolling checkpoint & dump state_reader snapshot.
finally:
    watcher_stop.set()
    w_thread.join(timeout=45.0)
    # Close/kill Attila.exe, restore auto_save.save / Quick Save.save / used_mods.txt, delete disposable save when done.
```

> **Important note on keeping Attila silent/hidden during 5-turn checkpoints:**
> - **Best universal checkpoint method (zero focus stealing):** Copy `auto_save.save` after each turn (`latest_autosave.save`), or detach `watch_turns` after Turn `T` and run 1 native-only End Turn (`T -> T+1`) so Attila flushes `auto_save.save` cleanly at start of `T` (used by `stress30_v2`).
> - Avoid sending Ctrl+S via `SendInput` (`_trigger_quicksave`) if you want Attila to stay completely hidden in the background, because `SendInput` calls `ShowWindow(SW_RESTORE)` + `SetForegroundWindow`.
> - Note on `save_experiment_checkpoint`: in `state_writer/scripting.lua`, this native action is currently guarded to `cm.name == "main_attila"` and `cm:get_local_faction() == "att_fact_axum"` (Vanilla Aksum observer only). Do not call it on MK 1212 observers unless `scripting.lua` is explicitly updated for that observer.

### Step 4 — Inspect Results Every 5 Turns

After each 5-turn block finishes, inspect the generated files in the run directory (no screenshots needed):

- `last_block_summary.json` — turns completed, wall time, `total_valid_orders`, `total_rejected_orders`, `total_errors`, `avg_held_s`, `plan_ahead`, `end_turn_timings`.
- `turn_logs.jsonl` — per-turn, per-faction `thought_summary`, `valid_orders`, `rejected_orders`, `state_writer_acks_summary` (check for any `ok: false`), `followup_triggers`, `held_seconds`, and `error`.
- `snapshots/turn_NNN.json` — ground-truth campaign outcomes from `state_reader` (owned regions, treasury, recurring `net_income`, mobile unit counts, public order, active wars/treaties).
- `watch.log` & `prompts/` (when `ATTILA_PROMPT_DUMP_DIR` is set) — exact prompts sent to the models and full watcher timeline.
- `turn-audit.jsonl` (written by `run_live_test.py`) — per step: the exact prompt, the model's reply, validated and rejected orders, game receipts and follow-up triggers (the same data used for `docs/examples/`).
- `turn-timing.jsonl` — per-phase timings and model calls, with token usage when the AI app reports it.

### Step 5 — Mandatory Teardown & Verification

Always verify in `finally` (and after the final block):
1. `watcher_stop.set()` and `w_thread.join(...)` completed so holds and the native diplomacy hook were released cleanly.
2. `Attila.exe` is closed (`taskkill /IM Attila.exe /F` or clean `WM_CLOSE`). Note: Attila/TWASE sometimes exits with `0xc0000005` during process teardown; treat that as a known shutdown quirk if all turns and checkpoints already completed cleanly.
3. Original `auto_save.save`, `Quick Save.save`, and `used_mods.txt` are restored from backup (SHA-256 verified).
4. Temporary disposable saves (`AI_TEST_*.save`) are deleted once the test series finishes.
5. Update `docs/agents/experiment-log.md` with actual observed results (never invent telemetry or claim offline tests passed in-game).

---

## Known ATTILA Loop Edge Cases (Handled in Python, Zero Computer Use)

- **`button_end_turn_state_inactive` with empty `blocking_ui`:** Usually caused by `appoint_new_general` or an unacknowledged turn event. `end_turn.py` already handles this when `auto_dilemma="last"` is set. If still stuck with empty `blocking_ui` and no active battle, send `[{"type": "disable_end_turn", "disable": False}, {"type": "force_end_turn", "force": True}]` and call `et_mod.wait_for_next_turn(...)` (see `stress100/run_stress100.py` lines 619–647).
- **MK 1212 stalls fixed on 27 Dec 2026** (no code needed in new runners that call `run_end_turn` with the flags above, except the second one):
  - *Papal conclave (Turn 11, `pope_conclave_holder`):* `auto_dilemma="last"` answers it.
  - *Button still inactive at the start of the turn (Turn 16, `active_phase: FactionTurnStart`):* the game ignores `force_end_turn` in this phase. Wait about 6 s and call `run_end_turn` again. `run_live_test.py` does this itself; other runners must do it. The wait has not been needed in a live run since it was added.
  - *Diplomacy offer whose button ignores the click (Turn 33, Navarre):* `end_turn.py` falls back to `PostMessageW` by itself.
  - If a run stops anyway, read `reason`, `blocking_ui` and `active_phase` in the `Stopping on a non-completed End Turn` line of `watch.log`, then continue with `--restore-latest`.
- **Scripted cutscene (`event_movie_panel`) pausing `TimeTrigger`:** Very rare; only case where sending `Escape` to the Attila window is needed (`_skip_movie_if_paused`).
- **Ephemeral subshells / background jobs:** Keep the Python runner process alive until the 5-turn block finishes (e.g., run it as a single background task in `run_command` and wait for completion notification — do not exit the parent shell while child `Attila.exe` is expected to keep running inside a job-object-bound shell).
- **Serializing bridge writes:** Always call `sw_write.enable_serialized_writes(True, ack_timeout_s=12.0)` whenever `watch_turns` and `end_turn` run in the same Python process.

---

## Targeted Movement / Engine Tests (`campaign_data/directed_movement_live/run_live.py`)

One self-contained Windows Python harness for short targeted runs (1–3 turns) on any checkpoint and any watched factions. It backs up and SHA-256-verifies `auto_save.save`, `Quick Save.save` and `used_mods.txt`, copies the source into `AI_TEST_DIRECTED_MOVE.save`, enforces observer peace, runs `watch_turns` in a thread and `end_turn` in the main loop. In `finally` it kills Attila, restores and verifies the protected files and deletes the disposable save. Output goes to `runs/<label>/`: `prompts/`, `plans/`, `harness.jsonl`, `turn_logs.jsonl`, `memory/<faction>.movement.jsonl` (dispatched waypoints, readback positions, AP), `snapshots/` (fresh `state_reader` dumps) and `checkpoints/`.

```powershell
# Real LLM, directed movement on, 3 turns
python -B campaign_data/directed_movement_live/run_live.py --label my_llm --source campaign_data/stress30_v2/checkpoints/turn_026.save --factions mk_fact_bulgaria,mk_fact_hungary --directed on --turns 3 --mode llm --agent agy --model gemini-4-hydrogen-low --thinking low

# Manual planner (only when the user explicitly asks to hand-play): prompts land in runs/<label>/prompts/NNN.txt,
# write runs/<label>/plans/NNN.json; campaign_data/directed_movement_live/pending.json names the prompt being waited on.
python -B campaign_data/directed_movement_live/run_live.py --label my_manual --source <save> --factions mk_fact_hungary --directed on --turns 1

# Probe mode: raw bridge move_to / attack / inspect during a held AI turn, no LLM and no validator.
# Probe sets live in probe_moves.py and are selected with DM_PROBE=<n>.
$env:DM_PROBE = "2"; python -B campaign_data/directed_movement_live/run_live.py --label my_probe --source <save> --factions mk_fact_hungary,mk_fact_bulgaria --directed on --turns 1 --mode probe
```

Waiting on a long run: start it with `run_in_background`, then wait for `pending.json` or for `teardown` / `Traceback` in the stdout log with one `until …; do sleep 1; done` loop. Do not chain sleeps.

## Pitfalls Learned the Hard Way (December 2026)

- **Autosave checkpoints lag one turn.** A copy of `auto_save.save` taken after reaching player turn `N` loads as turn **`N−1`**, because Attila writes it when End Turn is pressed. Reloading it with later memory triggers `memory.sync_memory_for_turn` rollback (useful as a reload test, confusing otherwise).
- **Native CAI acts before the watcher's hold.** Factions are held at `FactionAboutToEndTurn`, so the native AI may already have spent gold or changed state. The same save can give a watched faction a different starting treasury or AP in two runs (Bulgaria at T26: 4642 vs 3517 gold). For A/B comparisons, check the starting briefing of both arms and compare only factions whose start matches. After release, the native AI can also nudge an army (1 tile seen).
- **Do not trust `movement_percent` after a move.** See `docs/agents/architecture.md` (AP semantics). Measure movement by readback position and distance walked. `settle.py` (`SETTLE_CHECKS = True`) polls character positions/stances until settled so reads do not happen too early (reading before ~0.17 s can show stale pre-attack positions).
- **Compare times only on an idle graphics card.** A GPU miner (Kryptex) was running on 26 December 2026 while the game phase before the first LLM faction took 40 s instead of 20 s. Check `nvidia-smi` before a timed block; ask the user to pause such a program, do not close it yourself.
- **To stop a block early,** close only the `Attila.exe` that the test started. The runner sees `game_exited`, ends the block and restores the protected files itself. Never kill the Python runner: that skips the restore.
- **Hostile cities refuse nearby field moves.** The distance varies per city (7.1 to 9+ tiles), and enemy field armies add their own zones. Before blaming the code, check whether the army can move at all (an untouched army that refuses every destination is in an enemy zone or otherwise locked; some Ilkhanate armies at T26 were).
- **The terrain cache has gaps.** It lacks some river crossings the engine uses, so cached A* can report "no path" for reachable cities (Pál → Pecs, András → Esztergom). Coordinate moves and named goals now hand such targets to the engine. Check the engine readback, not the cache.
- **Edited `state_writer/scripting.lua`?** Run `python state_writer/install.py --install --lua-only --with-state-reader` before the next live run, and add new action types to both `SUPPORTED_ACTIONS` (Lua) and the action list in `state_writer/write.py`.
- **Read-only engine discovery:** the `probe_character_api` bridge action lists a character's and force's interface methods and reads the movement-related getters. Use it instead of guessing method names.
- **Offline suite note:** one existing test (`test_faction_ai … player_live_chat_session_lifecycle`) spawns the real `codex` CLI. It fails harmlessly, and its "model not supported" lines in the output do not mean the suite failed.
- **Verify by readback, never by ACK.** A writer `ok: true` / `queued=false ret=nil` only means the command was dispatched; every movement claim must come from a fresh position readback or `state_reader` snapshot.

## Reference Map of Existing Runners in `campaign_data/`

In the public repository are `run_universality_smoke.py` and the tools directly in `live_test/`; the other runners below live on the maintainer's machine.

| Script | Type | Recommended For |
|---|---|---|
| `campaign_data/live_test/run_live_test.py` | Public, configurable, resumable runner (presets + overrides, `--dry-run`, prompt/reply audit log) | **Start here** for any live test |
| `campaign_data/stress100/run_stress100.py` | Clean Hydrogen-style 5-turn block runner | Reference template for MK 1212 AD multi-faction 5-turn runs |
| `campaign_data/vanilla_roman100/run_vanilla_roman100.py` | Clean Hydrogen-style 5-turn block runner | **Best reference template** for Vanilla ATTILA WRE/ERE runs |
| `campaign_data/speed_bench/run_bench.py` | Clean 2-turn A/B benchmark | Fast before/after timing & accuracy checks |
| `campaign_data/map_abc_test/run_abc_bench.py` | Clean 3-turn A/B/C single-faction benchmark | Controlled single-faction prompt/map comparisons |
| `campaign_data/run_universality_smoke.py` | Multi-world smoke runner | Quick checks across Vanilla, LotR, and MK 1212 Iberia |
| `campaign_data/bosphorus30_test/run_block.py` | Compact N-turn block runner | Short 3-faction MK 1212 runs |
| `campaign_data/directed_movement_live/run_live.py` | Targeted 1–3 turn runner (`llm` / `manual` / `probe` modes) | Movement, staging, engine-behaviour probes and A/B of a single flag |
| `campaign_data/stress30_v2/run_stress30_v2.py` | 5-turn + 6th-turn autosave checkpoint runner | Reference for SHA-256 backup verification & focus-free autosave checkpoints |
| `campaign_data/legend40_20261128_*/run_legend40.py` | Specialized historical 40-turn runner | Historical reference only — contains Sicily Lua byte-patching & parked-DLL logic; **do not blindly import or copy** |
| `campaign_data/launcher/app.py` | Desktop GUI for human play | Normal human gameplay with ATTILA LLM AI (no automated End Turn loop) |

---

## Note for Linux-Sandbox Agents Only (e.g. Containerized Sessions Without a Windows Shell)

This guide assumes a **native Windows shell** (like Antigravity / local PowerShell), where Python launches `Attila.exe` directly.

If your agent environment is a **Linux VM/container** that can only see the repo over a mounted drive (`~/mnt/c/...`) and **cannot execute Windows binaries (`Attila.exe` or Windows `python.exe`)**:
- **STOP and tell the user** that you are in a Linux sandbox and cannot start `Attila.exe` directly from your shell.
- Ask the user to run the single Windows Python command (`python campaign_data/.../run_*.py --turns 5`) on Windows, or let a Windows-native agent run it.
- **Do NOT** invent Computer Use workflows, click File Explorer icons, or generate piles of `.bat` files unless the user explicitly asks you to.
- For the rare case where the user explicitly asks an assistant to hand-play a single turn without real LLM calls, see [`docs/agents/manual-live-testing.md`](manual-live-testing.md).
