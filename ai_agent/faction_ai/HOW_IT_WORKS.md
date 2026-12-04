# How `faction_ai` Works (Quick Guide)

This folder controls campaign factions using `codex` or `agy`. By default, it plays Scotland while you play England. Add Wales with `watch_turns --also-watch mk_fact_wales`. Each controlled faction has its own personality and memory.

## Files in This Folder

0. **`config.py` — Easy defaults:**
   - Edit `AGENT` (`"agy"`/`"codex"`), `MODEL`, `THINKING`, `PROMPT_NAME`, `MAX_HISTORY` (`15`), `MAX_TURN_STEPS` (`3`), `NEARBY_RADIUS`, or `DEBUG_ORDER_REASONS` (`False`) in one place; CLI flags still override them anytime.
   - *Per-faction AI*: `FACTION_AI` maps any watched faction to `AISettings(agent, model, thinking)`. Either CLI can be used by any faction. An unlisted faction uses the session defaults from `--agent`, `--model`, and `--thinking` or the global defaults in `config.py`. Inside an assignment, `None` uses the selected CLI's default for that setting. Turn plans and chat replies use the profile of the faction making the decision. Use the watcher's `--dry-run` to inspect the selected settings.
   - Add a personality filename to `FACTION_PROMPTS` for each additional faction and repeat `--also-watch FACTION` to include them in the campaign.
1. **Personality prompts (`prompts/`) — Edit these to change how the AI thinks:**
   - [scotland.txt](prompts/scotland.txt) — Balanced, cunning rival (default).
   - [scotland_builder_diplomat.txt](prompts/scotland_builder_diplomat.txt) — Focuses on peace treaties, city upgrades, and defense.
   - [scotland_defensive.txt](prompts/scotland_defensive.txt) — Cautious defensive builder; guards homeland cities, preserves treasury, avoids offensive wars.
   - [scotland_warlord.txt](prompts/scotland_warlord.txt) — Aggressive conqueror; clears distant wars and concentrates armies on field armies and unwalled cities.
2. **`briefing.py` — Shrinks `state_reader/state.json` (~4 MB) to ~7-10 KB compact JSON:**
   - Pulls Scotland's mobile field armies (including stationed forces, replacement colonels after general death, true-only sea/naval/siege/march/ZoC/attrition/replenishment flags, `units` roster with per-card `idx`/`key`/`pct`/`cqi` and `cmd` via `unit_commander_cqi`), `force_management` (`army_count`, `army_cap`, `can_raise_army`, affordable general `candidates`), static zero-upkeep city garrisons (`garrison_unit_count`), built city slots (exposing `health_pct` and `repair_options` only when damaged `< 100%`) & valid `build_options` (omitting empty slots and filtering `locked_slots`), live `recruit_options` (marking `instant: true` for mercenary/levy pools), sparse `rebellion_risk`/`rebel_army_present`/`threatened` region alerts, Fog-of-War & ambush spotting filtering (`respect_fog_of_war=True`), treasury/food/public order, active treaties & `incoming_offers`, nearby neighbors (including who they are at war with), and relevant `recent_events`.
   - The shared prompt teaches ordinary army positioning for reinforcements. Nearby defending armies and garrisons appear as possible support, and `land_garrison` uses unit count and known roster strength and headcount, including free units. Attila determines which forces participate.
   - Flips Attila's movement numbers so `movement_remaining_pct: 100` means full movement and `can_move: true/false` is explicit.
   - When cached or probed from live `state_writer.dll` (`terrain_map.py`, cached per campaign + `used_mods.txt` hash in `cache/*.twmap`), attaches a compact strategic theater overview and up to 2 focused 1:1 tactical patches with aligned X/Y coordinate rulers and `z` enemy ZoC rings (`=== CAMPAIGN TERRAIN & TACTICAL MAP ===`) plus local `stuck_move` reroute patches.
3. **`memory.py` & `memory/<faction>.json` — Long-term memory across turns:**
   - Each turn uses a single turn session (so follow-up Steps 2/3 within the turn keep Step 1's context via compact delta JSON), and saves a compact JSON file (`current_goal`, `plan_notes`, auto-diffed `milestones` capped at `MAX_MILESTONES=10`, `declined_deals`, human `pending_human_deals` reconciliation, AI-curated `lessons` capped at `MAX_LESSONS=8`, `locked_slots`, last `MAX_HISTORY=15` turn notes, `last_order_results`, and bounded internal `_turn_checkpoints` for save-reload rollback sync) to disk for the next turn.
   - Keeps up to `MAX_COMBAT_HISTORY` verified observations and unresolved attack attempts with ownership, siege progress, casualties and any matching engine result. The writer's acknowledgment only records dispatch. The final allowed planning step still gets an outcome check.
   - Delete `memory/<faction>.json` anytime to reset the AI's memory.
4. **`planner.py` — Talks to `codex` or `agy`:**
   - Combines the personality prompt + saved memory + turn briefing (plus Human->LLM diplomacy RPC evaluation when the player opens diplomacy), maintains a single `TurnSession` (`CodexSession` `exec resume` or `AgySession` `stream-json` pipe) across bounded follow-up steps in the same turn, conditionally attaches repair/terrain/rebellion/attrition/levy rules only when active to avoid prompt bloat, and parses the AI's JSON decision (`move_army`, `attack_settlement`, `maintain_siege`, `build_siege_equipment`, `attack_army`, `set_stance` including `DEFAULT`/`SET_CAMP`/`MUSTER`/`MARCH`/`AMBUSH`/`RAIDING`, `recruit_unit`, `raise_army`, `appoint_general`, `transfer_units`, `merge_units`, `disband_unit`, `hold`, `construct_building`, `repair_building` when damaged buildings exist, `dismantle_building`, `declare_war`, `offer_peace`, `propose_deal`, `break_treaty`).
5. **`executor.py` — Safety validator + Attila command builder:**
   - Checks army IDs, movement readiness, sea/naval guards, `in_settlement` stance rules, `is_walled` siege initiation (`attack` + delayed `build_siege_equipment` `"auto"` + `maintain_siege`), `can_assault` gating for besieging armies (`maintain_siege` while building vs `initiate_siege_assault` once `can_assault: true`), up to 3 `recruit_unit` orders per army per turn with 2-batch `MUSTER` -> `recruit_unit` sequencing, force cap & non-commander checks for `raise_army`/`appoint_general`/`transfer_units`/`merge_units`/`disband_unit`, treasury budget, building/repair options (only under `100%` health and not under siege), and war/active-treaty preconditions before touching the game.
   - Supports both pre-turn scheduling (`FactionTurnStart`, `FactionBeginTurnPhaseNormal`, `FactionTurnEnd`) and mid-turn scheduling (`mid_turn=True`, `immediate` execution while held at `FactionAboutToEndTurn` after CAI has already run).
6. **`run_turn.py` — Run one turn manually:**
   - Safe by default: without `--execute`, it never touches Attila or `state_writer/command.json`. With `--refresh-state --execute`, it also probes live settled/horde recruitment pools (`probe_character_recruit`), active sieges (`probe_siege`), and runs the bounded intra-turn follow-up loop (`--max-steps`, default `3`) inside one `TurnSession` whenever deals reject, builds/repairs fail, armies stick, forces raise, popups resolve, or new enemies appear.
7. **`watch_turns.py` — Automatic turn watcher (hands-free multi-turn play):**
   - `--max-steps` overrides the planning budget for every watched faction. `followup_triggers_at_limit` shows which conditions were still eligible for another call.
   - With `--chat-dir`, either watched court can initiate a conversation from its planning turn. The other court responds immediately using its own personality, memory and briefing. The acting court sees the reply and can keep talking or revise its orders. Draft orders wait for the exchange to finish. Talks use their own model calls and carry no fixed message, length or round cap.
   - Each court sees its own talks in `diplomatic_court_chat` and `diplomatic_player_chat`, and can store compact takeaways in `diplomatic_notes`. The human player can talk live during their turn using `python -m ai_agent.faction_ai.diplomatic_chat <chat-dir> --interactive` (or pass `--chat-console` to `watch_turns` to pop open the chat terminal automatically). Live replies refresh `state.json`, reuse the court's previous turn session until its next turn starts, and feed recent chat into the native diplomacy offer hook. Attila's diplomacy orders handle actual treaties and payments.
   - Locks Scotland's outgoing native CAI diplomacy (`force_diplomacy` + `enable_diplomacy_hook`) while leaving incoming proposals & Human->LLM diplomacy RPC live, and logs `native_cai_treasury` spending deltas (`turn_start` -> `after_cai`).
   - Arms a `FactionTurnStart` hold (`disable_movement_for_faction` + `disable_end_turn(true)`) so you can play England normally and click End Turn whenever ready.
   - Holds Scotland at `FactionAboutToEndTurn` (with native CAI movement blocked), pulls a fresh mid-turn `state_reader/state.json` + `query_treaty("all")` + `pop_incoming_offers`, runs `faction_ai`, executes orders, saves memory, releases the turn (`enable_movement_for_faction` + `disable_end_turn(false)` + `force_end_turn(true)`), and automatically re-arms for the next turn.
   - Fail-safe `finally` recovery always unlocks movement, unpauses End Turn, clears pending holds, and disables the diplomacy hook on errors, timeouts, invalid JSON, or `Ctrl+C`, and stops cleanly if `Attila.exe` exits or a blocking battle/diplomacy popup opens (unless `--auto-diplomacy`, `--auto-battle`, or `--interactive` pause/resume wait mode is passed).

## Useful Commands

- **Automatic multi-turn watcher (recommended while playing England):**
  ```powershell
  python -m ai_agent.faction_ai.watch_turns --agent agy --model gemini-3.8-flash-low --thinking low
  python -m ai_agent.faction_ai.watch_turns --agent codex --thinking medium
  ```
  *(Useful flags: `--once` or `--max-turns N`, `--dry-run`, `--prompt-file ai_agent/faction_ai/prompts/scotland_warlord.txt`, `--faction mk_fact_scotland`, `--memory-file ...`, `--continue-on-error`.)*

- **Scotland and Wales in the same campaign.** A single watcher handles the factions in Attila's turn order. It uses the Wales personality in `config.FACTION_PROMPTS` and keeps a separate memory file for each faction in the campaign directory. `--max-turns` counts controlled faction turns.

  ```powershell
  python -m ai_agent.faction_ai.watch_turns --also-watch mk_fact_wales --agent codex --model gpt-6-luna --thinking medium --interactive --continue-on-error --memory-dir campaign_data/england_test/memory --chat-dir campaign_data/england_test/chat --chat-console
  python -m ai_agent.faction_ai.diplomatic_chat campaign_data/england_test/chat --interactive
  python -m ai_agent.faction_ai.diplomatic_chat campaign_data/england_test/chat --to mk_fact_wales --text "What terms would your court accept?"
  ```

  Campaign messages arrive in the recipient's next turn briefing. Factions can send each other messages and use validated orders for any actual deals. The native diplomacy interception hook still handles the primary watched faction. Native AI handles in-game offers addressed to any additional faction.

- **Preview the briefing & prompt for free (no AI call, no game touch):**
  ```powershell
  python -m ai_agent.faction_ai.run_turn --no-ai
  ```

- **Dry-run one turn with light Gemini (`gemini-3.8-flash-medium`) or Codex:**
  ```powershell
  python -m ai_agent.faction_ai.run_turn --agent agy --model gemini-3.8-flash-medium --thinking medium
  python -m ai_agent.faction_ai.run_turn --agent codex --thinking medium
  ```

- **Run one turn manually while playing a campaign (during your turn, before clicking End Turn):**
  ```powershell
  python -m ai_agent.faction_ai.run_turn --agent agy --model gemini-3.8-flash-medium --thinking medium --refresh-state --execute
  ```
  *(Pass `--prompt-file ai_agent/faction_ai/prompts/scotland_warlord.txt` or `scotland_builder_diplomat.txt` to switch personalities.)*
