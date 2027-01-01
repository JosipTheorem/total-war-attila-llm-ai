# Project working conventions

- Target Total War: ATTILA (MK 1212 AD preset plus Vanilla ATTILA, Dawnless Days, and custom mods via Attach).
- Keep editable source, docs, research and generated artifacts under this folder.
- Read `README.md`, `docs/agents/architecture.md`, `docs/agents/HOW_TO_RUN_LIVE_TESTS.md`, and `docs/agents/experiment-log.md` before expanding scope.
- Use simple Python modules and explicit names. Avoid empty future architecture.
- Runtime code must use Python 3.11+ stdlib + Tkinter only (no third-party `pip` runtime dependencies; `lupa` is optional for Lua unit tests).
- Update `docs/agents/experiment-log.md` with actual live results.
- Distinguish documented APIs, offline tests and real in-game tests. Never invent
  telemetry, costs, reachability, faction keys, model availability or passing results.

## How we work

- Simple, elegant code. Fix the cause with the smallest change. No bloat.
- Prompts for the LLM rulers give information, not orders, so they think for themselves. Orders are rare exceptions.
- When a prompt causes a problem, reword or cut what is there. Add text only when really needed, never blocks of it.
- Prove changes in the real game. Run unit tests only when asked.

## Repo Layout & Key Landmines

- `state_reader/` & `state_writer/` (Lua + x86 `state_writer.dll`): file-IPC bridge. Never re-enable `routed_in_battle()` or `body_guard_casulties()` in `state_reader/scripting.lua` (post-battle `0xc0000005` crashes). After editing Lua or rebuilding `state_writer.dll`, re-sync via `python state_writer/install.py --install --with-state-reader` (add `--lua-only` if Attila is open and only `.lua` changed).
- `game_controler/` (`start_game_continue/`, `end_turn/`): Steam root auto-detection (`detect_game_root()`), Continue launch, safe End Turn & popup handlers.
- `ai_agent/` (`faction_ai/`, `agy_agent/`, `codex_agent/`, `claude_agent/`, `ollama_agent/`, `player2_agent/`): Turn planning (`config.py`, `run_turn.py`, `watch_turns.py`), early drafting & front checks (`plan_ahead.py`, `front_checks.py`, `draft_timing.py`, `rolling_session.py`, `prompt_format.py`, `settle.py`), prompts, and memory. Note ATTILA's `action_points_remaining_percent()` is inverted (`0` = ready/full, `100` = exhausted/spent).
- `campaign_data/launcher/`: Desktop GUI (`web_app.py`, `simple_mode.py`, `app.py`, `profiles.py`, `campaign_slots.py`, `worker.py`) and in-game `F9` overlay (`overlay.py`).
- `docs/humans/` (short player guides) vs. `docs/agents/` (architecture, live testing guides, experiment log).

## Safety, Live Testing & Model Rules

- Live campaign tests MUST always use a disposable `.save` copy, back up and restore
  `auto_save.save`, `Quick Save.save`, and `used_mods.txt`, validate campaign context,
  and verify outcomes from game readback (`state_reader` / `state_writer`).
- **Live testing rules — read `docs/agents/HOW_TO_RUN_LIVE_TESTS.md` first:**
  - Run live multi-turn LLM tests directly via Windows Python (`launch_continue` + `watch_turns` + `end_turn`, or `campaign_data/live_test/run_live_test.py`) in 5-turn blocks using real models (`agy`, `codex`, `claude`, `ollama`, `player2`).
  - Attila runs silently in the background over plain-file IPC (`state_writer` / `state_reader`) — **NEVER use Computer Use, screenshots, mouse clicking, or File Explorer** to start or play Attila tests.
  - **NEVER create `.bat` files on Windows** when you have a Windows shell; execute `python ...` directly. (If you are trapped in a Linux VM container that cannot run Windows binaries, stop and inform the user instead of improvising Computer Use.)
  - **NEVER substitute a manual/fake planner** (`plans/NNN.json`, `docs/agents/manual-live-testing.md`) unless the user explicitly asks you to hand-play a faction without real LLM CLI calls.
- Model output is data, never Lua/code. Use official clients and existing eligible
  logins; no separately billed API fallback or subscription proxy by default.
- Do not overwrite third-party packs or campaign entry points. Check active mod
  load order and actual game root before proposing installed paths.
