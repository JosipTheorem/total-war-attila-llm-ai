# Total War: ATTILA LLM AI — Current Architecture Guide

This document describes the active workspace layout under `<REPO_ROOT>`, how components talk to the running game (`<ATTILA_GAME_ROOT>`, e.g., Medieval Kingdoms 1212 AD, Vanilla ATTILA, or Dawnless Days), and what is verified offline vs. live in-game. (Player-facing setup and usage docs live under [`docs/humans/`](../humans/GETTING_STARTED.md).)

For project rules and constraints, always read [AGENTS.md](../../AGENTS.md) and [HOW_TO_RUN_LIVE_TESTS.md](HOW_TO_RUN_LIVE_TESTS.md) first. Standard live campaign testing runs directly through Windows Python (`launch_continue` + `watch_turns` + `end_turn`) in silent background 5-turn blocks — never via Computer Use or `.bat` files on Windows (see [HOW_TO_RUN_LIVE_TESTS.md](HOW_TO_RUN_LIVE_TESTS.md)).

---

## 1. Repository Map

| Path | Role | Status |
|---|---|---|
| `state_reader/` | Read-only Lua observer (`scripting.lua`) + Python requester (`read.py`). Writes full or focus-filtered compact campaign snapshots (`REGION_STATIC_CACHE`, `home_region`, `leader_cqi`) to `state_reader/state.json` on UUID match in `state_reader/request.txt`. | Live-verified |
| `state_writer/` | Strictly JSON-driven Lua command executor (`scripting.lua`), CLI (`write.py`), safe additive installer (`install.py` using auto-detected Steam roots), and x86 C++ helper DLL (`native/state_writer.cpp` -> `state_writer.dll`). Supports `prepare_briefing` bundles (state dump, `world_vassals`, engine-verified `buildable_by_slot`/`buildable_meta`/`buildable_cost_json`, recurring `finance`, `siege_by_cqi`, `recruit_by_cqi`, `restore_stolen_cai_muster`, peer prep), read-only `TradeMgr_CanEstablishRoute` `can_trade` checks inside `query_treaty`, `military_access` & `make_tributary` deal terms + gold-only deals, horde-to-settled recruitment fallback, `nat.attack_garrison`, `nat.probe_slot(..., "buildables")`, `nat.probe_faction_finance`, `only_if_besieging`, lump-sum UI gold capture, `UninstallCaiRespondHook` on `DLL_PROCESS_DETACH`/`disable_diplomacy_hook`, 10 ms character-event poll throttling (`CHARACTER_POLL_GAP_SECONDS`), and prior-turn stationary-stance → `DEFAULT` AP restoration guarded by per-turn `M.acted_this_turn`. | Live-verified |
| `game_controler/start_game_continue/` | Game launcher (`launch_continue.py`) auto-detecting Steam library roots (`detect_game_root()`), validating `used_mods.txt`, `steam_appid.txt`, save files, spawning `Attila.exe` in Continue/load mode, and verifying campaign readiness. | Live-verified |
| `game_controler/end_turn/` | Safe End Turn controller (`end_turn.py`) using UI/turn preflight checks + `UIComponent:SimulateLClick()` (plus Win32 `PostMessageW` fallback for `diplomacy_dropdown` & `appoint_new_general`), monitoring AI turn transitions, stopping safely on popups/dilemmas/battles. | Live-verified |
| `ai_agent/` | CLI wrappers (`codex_agent/`, `agy_agent/`, `claude_agent/`) plus local Ollama (`ollama_agent/`, with background-review socket interruption) and Player2 (`player2_agent/`) HTTP clients, all with persistent multi-step session support plus faction strategic loop (`faction_ai/`: `config.py`, `briefing.py`, `terrain_map.py`, `faction_lore.py`, `memory.py`, `planner.py`, `prompt_format.py`, `rolling_session.py`, `plan_ahead.py`, `early_turn.py`, `change_filter.py`, `front_checks.py`, `draft_timing.py`, `settle.py`, `unfinished_orders.py`, `imperial.py`, `executor.py`, `movement.py`, `directed_movement.py`, `combat.py`, `diplomatic_chat.py`, `run_turn.py`, `watch_turns.py`, `prompts/`). Default `PLAN_AHEAD = "early"` schedules full background drafts (`draft_timing.py`), dispatches drafted city orders during the early army check (`early_economy_dispatch`), corrects changed fronts in parallel (`front_checks.py`), reuses 3-turn rolling sessions (`rolling_session.py`), formats compact prompts (`prompt_format.py`), polls engine completion instead of fixed pauses (`settle.py`), and tracks unfinished multi-turn marches/attacks and refused city entries (`unfinished_orders.py`). | Live-verified |
| `battle_bridge/` | Real-time battle control: in-battle Lua script (`battle_script.lua`, state out / commands in over plain files), Python client (`client.py`), battle builder and launcher (`battle_builder.py`, `launch_battle.py`), unit and ability data from the game's and mods' packs (`unit_data.py`). See `battle_bridge_technical.md`. | Experimental, vanilla + mods |
| `ai_agent/battle_ai/` | LLM commanders for battles: `run_ascii.py` (officer + general, ASCII map, order lines, formations and abilities; see `battle_llm_loop.md`), older JSON-order path (`run_battle.py`, `run_versus.py`). Started by hand, not connected to campaign battles. | Experimental |
| `campaign_data/` | Desktop GUI launcher (`launcher/launch.pyw`, `web_app.py`, `simple_mode.py`, `app.py`, `overlay.py`, `profiles.py`, `campaign_slots.py`, `worker.py`, `sessions/`, `profiles/`) with Simple/Advanced modes, Play tab, Prompts editor, Campaign Feed, Diplomacy Chat, and always-on-top Win32 global-hotkey in-game overlay (`DiplomacyOverlay` + `apply_borderless_attila`); plus live test runner (`live_test/run_live_test.py`) and replay tools. | Live-used & offline-verified |
| `tests/` | Offline unit tests (`test_state_writer.py`, `test_game_controler.py`, `test_ai_agents.py`, `test_claude_and_models.py`, `test_ollama_agent.py`, `test_faction_ai.py`, `test_launcher.py`, `test_directed_movement.py`, `test_plan_ahead.py`, `test_early_turn.py`, `test_draft_timing.py`, `test_settle.py`, `test_rolling_session.py`, `test_prompt_format.py`, `test_later_orders.py`, `test_unfinished_orders.py`, `test_pr2_review_fixes.py`, etc.). | **`724` tests passing including the optional `lupa` Lua tests (27 Dec 2026)** |
| `gpt_tools/` | Earlier prototype & reverse-engineering archive (gitignored / local reference only; active controller/bridge lives in the root folders above). | Local Archive |

---

## 2. Game Installation & Mod Runtime Layout

Example Windows installation layout (game root auto-detected from Steam registry / `libraryfolders.vdf` via `detect_game_root()`):

- **Game root (`<ATTILA_GAME_ROOT>`)**: `<STEAM_LIBRARY>\steamapps\common\Total War Attila`
- **Engine binary**: `Attila.exe` + `empire.retail.dll` (SHA-256 `8a40cbcff108e1cba14cc7eb6c7f4dfb054c7745b236d1bfc0fde5c85e2a353d`, checked by `state_writer.dll`)
- **Steam AppID**: `steam_appid.txt` (`325610`)
- **Active MK 1212 AD mod list**: `used_mods.txt` (12 Workshop directories under `<STEAM_LIBRARY>/steamapps/workshop/content/325610/...` and 12 `.pack` mods from `1-1212scripts.pack` to `1212music.pack`)
- **Campaign saves**: `%APPDATA%\The Creative Assembly\Attila\save_games\*.save`
- **Script Extender (TWASE)**: `winmm.dll`, `TWASE\TWASE.dll`, `TWASE\config.ini` (`auto_load_mods = true`), runtime logs in `TWASE\logs\twase-*.log`
- **Additive custom mods** (never overwriting vanilla entry `scripting.lua` or third-party `.pack` files):
  - `data\campaigns\{bel_attila,cha_attila,main_attila,main_attila_map,pro_attila}\mods\state_reader\scripting.lua`
  - `data\campaigns\{bel_attila,cha_attila,main_attila,main_attila_map,pro_attila}\mods\state_writer\scripting.lua`
  - `state_writer.dll` at the game root

After editing `state_writer/scripting.lua`, `state_reader/scripting.lua`, or rebuilding `state_writer.dll`, re-sync to all five campaign folders (with `Attila.exe` closed) via:

```powershell
python state_writer/install.py --install --with-state-reader
```

---

## 3. End-to-End Control & Data Flow

```text
+--------------------------+        spawns Continue args         +----------------------------+
| game_controler/          | ----------------------------------> | Attila.exe + empire.retail |
| start_game_continue/     |   campaign_load <save> ; used_mods  | + TWASE + MK 1212 AD packs |
+--------------------------+                                     +----------------------------+
       |                                                                |               ^
       | writes/reads JSON & UUID                                       |               |
       v                                                                v               |
+--------------------------+     polls command.json (1s)         +----------------------------+
| state_writer/            | <---------------------------------> | mods/state_writer/         |
| command.json, result.json|     writes result.json & results/   | scripting.lua +            |
| & results/<cmd_id>.json  |                                     | state_writer.dll (x86 Lua) |
+--------------------------+                                     +----------------------------+
       ^                                                                                |
       | triggers Turn N -> AI turns -> Turn N+1                                        |
+--------------------------+     writes UUID request.txt         +----------------------------+
| game_controler/end_turn/ | ----------------------------------> | mods/state_reader/         |
| end_turn.py              | <-- reads state_reader/state.json   | scripting.lua -> state.json|
+--------------------------+                                     +----------------------------+
```

### Important Runtime Details for Future Agents

1. **Command & State File IPC**:
   - `state_writer/scripting.lua` polls `state_writer/command.json` once per second via `TimeTrigger` (`state_writer_poll`) and also inside turn events (`FactionTurnStart`, `FactionBeginTurnPhaseNormal`, `CharacterTurnStart`, `CharacterTurnEnd`, `FactionAboutToEndTurn`, `FactionTurnEnd`). Character events skip the read if the file was read less than 10 ms ago: they come hundreds at a time. Do not skip them completely: the timer can pause for seconds while the AI plays, and some commands are picked up on a character event.
   - Supported `turn_phase` values: `"immediate"`, `"FactionTurnStart"`, `"FactionBeginTurnPhaseNormal"`, `"CharacterTurnStart"`, `"CharacterTurnEnd"`, `"FactionAboutToEndTurn"`, `"FactionTurnEnd"`.
   - Queued commands stay in memory (`M.pending`) and write per-command outputs to `state_writer/results/<command_id>.json` (as well as `state_writer/result.json`).
   - Completed command IDs on disk are ignored across reloads unless you clear `command.json` or issue a new unique `command_id`.
   - **PowerShell quote stripping:** passing `--action-json '[...]'` to `state_writer/write.py` in Windows PowerShell strips inner double quotes; pass `--command-file` or invoke via Python `subprocess.run(...)` instead.
   - **Fatal `state_reader` getters (do not re-enable):** `ch:routed_in_battle()` (`Empire.Retail.dll+0x861e90`) and `ch:body_guard_casulties()` (`Empire.Retail.dll+0x82c550`) dereference unchecked pointers after AI battles and trigger `0xc0000005` crashes.
2. **Async Campaign Actions, AP Semantics & AI Control Sequence**:
   - `cm:force_character_force_into_stance` dispatches asynchronously (~1–2 ticks); calling `move_to` in the same callback finds the old stance (`SET_CAMP`/`MUSTER` force `mp=100`).
   - `character:action_points_remaining_percent()` (`movement_percent` in snapshots) is **inverted** (percent spent): **`0` = ready / full AP**, **`100` = exhausted / blocked**.
     **Live probes 1 Dec 2026:** after a scripted move it behaves like a "moved this turn" flag. It reads `100` after the first move that starts in the field (or the second after leaving a settlement), while the army can still walk on: Pál read `100` after 12 tiles and walked 25 more. The real budget was about 37 open tiles at `action_points_per_turn` 3168 (~86 per tile). The character interface (78 methods, listed by the `probe_character_api` bridge action) has no other movement getter. `run_turn.py` therefore estimates movement left from the distance walked (`movement_estimated`) and treats a refused onward move as exhaustion, not a stuck move.
   - **Hostile settlements:** `move_to` is refused close to an enemy city, at a distance that varies (≤7.07 refused / 7.28 reached at Philippopolis; 8.06 refused / 9.06 reached at Eblana). A supporter 7.3 or 7.62 tiles from Philippopolis joined the assault; one at 10 tiles did not. Two `attack` orders on one city resolve one after another and do not combine. `stage_near_settlement` uses a 2-tier adaptive ring: inner default `5.10–5.80` tiles (`SETTLEMENT_SUPPORT_RADIUS = 6.0`), auto-promoted on refused inner moves to outer `7.28–7.62` tiles (`HOSTILE_SETTLEMENT_STAGING_RING_OUTER`, `SETTLEMENT_SUPPORT_RADIUS_OUTER = 7.62`).
   - Scripted `move_to` resolves instantly while the game runs in the background (the army is on the target tile at the first readback ~0.3 s later).
   - **An `attack` halts every army that marches in the same packet** (measured 26 December 2026: 15.6-18.1 tiles instead of 18.2-37.5). `executor.build_state_writer_batches` therefore sends all marches first and each attack in its own later packet; several marches in one packet are fine. Do not repeat a finished march: a new order can grant free movement.
   - **Orders after a move or attack:** `split_later_orders` holds back `recruit_unit`, `MUSTER`, `SET_CAMP`, `AMBUSH` and `RAIDING` for an army that also moves or attacks. `run_turn.py` validates and sends them after the state readback of the same step (audit event `later_orders`), or returns them to the model with a reason.
   - `cm:leave_garrison` is a **no-op stub** in `empire.retail.dll` (`0x107423b0`); settlement exit uses `cm:move_to` or `cm:attack`.
   - **Verified live AI movement sequence** (neutral & enemy, field & settlement): `move_to(..., queued=false)` at `FactionTurnStart` (using `enable_movement_for_character` first + `"enable_faction_movement": false` if faction-locked) -> `disable_movement_for_character` at `FactionBeginTurnPhaseNormal` before CAI acts -> `enable_movement_for_character` / `enable_movement_for_faction` at `FactionTurnEnd`. Target tiles must be walkable and clear of shore/enemy settlement Zone of Control.
   - **Verified live AI attack on player city**: `attack(..., target_region_key=..., queued=true)` at `FactionBeginTurnPhaseNormal` resolves the region's garrison defender CQI, marches to besiege the settlement (`under_siege=true`), and raises `popup_pre_battle` (`pending_battle.is_active=true`).
   - `cm:unlock_technology(faction_key, tech_key)` only sets `is_locked = false` so a tech can be researched later; it does not grant/complete the tech.
   - `cm:instantly_dismantle_building(slot_key)` downgrades by one level per call (multiple calls are needed to clear a Tier-N building to empty).
   - `disable_end_turn` (`cm:disable_end_turn`) + `force_end_turn` (`cm:end_turn`) allow holding/resuming AI turns while `TimeTrigger` keeps polling.
3. **UI Gotchas in ATTILA**:
   - Global `UIComponent` is a callable `table` in live Attila Lua (not `type == "function"`), so raw child pointers returned by `root:Find(...)` must always be wrapped via `pcall(UIComponent, ptr)`.
   - Clicking `button_end_turn` opens `end_turn_warning` (`children: both_group -> button_tick, button_cancel`) whenever idle/unmoved/research/assignment reminders exist.
   - `ally_attacked` (`button_parent -> button_join_defender / decline_button`) dismisses cleanly via `UIComponent:SimulateLClick()`. On `diplomacy_dropdown`, child buttons inside hidden `button_set1`/`button_set3`/`button_set4` still report `visible=true`, so callers must filter to the visible `button_set*` container (`button_set2` for incoming offers); furthermore `SimulateLClick()` returns `true` without closing `diplomacy_dropdown`, so `end_turn.respond_diplomacy_popup` uses a Win32 `PostMessageW` (`WM_MOUSEMOVE`/`WM_LBUTTONDOWN`/`WM_LBUTTONUP`) fallback at the button's client coordinates (verified live for `button_accept` at `(960, 1042)`).
   - `cm:force_diplomacy` silently ignores literal `"all"` as the `diplomacy` type string; `state_writer/scripting.lua` expands `"all"` to the 31 explicit diplomacy strings (`target_faction_key="all"`, `bidirectional=true`) while leaving Lua `force_declare_war`, `force_make_peace`, and `faction_offers_peace_to_other_faction` functional.
   - `state_writer/scripting.lua` also implements `respond_battle` (`popup_pre_battle`, `autoresolve_panel`, `button_set_siege -> button_continue_siege`, `popup_battle_results`), `respond_dilemma`, `respond_diplomacy`, and native siege orchestration (`probe_siege`, `build_siege_equipment`, `maintain_siege`, `initiate_siege_assault`).
   - Initiating End Turn overwrites Attila's rolling `auto_save.save` file when turn processing begins.

4. **Planning ahead (`config.PLAN_AHEAD`, `early` by default)**: in mode `early`, `draft_timing.py` learns draft durations and inter-turn gaps across `PLAYER_START`, `CLICK` (`FactionTurnEnd`), and earlier LLM turns so each faction drafts its full turn in the background in time for its hold. At `FactionTurnStart`, Python drops impossible orders (`early_turn.py`), compares maps (`change_filter.py`), and runs small parallel front agents (`front_checks.py`, up to `MAX_AGENTS = 4`, 25-60 s each) on changed fronts while `early_economy_dispatch` sends drafted city orders. Follow-up steps also route per-front. **Rolling sessions** (`rolling_session.py`, `ROLLING_SESSION_TURNS = 3`) keep the main session warm (Antigravity and one-faction Ollama only) across 3 consecutive turns (omitting unchanged `slots`, `distant` factions, and `ascii_map`, while always listing `build_options`, `repair_options`, and `adjacent`). **Settle checks** (`settle.py`, `SETTLE_CHECKS = True`) poll character state instead of fixed pauses, and **unfinished orders** (`unfinished_orders.py`) surface continuing multi-turn marches/attacks and refused city entries (`entry_refused`). State, results and next steps: [`faster-end-turns.md`](faster-end-turns.md).

5. **Short prompt text (`config.COMPACT_PROMPT_TEXT`, on by default)**: `prompt_format.py` writes the briefing in short records as the very last step before a prompt is sent. Validation, `prompt_facts()` and briefing comparisons keep using the structured data. The line `- Compact fields` in the rules explains the format; change both together. `campaign_data/live_test/read_compact_prompt.py` turns the text back into data for replay tools and tests. `"count": N` on `recruit_unit` is expanded into N single orders before any check.

---

## 4. Module Interfaces

### `game_controler.start_game_continue.launch_continue`

- Validates `Attila.exe`, `steam_appid.txt`, `used_mods.txt` directories & `.pack` files, TWASE, `state_writer.dll`, installed campaign Lua mods, and `.save` target (newest `.save` in `save_games` by default).
- Launches `Attila.exe` in detached mode on Windows (`DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP`) so interactive terminals do not block. Note that inside sandboxed `run_command` shells, the shell's job object terminates child processes when that shell exits, so multi-step live tests must share one shell invocation (or attach with `--reuse-running`).
- Verifies readiness by sending a `version` probe via `state_writer` (`turn_number`, `button_end_turn`, `native.status.ok`) and a fresh dump from `state_reader`.

CLI:
```powershell
python -m game_controler.start_game_continue.launch_continue --dry-run
python -m game_controler.start_game_continue.launch_continue --clear-stale-command --timeout 120
python -m game_controler.start_game_continue.launch_continue --save AI_TEST.save --clear-stale-command --timeout 120
python -m game_controler.start_game_continue.launch_continue --reuse-running
```

### `game_controler.end_turn.end_turn`

- Probes live snapshot first (`version`).
- Requires `is_player_turn == true`, `pending_battle.is_active == false`, empty `blocking_ui` (`end_turn_warning`, `dilemma`, `dilemma_popup`, `events`, `popup_pre_battle`, `popup_battle_results`, `diplomacy_dropdown`, `ally_attacked`, `dialogue_box`, `ok_cancel_dialog`, `event_popup`), and `button_end_turn` `found=true`, `visible=true`, `interactive=true`, `current_state in ("active", "hover")`.
- Executes `{"type": "end_turn"}` (`UIComponent:SimulateLClick()`).
- Polls until `turn_number > start_turn and is_player_turn == true`, then reads fresh `state_reader/state.json`.
- **Safe refusal & optional popup handlers**: by default stops with exit code `2` on any popup (including `end_turn_warning`), battle, dilemma, or diplomacy offer. Passing `--confirm-end-turn-warning` (`confirm_warning=True`) clicks `end_turn_warning -> button_tick`. Passing `--auto-diplomacy [accept|decline]` (`respond_diplomacy_popup`) automatically answers `ally_attacked` (`SimulateLClick`) and `diplomacy_dropdown` (including `offers_panel`, `offer_response` ack, and `subpanel_group` checks + Win32 `PostMessageW` fallback). Library kwargs `auto_dilemma` (`respond_dilemma_popup`) and `auto_battle` (`respond_battle_popup`, handling two-stage `popup_pre_battle -> autoresolve_panel -> button_balanced` and outcome-aware `popup_battle_results`) automate unattended multi-turn tests.

CLI:
```powershell
python -m game_controler.end_turn.end_turn --dry-run
python -m game_controler.end_turn.end_turn --timeout 150
python -m game_controler.end_turn.end_turn --confirm-end-turn-warning --auto-diplomacy accept --timeout 180
```

### `ai_agent.faction_ai.watch_turns`

- **`ai_agent/faction_ai/watch_turns.py`**: Automatic turn watcher allowing the human player to play normally and click End Turn while `mk_fact_scotland` is intercepted automatically:
  1. Locks native CAI outgoing diplomacy (`force_diplomacy` `scotland -> all` `offer=false, accept=true`, `all -> scotland` `offer=true, accept=true`) and enables `state_writer.dll`'s `CAI_RespondToNeg` inline hook (`RVA 0x00D2A750`) unless `--allow-native-diplomacy` is passed, leaving native tech research and optional spending/mustering active while tracking `native_cai_treasury` (`turn_start` -> `after_cai`). While polling, handles live Human->LLM `diplomacy_request.json` -> `diplomacy_response.json` RPC evaluations via `plan_diplomacy_response`.
  2. Queues `[disable_movement_for_faction, disable_end_turn(true)]` on `FactionTurnStart` (with `min_turn` gating).
  3. When Attila fires `FactionTurnStart`, native `FactionBeginTurnPhaseNormal` finishes (with Scotland's CAI movement frozen) and `disable_end_turn(true)` holds Scotland cleanly at `FactionAboutToEndTurn`.
  4. Drains any captured AI->LLM `pop_incoming_offers`, refreshes mid-turn `state_reader/state.json` + native `query_treaty("all")`, calls `run_faction_turn(..., mid_turn=True, execute=True, save_mem=True)` which runs up to `MAX_TURN_STEPS=3` steps within one `TurnSession` (`CodexSession`, `AgySession`, `ClaudeSession`, `OllamaSession`, or `Player2Session`; kept warm up to 3 consecutive turns via `rolling_session.py` where supported) sending compact follow-up deltas whenever builds/repairs fail, armies stick, forces raise, or popups/new enemies appear (clearing `--auto-battle`/`--auto-diplomacy` popups between steps), waits via `settle.py` (`SETTLE_CHECKS = True`) for async ticks, then releases (`enable_movement_for_faction` + `disable_end_turn(false)` + `force_end_turn(true)`) and re-arms for `turn + 1`.
  5. Fail-safe `finally` recovery always unlocks movement, unpauses End Turn, clears dangling `M.pending` holds via `clear_pending`, calls `force_end_turn(true)` if the turn was held when an error or `Ctrl+C` occurred, and disables the diplomacy hook cleanly; stops cleanly on `Attila.exe` exit or blocking battle/diplomacy popups (unless `--auto-diplomacy` or `--auto-battle` is enabled).

CLI:
```powershell
python -m ai_agent.faction_ai.watch_turns --dry-run --agent agy --model gemini-3.8-flash-low --thinking low --once
python -m ai_agent.faction_ai.watch_turns --agent agy --model gemini-3.8-flash-low --thinking low
```

### `ai_agent.codex_agent` & `ai_agent.agy_agent`

- **`ai_agent/codex_agent/client.py`**: Finds `codex` on `PATH` or common Windows locations (VS Code extension, `%USERPROFILE%\.codex\.sandbox-bin\codex.exe`, `%APPDATA%\npm\codex.cmd`) and sends a prompt via `codex exec --ephemeral --skip-git-repo-check --output-last-message ... -`, with optional `--model`, `--reasoning-effort`, `--timeout`, and `--dry-run`.
- **`ai_agent/agy_agent/client.py`**: Finds `agy` on `PATH` or common locations (`%USERPROFILE%\.gemini\bin\agy.exe`, `%LOCALAPPDATA%\agy\bin\agy.exe`) and sends a prompt via `agy --input-format stream-json --output-format stream-json --print-timeout <N>s`, with optional `--model`, `--thinking`/`--effort`, `--timeout`, and `--dry-run`.

CLI:
```powershell
python -m ai_agent.codex_agent --dry-run --prompt "Reply with OK" --reasoning-effort low --timeout 30
python -m ai_agent.codex_agent --prompt "Reply with OK" --reasoning-effort low --timeout 60
python -m ai_agent.agy_agent --dry-run --prompt "Reply with OK" --model gemini-3.8-flash-low --thinking low --timeout 30
python -m ai_agent.agy_agent --prompt "Reply with OK" --model gemini-3.8-flash-low --thinking low --timeout 60
python -m ai_agent.ollama_agent --list
python -m ai_agent.ollama_agent --prompt "Reply with JSON {\"ok\": true}" --model qwen3.5:9b-q4_K_M --thinking none
```

### Automatic Rivals (`profiles.py` & `watch_turns.py`)

- **Automatic rivals** (`auto_rivals` in a profile, default 3, 0 = the profile's own list; Simple mode always uses them unless factions are hand-picked):
  - `profiles.select_ai_factions(..., "biggest_nearby")` takes the factions that border the player plus the 8 nearest, and ranks them by 10 points per region plus one per field unit, so hordes count too.
  - `watch_turns(on_player_turn_fn=...)` calls the worker while the player is in control. Once per turn the worker reads a fresh snapshot. If a rival was destroyed, the watcher ends with status `roster_changed` through the same cleanup as Pause, and the worker starts it again with the survivors plus the next biggest. Events: `rivals_chosen`, `rivals_changed`.
  - The roster is stored per campaign in `campaign_slots.json` (`rivals`), so continuing a save keeps its rivals. Profiles saved before this setting existed load with `auto_rivals = 0`.
  - Live check: `campaign_data/live_test/auto_rivals_harness.py` drives the real launcher controller and worker on a disposable save.

### `ai_agent.player2_agent`

- **`ai_agent/player2_agent/client.py`**: stdlib `urllib` client for the Player2 desktop app's local API (`http://127.0.0.1:<port>/v1`, port from `%APPDATA%/game.player2.client/api.port`, default 4315). Every request sends `player2-game-key: PLAYER2_GAME_CLIENT_ID`. `/health` + `/joules` (preflight: app running, signed in, balance), `/catalog/models?kind=llm` (model discovery; patron-only models only for patrons), streamed `/chat/completions` (`stream: true`; unstreamed calls hit a ~60 s gateway timeout on Player2's side) with `response_format: json_object` and no `model` field (the player's model in the app; a chosen launcher model is only sent as `player2-suggested-model` with `player2-resource: PLAYER2_RESOURCE`, effective once Player2 registers that feature). 401/402/429 become clear errors. Quick busy errors (429/500/502/503 back within `PLAYER2_RETRY_MAX_FAILED_S`) are retried after `PLAYER2_RETRY_DELAYS_S` only when `PLAYER2_RETRY_MIN_ATTEMPT_S` remains; slow failures are not retried (they were billed). A stream without `[DONE]`/`finish_reason` is an error. `stop_heartbeat()` runs when the launcher's LLM session ends. A daemon heartbeat pings `/health` every `PLAYER2_HEARTBEAT_S` and stops after `PLAYER2_HEARTBEAT_IDLE_S` without a call. `Player2Session` keeps history client-side, capped at `PLAYER2_HISTORY_TOKENS` (estimated).

```powershell
python -m ai_agent.player2_agent --status
python -m ai_agent.player2_agent --prompt "Reply with JSON {\"ok\": true}"
```

### `ai_agent.ollama_agent`

- **`ai_agent/ollama_agent/client.py`**: stdlib `urllib` client for the running Ollama app (`OLLAMA_HOST` or `127.0.0.1:11434`): `/api/version` (preflight), `/api/tags` + `/api/show` (model discovery; embedding-only models skipped, thinking levels only for models with the `thinking` capability), streamed `/api/chat` with `format: "json"`, one fixed `num_ctx` per model (`OLLAMA_NUM_CTX` capped by the model limit; Ollama's 4096-token default would silently cut 5k–18k-token turn prompts, and mixing sizes reloads the model), conservative client-side size checks, `done_reason: length` reported as an error, `think` = `false`/`low`/`medium`/`high`, `keep_alive`, an end-to-end deadline of at least `OLLAMA_MIN_TIMEOUT_S`, and an error instead of a silently cut prompt. `OllamaSession` keeps the conversation client-side and drops the oldest exchanges when it would no longer fit.

---

## 5. Current Truth Matrix (Tested vs. Pending)

### Offline Verification (`unittest`)
- Command: `python -m unittest discover -s tests -v` (**`697` non-`lupa` tests passing out of `736` total** on 27 Dec 2026; the 39 `test_state_writer.py` Lua tests require an optional `lupa` wheel matching the active Python version).
- Covers Lupa Lua execution (when `lupa` is installed), PE/DLL & install safety, `end_turn` + popup/dilemma/battle/Win32 handling, `codex_agent` / `agy_agent` / `claude_agent` / `ollama_agent` / `player2_agent` sessions, briefing/executor/planner/imperial/memory/faction_lore/chat logic, `early`-mode plan-ahead (`plan_ahead`, `early_turn`, `change_filter`, `front_checks`, `draft_timing`), 3-turn rolling sessions (`rolling_session`), compact prompt round-tripping (`prompt_format` / `read_compact_prompt`), settle polling (`settle`), `later_orders` & `unfinished_orders`, and desktop launcher/overlay/worker smoke checks.

### Live CLI Verification (`codex_agent`, `agy_agent`, `claude_agent`)
- **Proven live (standalone CLI round-trips, outside Attila)**:
  - `codex_agent`: Discovered `%USERPROFILE%\.vscode\extensions\openai.chatgpt-...\bin\windows-x86_64\codex.exe` (or `PATH`), executed `--reasoning-effort low`, and returned `"OK"`.
  - `agy_agent`: Discovered `%USERPROFILE%\.gemini\bin\agy.exe` (or `PATH`), executed `--model gemini-3.8-flash-low --thinking low` via `stream-json`, and returned `"OK"`.
  - `claude_agent`: Discovered `claude` on `PATH` / local install, executed JSON stream round-trips cleanly.

### Live In-Game Verification (`Attila.exe` / MK 1212 AD)
- **Proven live**:
  - Cold-boot Continue/save launch with all 12 MK 1212 AD mods + `state_writer`/`state_reader` readiness (`auto_save.save`, `AI_TEST.save`, `AI_SUICIDE_TEST.save`, `AI_POLICY_PROBE.save`).
  - Safe preflight and `button_end_turn:SimulateLClick()`, stopping on `end_turn_warning` by default (`blocked_after_click`, exit `2`) and refusing re-click while open (`blocked`, exit `2`).
  - `--confirm-end-turn-warning` confirming `end_turn_warning -> button_tick`, entering AI turn phase, and stopping safely on live AI interruptions: `diplomacy_dropdown` and `popup_pre_battle` (`pending_battle.is_active == true`).
  - Exact `cm:move_to` on human general (`cqi=46`, `AI_TEST.save` Turn 1) plus live proof of inverted `action_points_remaining_percent()` semantics (`0` ready vs `100` exhausted).
  - Exact-coordinate AI `cm:move_to` (`FactionTurnStart` `queued=false` + `FactionBeginTurnPhaseNormal` character lock + `FactionTurnEnd` unlock) on `AI_SUICIDE_TEST.save` Turn 4:
    - Neutral settlement-exiting AI army (`mk_fact_wales`, `wal35`, `(102, 590, in_settlement=True)` -> `(108, 587)` in Exp 19 and `(109, 587)` in Exp 20, `in_settlement=False`, preserved through `FactionTurnEnd` & `POST`).
    - Enemy field armies (`mk_fact_scotland`, unlocked beforehand: `sco38` `(142, 617) -> (138, 617)` and `sco41` `(140, 618) -> (137, 618)` in Exp 20, both preserved through `FactionTurnEnd` & `POST`).
  - Enemy AI settlement attack on player city (`AI_SUICIDE_TEST.save` Turn 4, `attack` at `FactionBeginTurnPhaseNormal` with `target_region_key="att_reg_britannia_inferior_eboracum"`, `queued=true`): besieged `att_reg_britannia_inferior_eboracum` (`under_siege=True`, `defender_cqi=473`) and opened `popup_pre_battle` in both Exp 12B (`sco38`) and Exp 22 (`sco41`, alongside `wal35` & `sco38` `move_to`).
  - Direct AI state manipulation: `force_declare_war`, `force_make_peace`, `faction_offers_peace_to_other_faction`, `unlock_technology`, `construct_building`, `instantly_dismantle_building`, `force_character_force_into_stance`, `disable_movement_for_*`, `disable_end_turn`, `force_end_turn`, `clear_pending`, `probe_slot`, `probe_character_recruit`, plus CAI policy overrides in `gpt_tools`.
  - Mid-turn hold & automatic watcher (`AI_SUICIDE_TEST.save` Turn 4 & `AI_TEST.save` Turn 1 -> Turn 2):
    - Verified live `FactionTurnStart` hold (`disable_movement_for_faction` + `disable_end_turn(true)`) lands at `FactionAboutToEndTurn` with Scotland's CAI movement frozen, `state_reader` refreshes cleanly mid-turn (`0.57s`), and `immediate` `move_to` (`cqi=38` `(142, 617) -> (138, 617)`) and `attack` (`cqi=41` -> `popup_pre_battle` at York) execute while held.
    - Verified full `python -m ai_agent.faction_ai.watch_turns --once --agent agy --model gemini-3.8-flash-low --thinking low` live on both `AI_SUICIDE_TEST.save` Turn 4 (executed `force_make_peace` `mk_fact_scotland -> mk_fact_flanders` and released to `mk_fact_france`) and `AI_TEST.save` Turn 1 -> Turn 2 (locked native diplomacy `applied=183 failed=0`, monitored CAI treasury `8000 -> 8000 (spent=0)`, executed `hold` + `move_army` `cqi=41 -> (118, 634)`, released cleanly, and `end_turn` completed Turn 2 with `state_reader` verification).
    - Verified live diplomacy popup auto-dismissal on `AI_TEST.save` Turn 1 -> Turn 2: `respond_diplomacy(choice="decline")` closed `ally_attacked` (`decline_button` via `SimulateLClick`), and `end_turn.run_end_turn(confirm_warning=True, auto_diplomacy="accept")` automatically cleared live `diplomacy_dropdown` (`mk_fact_scotland`, `mk_fact_ireland` via `button_set2/button_accept` + Win32 `PostMessageW` `(960, 1042)`) and `ally_attacked` (`mk_fact_denmark` `button_join_defender` via `SimulateLClick`), completing Turn 1 -> Turn 2 (`elapsed_s: 28.25`).
  - Verified live 4-direction native diplomacy on `AI_TEST.save` Turn 1 -> Turn 2: directional `lock_faction_diplomacy` (`applied=183 failed=0`, `scotland -> all` `offer=false, accept=true` and `all -> scotland` `offer=true, accept=true`), Human->LLM `propose_deal(england -> scotland, "non_aggression_pact")` intercepted by `Hook_CAI_RespondToNeg` (`RVA 0x00D2A750`) and accepted live via `watch_turns.handle_pending_diplomacy_request` (`accepted=true`, `outcome=1`), AI->LLM `propose_deal(france -> scotland, "non_aggression_pact")` captured in `pop_incoming_offers`, LLM->AI `propose_deal(scotland -> wales/france, "non_aggression_pact", offer_gold=1500/4000)` evaluated by native CAI without blocking/crashes (`ai_evaluated outcome=2 accepted=false`), `query_treaty("all")` + `run_faction_turn` briefing showing active `non_aggression_pacts_with=["mk_fact_england"]` & `trading_with=["mk_fact_england"]`, `end_turn` completed Turn 2, and clean `disable_diplomacy_hook`.
  - Verified live settled direct `recruit_unit` + full 10-turn dual-personality live runs (`AI_TEST.save`, `mk_fact_scotland`, `agy` + `gemini-3.8-flash-low`):
    - Settled land recruitment (`state_writer.dll` `FactionProvince + 0x94` / `Obj8b::PopulatePool` / `Obj8b_BaseTryRecruit`) requires `MUSTER` even when `in_settlement=true`; queued units (`mk_sco_t1_highlanders`, `mk_sco_t1_ettrick_archers`, `mk_sco_t1_pikemen`, `mk_sco_t1_sergeants`) completed training across turns (`9 -> 11 -> 13` and `8 -> 10`).
    - `Warlord` (`scotland_warlord.txt`, 10/10 turns `Turn 1 -> Turn 11`): built both armies via `recruit_unit`, switched to `DEFAULT`, declared war on `mk_fact_wales` and marched south when Caernarvon was undefended, kept replacement colonels visible after William fell, sent accepted `offer_peace` on Turn 7 after losing both field armies, then recruited Alexander (`cqi=45`) near Edinburgh (`1 -> 3 -> 5` Highlanders) and upgraded Inverness agriculture.
    - `Defensive` (`scotland_defensive.txt`, 10/10 turns `Turn 1 -> Turn 11`): kept both armies garrisoned (`hold`) inside Edinburgh/Inverness all 10 turns (`war=[]`), respected `locked_slots` until Turn 10 growth unlocked Inverness cattle tier 2 (`construct_building`), and proposed peaceful treaties (`propose_deal` NAPs to England, Connacht, Wales).
    - Auto-handled Turn 2 dilemma (`event_dilemma`), two-stage `popup_pre_battle` -> `autoresolve_panel -> button_balanced`, and `popup_battle_results -> button_release`/`button_ok` across all 20 AI turns; confirmed native CAI still spent treasury on 3 turns (`2231`, `2550`, `4781`).
  - Verified live multi-turn walled-city siege handling (`AI_SUICIDE_TEST.save` Turn 4 -> Turn 7 via `watch_turns`, `mk_fact_scotland` vs walled human `att_reg_britannia_inferior_eboracum`):
    - Turn 4 initiated siege without artillery, waited for march arrival, queued `battering_ram_light` + `siege_tower_8m_light` + `siege_ladder_8m`, and called `PreBattle_MaintainSiege` (`before_state=1 -> after_state=12`, clearing `Available Defences` popup cleanly).
    - Turn 5 tracked replacement general `cqi=716` (`is_besieging=true`, `turns_besieged=1`, `turns_until_surrender=8`, `can_assault=true`) and maintained siege cleanly via `maintain_siege`.
    - Turn 6 launched `initiate_siege_assault` (`assault_initiated=true`), resolved battle with `--auto-battle autoresolve`, captured York (`owner="mk_fact_scotland"`, `under_siege=false`, `garrison_unit_count=8`), and reached Turn 7 player turn cleanly.
  - Direct `attack` on a **player field army** (`AI_ARMY_IN_OPEN.save`, `mk_fact_scotland` vs human `mk_fact_england` King `John` `cqi: 46`) — both direct Turn 4 execution (`popup_pre_battle` -> `autoresolve` -> `popup_battle_results` `button_kill` -> Turn 5 with battle casualties on both sides) and multi-turn `agy` `watch_turns` flow (Turn 4 -> Turn 7, including `attack_army` `queued=not mid_turn` immediate march fix and `watch_turns` AI-turn popup clearing during `wait_for_hold_trigger`).
  - Sea embarkation & coastal landing (`#13`, `AI_TEST.save` Turn 1 -> Turn 2): `cqi=38` marched from Edinburgh `(118, 632)` into the North Sea `(132, 640)` (`is_at_sea` / `region=None`) and landed back on Eildon `(130, 639)` on Turn 2.
  - Force & roster management (`#14`, `AI_TEST.save` Turn 1): live native calls verified `probe_force_management` (`2/3`), `raise_army` (`force_cqi=305`, `cqi=42`), `transfer_units` (`9->8` / `1->2`), `appoint_general` (`cqi=43`), `merge_units`, and `disband_unit` (`8->7`), plus Turn 2 LLM `transfer_units` (`4` units) after fixing `unit_commander_cqi` in `briefing.py`.
  - 15-turn Scotland conquest + native CAI governance/research/spending audit (`AI_TEST.save` Turn 1 -> Turn 16, `agy` + `gemini-3.8-flash-low`): Scotland cleared Turn 6 `war_declared` (`button_ok_war_declared`), declared war on Ireland Turn 3, crossed the Irish Sea Turn 4, captured Dublin Turn 8, eliminated Ireland by Turn 15, and constructed cattle tier 2 upgrades on Turns 7 and 10 (Wales declined repeated NAP offers). Native CAI kept research active all 15 turns (`35` `ResearchStarted`), dynamically tuned taxes (`563` `GovernorshipTaxRateChanged`), assigned governors (`36` `GovernorAssignedCharacterEvent`, including Dublin), and built upgrades autonomously on 4 turns (`2550`, `230`, `2231`) while agents remained minimal in MK 1212 AD (`5` worldwide, `0` Scotland, `0` agent action events). Plus verified live `#11` multi-deal serialization (`wales` -> `ireland` -> `england` in one turn, zero world-negotiation lock collisions).
  - Bounded intra-turn follow-up loop (`#19`), `#18` memory/lessons, and `repair_building` healthy-slot guard (`AI_TEST.save` Turn 1 -> Turn 3, `codex` + `gpt-6-luna` `thinking="high"`): verified native `repair_building` ABI guard on healthy slot (`status="error", ok=false, message="building is already at 100% health"`) and 2 live `watch_turns` turns where `CodexSession` (`exec --json` + `exec resume`) executed bounded Step 2 follow-up construction retries, locked failing slots across steps/turns, and populated `lessons` + `recent_history`.
  - **Long-run & native-engine verifications (23–24 Nov 2026 — see [`experiment-log.md`](experiment-log.md)):**
    - Speed optimizations (`optimized_v3`): End Turn wall time `-47.5%`, held time `-56.0%`, unlogged overhead `-85.8%` (`2.29s/turn`), speculative Step-1 fan-out cache hits verified live.
    - 100-turn MK 1212 AD stress test (`443` AI turns, `97.2%` validation accuracy, `11.35s` avg hold) and 74-turn Vanilla ATTILA WRE/ERE stress test (`142` AI turns, `97.4%` validation accuracy, seamless `council -> hybrid -> full` Imperial Scaling transitions).
    - Engine-verified legal buildables (`nat.probe_slot(..., "buildables")` -> **6/6 (100%)** live construction acceptance vs `27.8%` prior), recurring faction finance (`nat.probe_faction_finance`), native `nat.attack_garrison` on undefended settlements, and `only_if_besieging` auto-siege follow-ups all verified live.
  - **Faster End Turns (`PLAN_AHEAD = "early"`, 25–27 Dec 2026 — see [`experiment-log.md`](experiment-log.md)):**
    - Eight 10–20 turn A/B pairs across Vanilla ATTILA (`gpt-6.1-terra` low), Dawnless Days (`gemini-helium-low`), and MK 1212 AD (`gemini-helium-low`): **15–37% shorter End Turns** (Vanilla 2-faction median `54.8–56.1 s` vs. `82.3–87.4 s`; Dawnless Days median `35.4 s` vs. `43.8 s`; MK 1212 AD `66.2–68.2 s` vs. `79.1–80.2 s`) with comparable city counts.
    - 4-faction Vanilla ATTILA live block (`draft_timing_4fac_terra`, `gpt-6.1-terra` low): `82.50 / 70.66 / 94.94 s` (avg hold `13.3 s`/faction, `draft_wait = 0.00 s` on 11/12 turns, `early_economy_dispatch` overlapping 2.3–3.4 s of city dispatch).
    - Engine & bridge fixes verified live: `military_access` & `make_tributary` deal terms, horde-to-settled province recruitment, exact MK 1212 DLL building costs (`buildable_cost_json`), `settle.py` dynamic polling (~4 s saved/turn), `unfinished_orders` + `hold` step-aside cancellation, `entry_refused` tracking, `later_orders` post-move stances/recruits, attack-after-march packet splitting, and `MUSTER -> DEFAULT` live probes (`probe_muster`–`probe_muster4`: restores movement for plain marches while recruits train, but Attila keeps `MUSTER` and blocks field attacks/adjacent marches until training completes; attacks at the gate still work).
- **Not yet proven live (pending next live Attila run):**
  - Live `world_vassals` collection across all active factions during `prepare_briefing`, besieged-city attrition (`siege_attrition_risk`), and `homeless_survival_crisis` behavior in a real campaign.
  - Live `UninstallCaiRespondHook` across quit-to-main-menu -> reload save without restarting Attila, and live lump-sum gold capture from the human diplomacy offer UI.
  - Live end-to-end AI-vs-AI walled assault without a human defender, and live `repair_building` on an actually damaged slot (`health_pct < 100%`).
