# Automated Live Testing (Multi-Turn Unattended LLM Runs)

> **Canonical Guide:** See [`docs/agents/HOW_TO_RUN_LIVE_TESTS.md`](HOW_TO_RUN_LIVE_TESTS.md) for the complete, authoritative step-by-step guide, minimal Python harness template, base save table, and troubleshooting reference.

## Quick Summary (Windows Python — Standard Method)

1. **No Computer Use, no screenshots, no mouse clicking, and no `.bat` files on Windows.**
   Run Python directly from PowerShell/CMD. One Python script launches `Attila.exe` in the background (`DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP`), runs `watch_turns` in a background thread with real CLI models (`agy`, `codex`, `claude`), steps `end_turn`, records 5-turn snapshots & checkpoints, and restores backups in `finally`.
2. **Silent background execution:**
   Attila runs with `gfx_fullscreen true` and `audio_mute_in_background true` (`preferences.script.txt`). When unfocused, no audio plays and no game window needs to be visible on screen — all state reads, orders, End Turn clicks, diplomacy declines, dilemmas, and autoresolve battles happen over file IPC (`state_reader/` + `state_writer/`) and Lua `UIComponent:SimulateLClick()` (plus non-activating Win32 `PostMessageW` fallback).
3. **Standard End Turn call:**
   ```python
   et_mod.run_end_turn(
       confirm_warning=True,
       auto_diplomacy="decline",
       auto_dilemma="last",
       auto_battle="autoresolve",
       timeout_s=600.0,
       poll_interval_s=0.8,
   )
   ```
4. **Proven 5-turn runners to use or copy from:**
   - `python campaign_data/stress100/run_stress100.py --fresh --turns 5` (MK 1212 AD, 5 factions)
   - `python campaign_data/vanilla_roman100/run_vanilla_roman100.py --fresh --turns 5` (Vanilla ATTILA, WRE/ERE)
   - `python campaign_data/speed_bench/run_bench.py --label <name> --turns 2` (fast 2-turn benchmark)
   - `python campaign_data/map_abc_test/run_abc_bench.py` (3-turn single-faction A/B/C)
   - `python campaign_data/run_universality_smoke.py --world iberia --turns 2` (Vanilla / LotR / MK 1212 smoke)
5. **Pre-flight & cleanup (mandatory):**
   - With `Attila.exe` closed: run `python -m unittest discover -s tests -v`, sync bridge if changed (`python state_writer/install.py --install --with-state-reader`), back up `auto_save.save`, `Quick Save.save`, and `used_mods.txt`, and run on a disposable save copy (`AI_TEST_*.save`).
   - Every 5 turns, inspect `last_block_summary.json`, `turn_logs.jsonl`, `snapshots/turn_NNN.json`, and `watch.log`.
   - On exit (`finally`): stop `watch_turns` cleanly, close `Attila.exe`, restore backups, and delete temporary disposable saves when finished.

For full details (including the minimal copy-pasteable Python template, checkpoint mechanics, edge cases, and what Linux-sandbox agents should do), read [`docs/agents/HOW_TO_RUN_LIVE_TESTS.md`](HOW_TO_RUN_LIVE_TESTS.md).
