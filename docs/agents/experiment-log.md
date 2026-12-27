# Experiment log

[Earlier local prototype archive notes (gitignored `gpt_tools/`)](../../gpt_tools/docs/experiment-log.md)

## 21 November 2026 — Interactive turns and campaign features

Tests used the installed Steam build of Total War: ATTILA with Medieval Kingdoms 1212 AD, England as the human player and Scotland as the controlled faction. The launcher confirmed 12 mod packs, 85 active factions on `AI_TEST.save` turn 1 and a ready writer bridge. The installed main campaign reader and writer Lua files matched the repository copies. The game used disposable saves and separate test memory. The test runner preserved the rolling autosave.

### Reproducing the wait before Scotland

The earlier run stopped logging after `End turn trigger result: triggered`. That output acknowledges a click. On the rerun, the game still reported England's turn and exposed `end_turn_warning` with an active `button_tick`. A second click confirmed the warning, and Scotland reached `FactionAboutToEndTurn`. This reproduces the symptom with a concrete blocker. The earlier log did not capture its blocking panel.

The hold waiter now receives its polling callback through wrappers. Interactive mode probes for blocking UI without automatic responses enabled, logs the panel once while it stays visible and reports resumption after it clears. A Marinid `diplomacy_dropdown` also appeared while the watcher was armed for Scotland. The test clicked Decline, dismissed the acknowledgement and observed the watcher resume waiting. The regression tests cover a wrapped waiter, a persistent popup, resumption and pending-hold cancellation on timeout.

### Diplomacy and state refresh

The first Codex run used `gpt-6-luna` with medium reasoning. Scotland's military-access request failed in the engine before dispatch. A follow-up non-aggression pact opened England's diplomacy popup. The test declined it, and the watcher resumed. The saved memory exposed two accounting errors. The undispatched military-access request counted as a rejection, and one decline of the non-aggression pact incremented the failure count twice. The runner now preserves the planning follow-up for an unavailable option and records one outcome for a reconciled offer.

The two-turn retest used a test prompt requesting a zero-gold non-aggression pact on each turn. On turn 1, the test selected Decline and dismissed the acknowledgement. Memory contained one decline milestone, `fails=1` and an empty pending list. On turn 2, the test selected Accept. The treaty probe confirmed the pact and memory contained both milestones, an empty pending list and no decline record for the accepted pact. The watcher returned `completed` with two handled turns and both holds released. Turn 2's End Turn warning was confirmed with a separate controller call during the run. Counter-offers were exercised with an offline incoming-offer fixture.

The live reader's stdout used the Windows code page when piped, while Python decoded the stream as UTF-8. The reader now writes UTF-8 to match the caller and the snapshot file. A turn 1 no-AI preview produced a 10,298-byte compact briefing and a 22,464-byte prompt.

### Save reload

After two handled turns, the runner closed Attila and loaded the original `AI_TEST.save` again. The reader confirmed turn 1. A no-AI preview using the same scratch memory changed `last_turn` from 2 to 0 and removed history, milestones, pending offers, declines, checkpoints and last orders. Resetting at the first turn also clears untimestamped planning notes and building locks before creating the briefing. The earlier-checkpoint and legacy fallback cases are covered by offline tests.

### Field stances and enemy Zone of Control

The first stance preflight left William inside Edinburgh. The engine acknowledged the Ambush and Encampment calls, while the snapshot still reported Default. In `AI_ARMY_IN_OPEN.save` on turn 4, William (CQI 38) was in the open in English territory. With Scotland held and action points replenished, the reader confirmed March, Ambush and Encampment from Default. It also confirmed Ambush and Encampment directly from March in the field.

The old `MILITARY_FORCE_ACTIVE_STANCE_TYPE_RAIDING` string was acknowledged and the force stayed in Default. The installed engine lists `MILITARY_FORCE_ACTIVE_STANCE_TYPE_LAND_RAID`. After changing the executor mapping, a retest in the same save read back that exact stance and the briefing displayed `RAIDING`. Live terrain rendered `z` tiles around the English army near York. A turn 4 snapshot put Epirus army 227 within 3.6 tiles of Thessalonica and its briefing emitted an `enemy_zoc_nearby` entry.

### Fog of war

With the engine reporting Ambush for William at (142, 617), England's filtered briefing hid him at 7.81 tiles from the nearest observer. A separate load moved John from (147, 611) to (146, 614). William entered Ambush again at the same position and England's filtered briefing showed him at 5 tiles. The unfiltered briefings showed William in both runs.

### Campaign cues from a winter save

The turn 4 snapshot from `AI_ARMY_IN_OPEN.save` reported season 3. Its briefing set `is_winter=true`. Bulgaria's army 239 showed `winter_attrition_risk=true`, `turns_in_enemy_regions=1` and `needs_replenishment=true` at 45.8% mean strength. France's army 63 showed the replenishment flag at 32% mean strength. England's briefing flagged York and Lincoln as threatened.

The snapshot contained no region at public order -50 or lower, no active rebel force and no populated faction levy pool. The rebellion fixture supplied an Edinburgh rebel stack and public order -80. The emergency recruitment fixture verified that an instant option submits a recruit action without a mustering action.

### Final checks

`python -m unittest discover -s tests -v` passed all 114 tests after the final game session closed. The runner restored the rolling autosave and a Windows process check confirmed that `Attila.exe` had exited.

## 21 November 2026 — Scotland and Wales against England

The single watcher queued holds for Scotland and Wales and serviced Wales first when Attila ran it first. Each faction used `gpt-6-luna` at medium reasoning, a separate personality and a separate scratch memory. England was the human faction on a disposable copy of the campaign. A test driver ended England's turn and handled its battle and diplomacy popups. Native CAI remained active for research, spending and recruitment. The native diplomacy interception hook was enabled for Scotland, while Wales used the campaign mailbox and could issue real outgoing offers.

### Opening campaign

The first run loaded `AI_ARMY_IN_OPEN.save` on turn 4 and completed 12 controlled turns through turn 9. Both factions were at war with England. Scotland attacked England's field army twice, suffered major losses and fell back. It later raised a new army at Inverness (CQI 818) with a confirmed engine result. Wales sent its main army from Caernarvon to the approach to Bristol and queued eight recruitment orders. Its main army grew from 16 to 18 unit cards. A separate Welsh force appeared during native CAI before the turn 6 model call and grew from one to five cards with LLM recruitment. England held all five settlements at each observed player-turn start in this run.

Scotland and Wales exchanged in-character messages about cooperation. Native responses declined several actual pact proposals, and Attila rejected offers containing unavailable military-access or payment actions. The Scottish peace action against Flanders was followed by Flanders disappearing from Scotland's war list. Attila rejected all seven LLM construction orders in the opening run. The test counted those as attempts and recorded zero observed completions from them. The watcher now skips other speculative empty slots in a settlement after an empty-slot rejection in the same turn. The betrayal replay submitted only one such attempt per settlement per turn. The validator also rejects zero-gold payment terms before they reach the engine.

Observed net native spending before the model ran totaled 6,587 gold for Scotland and 3,325 gold for Wales in the opening run. Inverness gained an agriculture building and a silver resource building without a successful LLM construction order for either slot. Both factions reported occupied research queues at the sampled player-turn starts. Specific technology completions for either faction remain unverified.

On turn 9 an unrelated Earldoms attack produced consecutive battle results. The final defeat-results screen stayed open even after the dismiss command acknowledged its click and a direct click on the visible check mark. The test timed out before turn 10. The cleanup command was accidentally scheduled at a future turn and also timed out. Cleanup now submits a single immediate cancellation for all pending holds. The runner has since handled the stopping point in the betrayal run and closed Attila. Battle handling now requires a visible battle panel before attempting a click, and the test harness tracks the visible panel in its retry limit. The specific Earldoms defeat-results screen remains unresolved.

### Betrayal

The second run restarted from the same save and deliberately triggered the betrayal on turn 5. England still held five settlements. The two courts exchanged assurances of cooperation on turn 4. Scotland declared war on turn 5 and told Wales, “The Scottish crown withdraws its pledge and turns its arms toward Caernarvon. Let the matter be settled on the field.” A subsequent state dump confirmed the war.

England asked Wales how it would respond. Wales replied on turn 6, “The Scots have broken their pledge and turned toward Caernarvon. Wales will defend its own soil; we will hear a truce that respects our security while we meet this betrayal.” It also opened a genuine peace offer to England, which the test driver declined, then later approached Scotland for peace. Wales kept its main army in Caernarvon and recruited a reserve. Both Scottish armies advanced southwest toward Wales through turn 7. Wales remained at war with Scotland at the start of turn 8.

A contact replay loaded the turn 7 checkpoint with the two campaign memories. Scotland initially tried peace with Wales and attacked England despite the scripted Welsh objective. On turn 8 the operator supplied a narrower attack directive. The model selected Donald (CQI 41) and issued `attack_settlement` against Caernarvon. Attila dispatched the attack against the Welsh garrison commander and moved Donald from (128, 618) to (117, 588) in Welsh territory. Caernarvon still belonged to Wales on the final snapshot. A battle at the city remains unverified.

### Prompt, terrain and timings

Removing duplicated game instructions from the Scotland personality cut the same captured opening prompt from 25,723 to 23,200 bytes. The Wales personality stays in its own file. In-character messages enter a recipient's briefing only when addressed to it. The response terms carry no direct game effect.

Wales cited the coastal approach and then advanced to Bristol in the live run. Scotland cited the mountain ridge and English zone of control, and one recorded retreat moved its army from (140, 622) to (138, 619). Scotland also called (134, 618) a bridge during the contact replay. The terrain cache showed open ground at that tile. A paired offline replay of the same Wales turn used 25,825 bytes with the map and 22,282 bytes without it. Both plans held the capital and recruited. The map plan cited the mountain and river approach, and the mapless plan emphasized enemy strength. A reproducible strategy advantage remains unmeasured.

The five complete End Turns in the opening run took 77.6–145.4 seconds, averaging 109.7 seconds with two controlled factions. The two holds averaged 59.8 seconds combined, including 33.0 seconds of model calls. The remainder averaged 49.9 seconds, including native factions, game progression and popup handling. Holding that remainder fixed and charging about 30 seconds per controlled faction projects 80 seconds for one, 110 for two, 170 for four and 289 for eight. The turn 9 timeout is excluded. The four complete turns in the separate betrayal run averaged 97.3 seconds.

Across the opening run and two replays, the watcher completed 24 faction turns and 11 complete End Turns. The 52 model calls took a median 7.0 seconds, and the slowest took 25.3 seconds. The new continuation tests cover game-order selection, cleanup after a simulated model timeout, mailbox routing, hidden battle panels, invalid payment terms and movement restored by a stance change. The final full offline suite passed all 119 tests. All three runs closed Attila and restored the rolling autosave. The temporary checkpoint clone was removed.


## Reinforcement briefing and engine-confirmed combat results

Land attack targets now show nearby friendly field armies and visible defenders that could reinforce. The 12-unit straight-line search is a planning estimate. The briefing gives the target garrison's unit count and available roster strength and headcount, and totals the units that could defend if all listed defenders participate. A move marked `stage_reinforcement` can reopen planning after the game confirms that the force moved into the candidate area.

The archived Wales turn 8 snapshots now report that Llywelyn moved closer to Bristol, England retained the city, and no battle result was available. The archived Scotland turn 5 snapshots preserve Kentigern's loss of two unit cards and average strength falling from 93.8% to 29.0%. That archive predates the new engine result fields.

A fresh held-turn replay loaded `AI_ARMY_IN_OPEN.save`, used one scripted planning call, and resolved William's attack on John in Attila. The live briefing listed Donald and York's 10-unit garrison as candidates. Attila reported `decisive_defeat` for William, and the one-call turn saved the defeat, 9 to 6 unit cards, and 96.3% to 29.7% average strength. The game closed and the rolling autosave was restored. Reinforcement participation remains unverified.

Eight of the earlier 24 faction turns used three planning calls. Six returned no orders on the third call. The other two returned a construction order and a hold. The watcher accepts `--max-steps` and reports outstanding follow-up triggers at the cap. The default is three.


## Prompt-only friendly reinforcement and live court talks

The shared planner prompt now teaches moving a supporting army into position before attacking with the other army. The special move flag and reinforcement follow-up were removed. Enemy garrisons and possible defending support still appear in the briefing.

With `--chat-dir` and two watched factions, either court can open talks before submitting orders. The reply comes from the addressed court's own profile. The acting court reviews it and can continue talking or submit revised orders. Chat calls do not use the tactical planning step limit. The asynchronous player mailbox and native structured offer handling remain separate.

An offline regression ran five exchanges in both directions under a one-step budget and verified that only the revised order was sent to the mocked writer. A real Codex Luna medium model check used an offline campaign fixture and mocked writer. Scotland asked for a non-aggression pact, Wales declined, and Scotland closed the talk without issuing an order. This flow was exercised with actual model calls. A live Attila replay of interactive court talks is pending.


## Per-faction AI providers

The watcher resolves `FACTION_AI` in `config.py` for each watched faction. The selected provider, model and effort apply to that faction's plans and to replies when it receives a live court message. The same configuration applies to a standalone planning turn. The existing player offer hook uses the primary faction's settings.

The dry-run preview showed distinct Agy and Codex assignments. An offline watcher test handled three factions in one round with two assignments and one session default. A real offline model check used Codex Luna medium for Scotland and Agy for Wales in the same conversation. Wales refused the pact and Scotland closed the talk without issuing a game order. All 124 offline tests passed.


## Player-court live diplomatic chat

The player can now hold live back-and-forth conversations with watched AI courts via `python -m ai_agent.faction_ai.diplomatic_chat <chat-dir> --interactive` (or `--chat-console` on `watch_turns` to pop open a dedicated chat terminal). Both sides can initiate: AI courts post messages to `player_faction_key` during their turns, and player messages sent during the player turn are polled by `watch_turns.handle_pending_player_chat`, which triggers a state refresh, computes a compact state delta (`build_chat_state_delta`), reuses the court's active Turn N `TurnSession` (keeping `AgySession` alive via `session_timeout_s` or transparently recovering with full context if expired), and writes the reply back to `chat_dir`.

Previous turn sessions stay open across the player turn and close when that faction's next turn starts. The next turn's prompt receives recent exchanges in `diplomatic_player_chat`, `memory.py` stores bounded turn-stamped takeaways in `diplomatic_notes` (rolled back on save reload via `sync_memory_for_turn`), and `handle_pending_diplomacy_request` forwards the recent chat thread and active session when evaluating live Attila treaty offers.

Offline tests (`test_player_live_chat_session_lifecycle_delta_memory_and_offer_hook` and `test_player_chat_recovers_after_expired_session_and_watcher_polls_chat`) verified live replies, state-delta injection, session handoff/close, `diplomatic_notes` persistence and rollback, native offer hook context forwarding, and expired-session recovery with mocked models and state refresh. All 126 offline unit tests passed (`python -m unittest discover -s tests -v`). Live in-game Attila testing of the interactive console and `--chat-console` flow is pending.


## Europe 40-turn test: Turns 1–10 (Venice, Milan, Austria)

A live 10-turn block (`AI_TEST.save` Turn 1 -> Turn 11, disposable copy `AI_TEST_EUROPE40.save`) ran Venice (`mk_fact_venice`), Milan (`mk_fact_milan`), and Austria (`mk_fact_austria`) together under `agy` (`gemini-3.8-flash-low`, `low` thinking) while `end_turn` stepped England (`confirm_warning=True`, `auto_diplomacy="decline"`, `auto_dilemma="last"`, `auto_battle="autoresolve"`).

- **Startup/IPC fix during run:** Serialized `command.json` writes across `watch_turns` and `end_turn` with a `12s` result wait in `campaign_data/europe40_test/run_block.py` after an initial Turn 1–2 `command.json` overwrite caused a `watch_lock_dip` / `respond_diplomacy` timeout.
- **Turn 1–10 outcomes (30 AI turns):** All 30 AI turns completed with zero crashes and zero validator rejections (`rejected_orders=0` across all 30 turns). Venice grew treasury `12,000 -> 20,533` with 4 armies and 11 trade deals; Milan grew `8,000 -> 12,299` with 2 armies (`20 + 14` units) and 4 NAPs; Austria grew `4,000 -> 4,196` with 4 armies, upgraded Graz's bakery, signed 2 NAPs, and entered war with `mk_fact_hre` on Turn 10. All three factions remained in garrison (`0` moves/attacks) during Turns 1–10.
- **Bugs & debloats applied after Turn 10 pause:**
  - Fixed duplicate/wrong-branch `build_options` (`briefing.py` now matches level-suffixed stems like `market_2 -> market_3` and skips buildings already built in the region, eliminating Venice's 4x `palace_3` failure loop).
  - Tracked `"already under construction"` slots in `_busy_slots` (`memory.py` + `run_turn.py` + `briefing.py`) so CAI-started construction slots are skipped for turns `T` and `T+1` (with save-reload rollback).
  - Switched `_trigger_quicksave` in `run_block.py` to `SendInput` with hardware scan codes (`Ctrl+S`), pending live check on Turn 21.
  - Debloated prompts: condensed `_order_schema_text` (`planner.py`), omitted `at_war_with`/`allied_with` for distant non-tactical trade/NAP partners (`briefing.py`), compacted `last_order_results` (`memory.py`), and omitted `ascii_map` when at peace with all armies inside cities (`briefing.py`). On the Turn 11 snapshot, prompt size dropped from `34,170 B -> 28,800 B` (Venice), `27,963 B -> 22,871 B` (Milan), and `27,729 B -> 23,099 B` (Austria), with an extra ~2.2–3.2 KB saved when `ascii_map` is omitted.
  - Updated `venice_competitive.txt` and `milan_diplomat_siege.txt` to break garrison passivity.
  - All 127 offline unit tests passed (`python -m unittest discover -s tests -v`).


## Europe 40-turn test: Turns 11–20 & Option A diplomacy hook

- **Option A (multi-faction diplomacy RPC) implemented:** Updated `state_writer/native/state_writer.cpp` (comma-separated `watched_factions` + `offer_gold`/`demand_gold` export), `state_writer/scripting.lua` (`faction_keys` list), and `ai_agent/faction_ai/watch_turns.py` (background `watch_turns_rpc` polling thread to avoid deadlocking synchronous `propose_deal` calls between watched AI courts, plus per-recipient `pop_incoming_offers` buffering). Compiled `state_writer.dll` (`174,592` bytes, SHA-256 `4fb2af1...`) and installed via `state_writer/install.py --install`. All 128 offline unit tests passed (`python -m unittest discover -s tests -v`).
- **Turn 11 movie cutscene fix (`event_movie_panel`):** The first Block 2 launch stopped at Turn 11 start when MK1212 spawned Fifth Crusade armies and opened `event_movie_panel`, pausing `TimeTrigger` past `end_turn.py`'s `20s` `state_reader` wait. Increased `wait_for_next_turn` `read_campaign_state` timeout cap to `60s` (`game_controler/end_turn/end_turn.py`), skipped permanently locking `"already under construction"` slots in `run_turn.py`, and added `Escape` cutscene recovery in `campaign_data/europe40_test/run_block.py`. All 128 unit tests passed before re-running Block 2.
- **Turn 10–19 outcomes (30 AI turns, Turn 10 -> Turn 20):** All 10 End Turns completed (`turns_handled: 30`, `watcher_status: "completed"`, zero crashes or validator rejections). Venice ended Turn 19 at `17,265` treasury, `2` regions, `4` forces, `8` trade partners, at war with `mk_fact_seljuks`; Milan ended at `19,234` treasury, `1` region, `2` forces (`20 + 14` units), `4` trade partners, `2` allies, at war with `mk_fact_genoa`; Austria ended at `1,196` treasury, `2` regions, `4` forces, `6` trade partners, at peace. Noticeable deals included Milan signing NAPs with Genoa (T13, before later war) and Provence (T15), and Venice signing NAP with Verona (T16).
- **Bugs & behavior gaps observed at Turn 20 checkpoint:**
  - **Recruitment did not stick on `FactionAboutToEndTurn`:** Milan queued `2x mk_mil_t1_militia_spearmen` on all 10 turns (`T10–T19`, `ok=True`), and Venice queued `12` units across `T17–T19`, yet Pagano stayed at `14` units and Venice's armies stayed at `15 / 19 / 14 / 10` at Turn 20 (with Milan repeatedly needing `MUSTER` stance re-applied each turn from T12–T19). Because Pagano never reached its target 16 units, Milan delayed invading Savoy every turn.
  - **Every even turn is Winter (`season=3`):** In MK1212's 2-turns-per-year cycle, `T10, T12, T14, T16, T18, T20` all report `season=3` (`is_winter=True`), causing all three AI courts to hold armies in garrison on every even turn to avoid winter attrition (`0` field moves or attacks across Turns 10–19).
  - **Slot / busy-slot gaps:** Multi-turn CAI builds (Venice project `0x4737D120`) outlasted `_busy_slots`'s 2-turn TTL (failing again on T18 after T16), and empty settlement slots locked by low population surplus still triggered `"engine rejected construction"` until added one-by-one to `locked_slots`.
  - **Quick Save shortcut:** Scan-code `Ctrl+S` still did not update `Quick Save.save` (`quicksave_ok: false`), so `AI_TEST_EUROPE40.save` fell back to `auto_save.save`.


## Europe 40-turn test: Turns 20–27 (Map attrition `!`, `notable_factions` compaction, and Bordeaux observer limit)

- **Pre-run improvements (`tests`: 131/131 passing after `end_turn.py` transition grace fix):**
  - Replaced winter-only `w` overlay with unified `!` attrition overlay (`terrain_map.py`) covering desert/swamp/marsh CGTs (`CGT_DESERT=10`, `CGT_SWAMP=2`, `CGT_MARSH=3`) year-round plus cold northern/alpine latitudes (`y > cold_y_threshold`) during winter (`season=3`), keeping Italy clear.
  - Added reversible prompt-only `notable_factions` compaction (`planner._compact_notable_factions_for_prompt`, toggled via `config.COMPACT_NOTABLE_FACTIONS=True`), trimming first-step prompt bytes from an average of `35,715 B` (Block 1, T1–9) and `31,007 B` (Block 2, T10–19) down to `25,124 B` (Block 3, T20–27; `-30%` overall) with zero briefing schema breakage.
  - Added `inactive_grace_s=20.0` in `game_controler/end_turn/end_turn.py` after Turn 20 hit a false `turn_did_not_advance_button_state_inactive` abort right as the `end_turn_warning` confirmation transitioned into AI turns, and clarified breakable treaty types in `planner.py`.
- **Turn 20–27 live outcomes (`23` AI turns logged before Turn 27 halt; `AI_TEST_EUROPE40.save` remains safely at Turn 20 start):**
  - **Active campaigns & field combat:** After Genoa declared war, Milan sent `Manuele` (`cqi 1233`) against Genoa on Turn 20 (defeat recorded in `combat_history`), rebuilt two field armies (`Valentino` `cqi 1274` + `Lodovico` `cqi 1235`), merged depleted units on Turn 21 (`merged 12->12`), marched out of Milan, and defeated Genoese general `Teodoro` (`cqi 1278`) in the field on Turn 27 (`100.0% -> 88.6%`). Venice embarked `Jacopo` (`cqi 118`, 20 units) across the Aegean toward `Attaleia` (making landfall at `(538, 297)` on Turn 27), raised a 3rd army (`Oreste` `cqi 1424`) in Candia on Turn 25, and signed a trade deal with Nicaea (`outcome=1`, Turn 25). Austria stayed in garrison (`Vienna`/`Graz`), built Graz's `silver_2` mine on Turn 21, and signed NAPs with Bohemia (T20) and Saxony (T25).
  - **Root cause of Turn 27 halt (`timeout` after Venice):** The passive human observer faction `mk_fact_england` was at war with 8 neighbors and had been reduced to a single besieged city (`att_reg_aquitania_burdigala` / Bordeaux, `garrison_unit_count=0`, `under_siege=True`). During Turn 27 after Venice ended its turn, `pending_battle_active` fired and Lua `TimeTrigger` stopped responding (`480.0s` timeout, followed by `15.0s` `version` timeout), consistent with England losing its last city and triggering campaign defeat.
  - **Additional bugs fixed after Turn 27 stop:**
    - `run_turn.py` & `briefing.py`: Added 4-turn `busy_slots` cooldown (`region_key:building_key`) when `construct_building` fails (`engine rejected construction`), stopping multi-turn retry loops on tech/superchain-blocked upgrades (`mk_bld_itakingdoms_agriculture_grain_3` in Milan/Candia, `agriculture_generic_1`, `industry_major_1`).
    - `run_turn.py`: Stopped firing `post_combat_or_siege` follow-ups when `attack` returned `queued=true` (which previously caused Venice to follow amphibious `attack_settlement` with immediate failed `build_siege_equipment` / `maintain_siege` orders on T21–T25 and T27).
    - `campaign_data/europe40_test/run_block.py`: Fixed dead movie/timeout recovery check (`et_res.get("status") == "timeout"`) and guarded final snapshot/checkpoint overwrite so aborted blocks never corrupt `AI_TEST_EUROPE40.save`.


## Europe 40-turn test completion: Turns 20–39 (Blocks 3 & 4, `120` AI turns total)

- **Pre-run improvements (`tests`: 132/132 passing in `22.265s`):**
  - Added `_enforce_observer_peace` in `campaign_data/europe40_test/run_block.py` (`force_make_peace` + `force_diplomacy` war lock for `mk_fact_england`), keeping the passive observer alive across all 20 remaining End Turns (`T20 -> T39`).
  - Fixed sailing/marching `combat_history` clutter (`memory._merge_combat_history`) so repeated `"unconfirmed"` no-battle transit rows coalesce into a single latest entry per `(army_cqi, target)`.
  - Added reversible `COMPACT_OUR_FACTION=True` prompt compaction (`config.py` + `planner._compact_our_faction_for_prompt`) formatting region slots as `"idx:type:building_key"` and omitting `pct=100.0` / `cqis` on healthy unit cards. Measured Turn 27 `our_faction` prompt bytes dropped `6,586 -> 5,295 B` (Venice), `4,218 -> 3,519 B` (Milan), and `5,960 -> 4,931 B` (Austria).
  - Rewrote `ai_agent/faction_ai/prompts/austria_alpine_survivor.txt` as an opportunistic expansionist personality.
- **Run completion (`B3: T20->30`, `B4: T29->39`, both `watcher_status: "completed"`, `turns_handled: 30` each):**
  - Prompt sizes across all 4 blocks: Block 1 (`T1–9`) avg **`35,715 B`**, Block 2 (`T10–19`) avg **`31,007 B`**, Block 3 (`T20–29`) avg **`25,033 B`**, Block 4 (`T29–38`) avg **`26,201 B`** (`~27–30%` below Block 1).
  - End-Turn wall-clock time averaged **`119.3s`** in Block 3 (`104.0s–141.6s`) and **`107.1s`** in Block 4 (`86.2s–133.0s`), with `gemini-3.8-flash-low` holding avg **`22.79s`** (B3) and **`21.81s`** (B4) per faction turn.
  - Validator rejections across all `120` logged turns stayed low (`2` across all `30` turns in B3; `10` in B4 — mostly Austria multi-`merge_units` + step-2 `seen_cqis` collisions on `cqi 1343`).
- **Campaign outcomes at Turn 39 snapshot:**
  - **Austria (`mk_fact_austria`):** Switched immediately from passive turtling to active war — captured **Zagreb** on Turn 28 (`combat_history` victory + capture), rejected Hungarian peace (T31), launched two assaults on Veszprem (`T31`, `T33`, both defeated), lost Zagreb on T33, used `SET_CAMP` in winter (`T30`, `T32`, `T34`, `T36`), and massed three armies (`Ferdinand`, `Reinhold`, `Humbert` among `5` total forces, `2,163` treasury, at war with `mk_fact_hungary`) near Graz by Turn 39.
  - **Milan (`mk_fact_milan`):** Made peace with Bohemia on Turn 31, built two full stacks (`Valentino` `1274` + `Valentino` `1410`), defeated Genoese `Costante D'Oria` on Turn 33 (`17->16` units, `75.8%`), used `SET_CAMP` in winter (T34), converged on Genoa by Turn 36 (captured by Swiss trading partner Schwyz), and pivoted south toward **Pisa** by Turn 38 (`29,096` treasury, `3` forces, `1` region).
  - **Venice (`mk_fact_venice`):** Lost `Jacopo`'s 20-unit expedition assaulting Seljuk `Attaleia` around Turn 27, rebuilt up to `5` armies (`Oreste`, `Celestino`, `Sebastiano`, `Marino`, `Aurelio`, spending treasury down to `4,500`), made peace with the Seljuks on Turn 36, and embarked `Sebastiano` into the Aegean toward Rhodes on Turn 38 (`2` regions, at peace).
- **Remaining edge bugs observed for future cleanup:**
  - `executor.py`: `seen_cqis` treats `merge_units` as exclusive with other merges/moves on the same `cqi`, causing 5 rejections when Austria tried merging 3 unit pairs + holding `cqi 1343` on Turn 34.
  - `executor.py` (`build_state_writer_batches`): Still bundles follow-up `build_siege_equipment` + `maintain_siege` actions immediately behind `attack_settlement(siege_action="initiate")`, failing with `"character force is not besieging"` when `cm:attack_queued` defers the siege start (`T36 Milan`).
  - Building upgrade cooldown (`4` turns in `_busy_slots`) cut wasted retries by ~4x, though engine-rejected late-tier upgrades (`agriculture_grain_3`, `catholic_major_church_3`) still retried once every 4 turns (`T29/33/37`, `T32/36`).


## Europe 40-turn diagnostic extension: Turns 38–48 (`--debug-reasons` + peace/merge/siege fixes)

- **Fixes applied & verified (`tests`: 133/133 passing in `22.259s`):**
  - Routed AI-target `offer_peace` through `nat.propose_deal` (`actions="peace"`) instead of `force_make_peace` (`executor.py`, `run_turn.py`).
  - Allowed multiple non-overlapping `merge_units` orders on the same army plus movement/hold/recruitment in the same turn (`executor.py`).
  - Skipped auto-bundling `build_siege_equipment` + `maintain_siege` behind `attack_settlement` when target distance `> 25` tiles or `under_siege=True` (`executor.py`).
  - Extended rejected building-key cooldowns to `8` turns (`memory.py`) and added `80ms` key holds on `Ctrl+S` in `run_block.py` (`quicksave_ok` remained `false` live, falling back cleanly to `auto_save.save`).
- **Turns 38–48 live run (`--debug-reasons` via `run_block.py`, `10/10` End Turns `38 -> 48`, `30` AI turns):**
  - **Zero validator rejections (`0/30` rejected across all 3 factions!)** after the `merge_units` fix.
  - **Key reasoning & missing-info findings surfaced by `--debug-reasons`:**
    - **Zero-garrison city attack bug (`T45 Milan -> Pisa`):** Failed with `no garrison defender character found in region: att_reg_italia_fiorentia` (`state_writer/scripting.lua:1278`) after Trier captured Pisa leaving 0 garrison general, letting Bologna take Pisa instead on T46.
    - **Trade-route block & hidden net-income blindness (`Venice` T38–T48):** Venice dropped to `treasury=0` and suffered 15 failed `trade_agreement` proposals (`type=0 unavailable or blocked` or `accepted=false`), while `briefing.py` does not expose per-turn net income (`income - upkeep`). Venice still signed a live Option-A LLM-to-LLM NAP with Milan (T40) and accepted Austria's NAP (T47).
    - **Multi-merge index shift (`T43 Austria`):** Running two `merge_units` sequentially in one turn hit `unit_index out of range: 9` after the first merge removed a card and shifted indices.
    - **Map & siege awareness worked well:** Milan navigated the Apennines via `stuck_move` patches toward Bologna/Pisa and cleanly offered peace (`outcome=2` initially, accepted on T47) once Bologna captured Pisa; Austria coordinated 3 armies east (`T41–43`) before losing `Ferdinand`/`Reinhold` at `Veszprem` and losing `Vienna` (`T46`) to Hungary, then pulled back to `Graz`.
  - **Latency breakdown (`T38–T47`):** End Turns averaged **`129.5s`** (`112.2s–145.0s`): **`37.4s`** total Gemini CLI calls (`65` calls across 3 factions, avg `5.75s`/call), **`43.3s`** intra-turn `state_reader`/polling/CLI overhead (`80.7s` total AI hold time), and **`48.8s`** across Attila's 74 vanilla AI factions + popups.
- **Post-B5 fixes applied & verified offline (`tests`: 135/135 passing in `32.305s`, pending live re-test):**
  - `state_writer/scripting.lua` (installed to Attila via `--lua-only`): Added undefended-settlement fallback in `action.type == "attack"` — when `resolve_region_defender` finds no garrison commander, falls back to `cm:move_to` onto `settlement():logical_position_x/y()`.
  - `briefing.py` + `run_turn.py`: Exposed per-army `upkeep`, `total_army_upkeep`, `trade_value`, `trade_route_limit_reached`, and `treasury_change_last_turn` in `our_faction`.
  - `executor.py`: Sorted multiple `merge_units` commands per `character_cqi` highest-index-first (`_sort_merge_descending`) to prevent `unit_index out of range` index shifts.
  - `run_turn.py` + `memory.py`: Skipped `deal_followup` retries on 0-gold `trade_agreement` declines/blocks (`type=0 unavailable`), recorded `trade_agreement` unavailable blocks in `declined_deals`, and skipped intra-turn `state_reader` full-world refreshes (`needs_live_refresh`) when no attacks/human-deals/Step-2 triggers fire (`DEBUG_ORDER_REASONS` remains `False` in `config.py`).
  - **Tactical & routing fixes verified offline (`tests`: 136/136 passing in `32.674s`, pending live re-test):**
    - `config.py` + `briefing.py`: Added `WAR_NEARBY_RADIUS = 90.0` (while keeping `NEARBY_RADIUS = 65.0` for everyone else) so active war enemies reveal reserve armies and settlements up to `90` tiles behind border towns.
    - `run_turn.py` + `planner.py`: Added Step-1 -> Step-2 commit lock (`committed_orders` in Step-2 delta and `_filter_followup_orders`) preventing contradictory Step-2 `move_army`/`hold` retreats for armies that already moved or queued an attack in Step 1 unless `new_visible`, `post_combat_or_siege`, or `stuck_move` fires.
    - `terrain_map.py` + `executor.py` + `run_turn.py`: Added land A* destination snapping and ZoC/mountain waypoint routing (`route_move_waypoints`, queued follow-up waypoints in `build_state_writer_batches`, and `suggested_waypoint` on `stuck_move` deltas).
  - **Combat odds, recruitment persistence, upkeep consolidation, and war thinking (`tests`: 137/137 passing in `32.474s`, pending live re-test):**
    - `briefing.py` + `planner.py`: Added Python pre-computed `assault_odds` (`solo_ratio`, `grouped_ratio` within `12` tiles, `verdict`, and compact `odds` string) on reachable hostile land targets (`1.15x` walled adjustment), plus `upkeep_pressure` and `consolidate_hint` on small costly stacks (with no overseas-invasion restriction).
    - `executor.py` + `run_turn.py`: Audited `turn_logs.jsonl` (`T12–26` Milan, `T35–47` Austria) and confirmed Native CAI flipped `MUSTER -> DEFAULT` during `FactionBeginTurnPhaseNormal(T+1)` because `disable_movement_for_faction` does not block CAI stance changes. Scheduled `disable_movement_for_character` on `FactionBeginTurnPhaseNormal` (`min_turn=T+1`) + `enable_movement_for_character` on `FactionAboutToEndTurn` (`min_turn=T+1`) via `protect_next_turn` for mustering/recruiting/camped armies.
    - `config.py` + `run_turn.py`: Added `WAR_THINKING = "medium"` (`WAR_MODEL = None`) to automatically raise thinking effort from `low` to `medium` when `at_war_with` is non-empty (respecting `FACTION_AI` overrides).


## Europe 40-turn live re-check: Turns 47–56 (`protect_next_turn` recruitment, A\* routing, `WAR_MODEL`, and Austria capturing Venice)

- **First 5-turn check (`T47 -> T52`, `5/5` End Turns completed, `59.36s–81.71s`/turn):**
  - Caught `[Errno 32] Broken pipe` on war turns because `agy` rejects `--model gemini-3.8-flash-low --effort medium` (`conflicts with --effort=medium`), and caught `repair_building` active-project retries (`Austria T49, T51`).
  - Meanwhile peaceful Venice (`T47–50`) dropped to **`13.2s–14.47s`** total hold time (`steps=1`, skipped `deal_followup` & intra-turn dumps), Austria queued 2 A\* waypoints cleanly on `T50`, and `Gottfried` (`2342`) kept `MUSTER` through `T51 -> T52` (`12` units).
- **Fixes applied & verified (`tests`: 137/137 passing in `32.877s`):**
  - `config.py` + `run_turn.py` + `ai_agent/agy_agent/client.py`: Added `WAR_MODEL = "gemini-3.8-flash-medium"` + automatic `-low`/`-medium`/`-high` suffix alignment on `agy` and `BrokenPipeError` stderr surfacing.
  - `briefing.py` + `run_turn.py`: Added `"active project"` / `"already under construction"` repair failures to `busy_slots` (filtering `repair_options`).
- **Second 5-turn check (`T51 -> T56`, `5/5` End Turns completed, `215.59s–310.96s`/turn, `DEBUG_ORDER_REASONS=False`):**
  - **Austria (`mk_fact_austria`)**: `protect_next_turn` kept `MUSTER` intact across turns (`Gottfried` grew `12 -> 14 -> 16 -> 17` units via `recruit_unit` + `transfer_units` from `Humbert`), busy repair slots stopped retrying (`T52–55`), winter `SET_CAMP` ran on `T54`, and on Spring `T55` Austria declared war on weakened Venice, assaulted **Venice (`att_reg_venetia_aquileia`)**, and **captured the city** (`victory`, `17 -> 15` units, `57.9%` avg strength) while `Humbert` moved in support on Step 2 (`movement_restored`). Held times (`low` peace + `T55`): **`14.33s–25.67s`**.
  - **Venice (`mk_fact_venice`) & Milan (`mk_fact_milan`)**: Conducted live Option-A court diplomacy (`msgs=2`) keeping their shared border peaceful (`T51–54`); Venice fought `mk_fact_separatists_venice` around Venice/Candia (`52.41s–105.95s` on `medium`), while Milan hit two `90.0s` `agy` timeouts (`T53, T55` on `medium`, `50.2s–84.4s` Step-1 calls elsewhere) and `stuck_move` at Po crossing `(311, 433)` (`0x3429` has `BIT_CM6_NONZERO=0x2000`, which `is_land_passable` currently ignores unless filtered in `terrain_map.py`).


## Bosphorus Trio 30-turn live benchmark: `mk_fact_latinempire`, `mk_fact_nicaea`, `mk_fact_bulgaria` (`T1 -> T31`)

- **Setup:** Disposable save `AI_TEST_BOSPHORUS30.save` driven via `campaign_data/bosphorus30_test/run_block.py` (`gemini-3.8-flash-low` on all turns via `WAR_THINKING = None` / `WAR_MODEL = None`, `WAR_NEARBY_RADIUS = 90.0`, `BIT_CM6_NONZERO` river-cliff exclusion in `terrain_map.py`, Option-A live court chat, `mk_fact_england` observer peace enforced). Executed in 5–6 turn checkpoint blocks with inspection/bugfix/prompt-tuning pauses every 5 turns.
- **Aggregate 30-turn telemetry (`90` deduplicated `(turn, faction)` turns across `T1..T30`):**
  - **Valid orders:** `334` total (`102` Latin Empire, `123` Nicaea, `109` Bulgaria): `89 recruit_unit`, `64 move_army`, `54 construct_building`, `48 hold`, `26 propose_deal`, `16 repair_building`, `11 attack_army`, `10 merge_units`, `7 attack_settlement`, `4 offer_peace`, `4 set_stance`, `1 transfer_units`.
  - **Validator rejections:** **`7` total across `341` submitted orders (`2.1%`)** (`2` Bulgaria, `2` Latin Empire, `3` Nicaea); `74` `state_writer` action `ok=False` statuses (`24` diplomatic declines/unavailable, `34` MK1212 prerequisite/culture building rejections, `13` already-under-construction/repair active projects caught by `busy_slots`, `2` capture-turn siege followups, `1` recruit error).
  - **Latency:** Average held time **`27.07s`** per AI turn (`21.13s` Latin Empire, `27.31s` Nicaea, `32.76s` Bulgaria); **`190`** `agy` planning calls averaging **`5.60s`** each (`5.72s` / `5.88s` / `5.27s`); End Turns generally completed in **`94s–163s`** (one `T26` outlier at `242.35s`).
  - **Option-A live diplomacy:** **`112`** diplomatic messages exchanged across peers cleanly, driving coordinated Bulgaria–Nicaea encirclement planning, peace/trade pacts, and Latin–Bulgarian border detente.
- **Mid-run fixes applied during 5-turn inspections:**
  - **After Block 3 (`T13`):** Nicaea's `Andronikos` (`cqi 274`) sat stalled at `39.5%` strength in `Cyzicus` for 5 turns; tuned [nicaea_imperial_restorer.txt](../../ai_agent/faction_ai/prompts/nicaea_imperial_restorer.txt), [bulgaria_balkan_warlord.txt](../../ai_agent/faction_ai/prompts/bulgaria_balkan_warlord.txt), and [latinempire_crusader_pragmatist.txt](../../ai_agent/faction_ai/prompts/latinempire_crusader_pragmatist.txt). Immediately on `T13`, Nicaea executed `4x merge_units`, pulled back to core territory, and recovered to `97.9%` strength.
  - **During Block 5 (`T21`):** `subprocess.TimeoutExpired` in `tasklist` (`timeout=5`) crashed `is_process_running("Attila.exe")` inside `game_controler/start_game_continue/launch_continue.py`. Raised timeout to `15s`, added 1 retry plus graceful fallback return on double timeout, added a unit test in `tests/test_game_controler.py`, and verified **`138/138` tests passing in `32.886s`**.
  - **After Block 5 (`T22`):** `Gérard` (`248`) had stalled at sea `(528, 366)` while `Ferdinand` (`796`) looped on Bosporus staging `(528, 374)`; tuned the Latin Empire & Bulgaria prompts (`T22` onward: Gérard immediately struck and recaptured `Cyzicus`, while Bulgaria expanded north after destroying `Achaea`).
- **Campaign outcome at Turn 31 (`77` active factions):**
  - **Bulgaria (`mk_fact_bulgaria`):** Rank **#9/77**, **6 regions** (`Marcianopolis`, `Serdica`, `Scupi`, captured `Thessalonica` T7, captured `Mystras/Corinthus` T19 eliminating `mk_fact_achaea`, added `Targoviste/Romula` T23), treasury **`17,851`**, `2` stacks (`23` units total, `100%` avg strength), at peace (`wars=[]`), trading with `Epirus`, `Latin Empire`, and `Nicaea`.
  - **Latin Empire (`mk_fact_latinempire`):** Rank **#13/77**, **3 regions** (`Constantinopolis`, `Trimontium`, lost `Cyzicus` T7 and **recaptured `Cyzicus`** T22/T23; repelled Nicaean counter-assault on `T28`), treasury **`3,604`**, `2` stacks (`39` units: `19u @ 93.8%` in Cyzicus + `20u @ 100%` in Thrace), allied with `Venice`, at war with `Nicaea`.
  - **Nicaea (`mk_fact_nicaea`):** Rank **#16/77**, **4 regions** (`Nicomedia`, `Smyrna`, `Dorylaion`, `Rhodes`), treasury **`17,578`**, `3` forces (`31` units: `18u @ 98.7%`, `12u @ 80.3%` rebuilding after `T28` defeat at Cyzicus, `1u @ 54.3%`), defeated two Trebizond field armies (`T23`, `T25`), at war with `Latin Empire`, `Trebizond`, and `Venice`.
- **Post-benchmark review fixes applied & verified offline (`tests`: `140/140` passing in `32.521s`, pending next live session):**
  - `ai_agent/faction_ai/executor.py` + `run_turn.py` + `config.py`: Extended `protect_next_turn` CAI locks to already-stationary `MUSTER`/`SET_CAMP`/`AMBUSH`/`RAIDING` armies, fixed `_match_army_units` index tracking, prevented `merge_units` + `disband_unit`/`transfer_units` and `transfer_units` + target-`move_army` conflicts, skipped `build_siege_equipment`/`maintain_siege` follow-ups when attacking undefended settlements (`garrison_unit_count == 0` or `move_to_undefended_settlement` ack, preserving `is_navy` blockades), and bounded live court chat via `MAX_COURT_ROUNDS = 8`.
  - `ai_agent/faction_ai/memory.py`: Saved `"treasury"` in `_prev_snapshot` (enabling live `treasury_change_last_turn`), used `_busy_slot_ttl` on rollback, cleared `_busy_slots` on Turn-1 reset, wrote memory atomically, and fixed `reconcile_pending_human_deals` so gold-only human deals aren't misclassified as `"declined"`.
  - `ai_agent/faction_ai/briefing.py` + `terrain_map.py`: Exposed region `wealth`/`town_wealth_growth`, filtered `own_spot_points` to field/agent characters, computed port `assault_odds` for `is_at_sea` armies, included allied/vassal defenders within `12` tiles in `_add_defending_reinforcements`, treated `BIT_IS_LANDBRIDGE` as walkable land, rendered `BIT_CM6_NONZERO` blockers cleanly, added wider `find_land_path` fallback (`margin=80`), added own-army obstacles & excluded allied ZoC in `collect_astar_obstacles` (confirmed `100.0%` of `255,498` live walkable land tiles have `BIT_EDGE_BARRIER=0x1000`, so left `BIT_EDGE_BARRIER` unblocked).
  - `ai_agent/faction_ai/watch_turns.py` + `state_writer/write.py` + `campaign_data/*/run_block.py`: Unified `rpc_lock` around shared session/turn transitions, re-enabled `force_diplomacy` on exit after unhooking, added backward save-reload `min_turns` reset, and moved opt-in serialized command writes (`enable_serialized_writes`) into `write.py` (removing `run_block.py` monkey-patches).
- **Feature #34 periodic higher-thinking grand strategy planner (`tests`: `146/146` passing in `32.936s`, pending live 3-campaign smoke test):**
  - `config.py`: Added `STRATEGIC_PLAN_INTERVAL = 7`, `STRATEGIC_PLAN_SHOCK_COOLDOWN = 3`, `STRATEGIC_THINKING = "high"`, `STRATEGIC_MODEL = None` (auto-aligns `agy` `-low/-medium/-high` suffix via shared `_resolve_ai_override`), and `STRATEGIC_TIMEOUT_S = 90.0`.
  - `planner.py`: Added compact `build_strategic_summary` / `build_strategic_plan_prompt` / `extract_strategic_plan` / `plan_strategic_review` excluding `ascii_map`, building `slots`/`build_options`/`recruit_options`, and unit-by-unit arrays, plus tactical prompt guidance referencing `memory.strategic_plan`. Measured offline on live Vanilla ATTILA Turn-1 `state_reader/state.json` (`att_fact_axum`, `60` factions): `att_fact_western_roman_empire` (`127,020` -> `15,206` chars), `att_fact_eastern_roman_empire` (`77,486` -> `12,131` chars), `att_fact_axum` (`9,875` -> `2,930` chars).
  - `memory.py` + `run_turn.py` + `watch_turns.py`: Added snapshot-based `detect_strategic_shock` (`lost_region`, `captured_region`, `war_started`, `all_wars_ended`, `army_lost >= 6` units), cooldown-gated `should_run_strategic_review`, checkpoint/Turn-1 rollback for `strategic_plan`, deterministic multi-faction `strategic_stagger_offset` in `watch_turns`, graceful timeout/error fallback to fast tactical turn, and `--strategic-review` / `--no-strategic-review` CLI flags. Updated `TestBriefing.test_real_state_json_briefing_is_compact_if_present` to verify active non-MK1212 `state_reader/state.json` snapshots cleanly.


## 22 November 2026 — 3-World Universality 4-Turn Live Smoke Tests (Vanilla, Dawnless Days LotR, MK 1212 Iberia)

- **Universal fixes & tests (`149/149` passing in `32.146s`):**
  - `briefing.py` (`_region_has_walls`): Added detection for Vanilla & Dawnless Days provincial capitals (`_city_major_` / `city_major` chain) and LotR unique fortresses (`rom_settlement_*` / `rom_chain_settlement_*`, excluding `_ruins`), raising detected walled settlements from `0 -> 59` (Vanilla) and `0 -> 54` (LotR) while keeping `111` in MK 1212 AD.
  - `terrain_map.py` & `briefing.py` (`winter_cold_y_threshold`, `tundra_min_y`): Adapted winter cold latitude dynamically to `CGT_TUNDRA` tiles when present (`y > 544` on Middle-earth `main_attila_map` vs `y > 460` in Europe `main_attila`).
  - `state_writer/install.py`, `launch_continue.py`, `config.py`, and `prompts/`: Added TWASE-log campaign discovery (`main_attila_map` additive install without modifying `.pack` files or campaign entry points), `--allow-vanilla` empty `used_mods.txt` support, universal fallback prompt (`universal_strategist.txt`), and winning-strategy prompts for all 9 tested factions.
- **Live 4-turn runs (`T1 -> T5`, `12/12` End Turns, `36/36` AI turns completed, zero crashes; prompts uncompacted):**
  - **Vanilla ATTILA (`AI_VANILLA_AKSUM.save`, `att_fact_axum` observer):**
    - `att_fact_western_roman_empire` (`gemini-3.8-flash-low`): `79` valid / `1` rejected (`98.8%`), avg `6.4s`/LLM call (`31.6s` avg hold), prompt `136,322–139,029 B` (`110.6 KB` in `our_faction`), ended with `67` regions (`Camulodunum` lost), `40,559` treasury, `7` trade deals; stayed mostly defensive (`hold`, `repair_building`, `construct_building`).
    - `att_fact_eastern_roman_empire` (`gemini-3.8-flash-low`): `62` valid / `0` rejected (`100%`), avg `6.6s`/LLM call (`24.1s` avg hold), prompt `81,561–85,634 B`, ended with `34` regions (`Serdica`, `Emesa`, `Trimontium`, `Thessalonica` lost), `24,917` treasury, `8` trade deals, actively recruiting & fighting.
    - `att_fact_visigothi` (`gemini-4-hydrogen-low`): `17` valid / `0` rejected (`100%`), avg `7.5s`/LLM call (`23.9s` avg hold), prompt `17,304–23,371 B`, captured `Trimontium` & `Thessalonica` (`0 -> 2` regions), `11,028` treasury, traded with WRE.
  - **LotR / Dawnless Days (`AI_LOTR_TEST.save`, `rom_fact_rhurim` observer forced to peace):**
    - `rom_fact_woodland_realm` (`gemini-3.8-flash-low`): `16` valid / `0` rejected (`100%`), avg `5.4s`/LLM call (`20.6s` avg hold), prompt `23,559–24,863 B`, Legolas `7 -> 13` units, allied Dale, `4` trade partners, marching on Dol Guldur.
    - `rom_fact_erebor` (`gemini-3.8-flash-low`): `13` valid / `0` rejected (`100%`), avg `4.8s`/LLM call (`19.8s` avg hold), prompt `21,781–22,511 B`, defeated orc field stacks and attacked `Odhrovelyg` on Turn 4 (`11,616` treasury).
    - `rom_fact_lothlorien` (`gemini-4-hydrogen-low`): `20` valid / `0` rejected (`100%`), avg `6.4s`/LLM call (`28.4s` avg hold), prompt `19,671–21,191 B`, built up Haldir `4 -> 10` units + `14`-unit stack (`7,538` treasury).
  - **MK 1212 Iberia (`AI_TEST.save`, `mk_fact_england` observer):**
    - `mk_fact_castile` (`gemini-3.8-flash-low`): `21` valid / `1` rejected (`95.5%`), avg `5.2s`/LLM call (`24.2s` avg hold), prompt `20,602–24,501 B`, coordinated Turn 1 strike with Aragon, `7` trade partners.
    - `mk_fact_aragon` (`gemini-3.8-flash-low`): `12` valid / `0` rejected (`100%`), avg `6.4s`/LLM call (`18.0s` avg hold), prompt `19,261–20,304 B`, camped alongside Castile to replenish, `7` trade partners (`16,539` treasury).
    - `mk_fact_almohads` (`gemini-4-hydrogen-low`): `46` valid / `1` rejected (`97.9%`), avg `8.1s`/LLM call (`39.3s` avg hold), prompt `35,187–37,820 B`, lost `Cordoba` to Navarre then signed peace with Navarre (T2), consolidated surviving stacks in Granada/Murcia/Valencia, and crossed Gibraltar with Abd al-Wahid (`9` regions, `17,687` treasury).
- **Turn 1–4 prompt dumps saved** under `campaign_data/prompt_dumps/{vanilla,lotr,iberia}/turn*.txt` for prompt-size and tactical review.

### 22 Nov 2026 — Mega-Empire Scaling (Option C Council vs Option B+A Hybrid, 5-Turn Vanilla 4-Faction Test)
- **Fixes & architecture added (`151/151` tests passing in `32.958s` via `python -m unittest discover -s tests -v`):**
  - `planner.py` (`_compact_notable_factions_for_prompt`) & `briefing.py` (`recent_events`): Fixed `total_regions` / `distance` mapping so `notable_factions` reports real region counts and distances instead of `0`, and tightened `recent_events` filtering so distant siege/battle events without faction metadata are excluded unless their `region` is near/relevant.
  - `ai_agent/faction_ai/imperial.py`, `config.py`, `run_turn.py`, `prompts/sassanids_eastern_hegemon.txt`: Implemented `hybrid` (border/threat cities + top economic build options for empires >= `12` regions, letting native CAI tend calm interior cities) and `council` (parallel regional Theater Governors + 1 Emperor strategic/diplomatic coordinator).
- **Live 5-turn Vanilla ATTILA 4-faction run (`AI_VANILLA_AKSUM.save`, `att_fact_axum` observer, `T1 -> T6`, `5/5` End Turns: `126.53s, 118.95s, 141.41s, 153.14s, 123.84s`, `20/20` AI turns completed, zero crashes):**
  - `att_fact_western_roman_empire` (**Option C `council`**: Governors `gemini-3.8-flash-low`, Emperor `gpt-6-luna`): `110` valid / `3` rejected (`97.3%`), `32.1s` avg turn hold, Governor prompts `20.5–39.4 KB` (`4–5` parallel theaters/turn, `0` errors) + Emperor `~26.8 KB` avg (`9.1s`/call) vs earlier `137 KB` single prompt; `33` `recruit_unit`, `42` `construct_building`, `6` `repair_building`, `12` `offer_peace`, `4` `propose_deal`, `3` `move_army`, `1` `attack_army`, `1` `transfer_units`; ended Turn 6 with `64` regions, `54,270` treasury, `5` trade partners (signed trade/peace with Franks and trade with Visigoths), `9` wars.
  - `att_fact_eastern_roman_empire` (**Option B+A `hybrid`**: `gemini-3.8-flash-low`): `65` valid / `0` rejected (`100.0%`), `6.4s` avg LLM call (`23.9s` avg hold), prompts `2.8–53.9 KB` (down from `81.6–85.6 KB`); `42` `recruit_unit`, `9` `construct_building`, `8` `repair_building`, `2` `attack_army`, `3` `propose_deal`; ended Turn 6 with `33` regions, `26,434` treasury, `8` trade partners, `1` ally (`att_fact_ghassanids`), `5` wars.
  - `att_fact_sassanid_empire` (**`full`**: `gpt-6-luna` medium): `33` valid / `4` rejected (`89.2%`), `7.0s` avg LLM call (`28.4s` avg hold), prompts `1.5–40.5 KB`; `15` `recruit_unit`, `13` `construct_building`, `1` `attack_army`, `1` `set_stance`, `1` `propose_deal`; held all `10` starting regions, `9,960` treasury, `7` trade partners, `2` allies.
  - `att_fact_visigothi` (**`full`**: `gemini-4-hydrogen-low`): `27` valid / `0` rejected (`100.0%`), `6.6s` avg LLM call (`28.7s` avg hold), prompts `1.4–25.5 KB`; `7` `attack_settlement`, `5` `move_army`, `7` `construct_building`, `4` `repair_building`, `4` `offer_peace`; captured `Serdica`, `Trimontium`, and `Thessalonica` (`0 -> 3` regions), `13,658` treasury, allied `att_fact_ostrogothi`, traded with WRE.
- **Turn-4 prompt dumps saved** under `campaign_data/prompt_dumps/vanilla4/turn4_*.txt`.

### 22 Nov 2026 — Dynamic Scaling, GPT-6.2 Sol (`xhigh`) Speed Audit, and 20-Turn Marathon Across All 3 Worlds
- **Config toggles & dynamic scaling (`config.py`, `imperial.py`, `run_turn.py`, `watch_turns.py`):**
  - Wired `IMPERIAL_SCALING_ENABLED`, `IMPERIAL_HYBRID_ENABLED`, `IMPERIAL_COUNCIL_ENABLED`, `IMPERIAL_MODE` (`"auto"` | `"hybrid"` | `"council"` | `"full"`), `IMPERIAL_REGION_THRESHOLD` (`12`), `IMPERIAL_COUNCIL_THRESHOLD` (`42`), `IMPERIAL_REGIONS_PER_GOVERNOR` (`14`), `IMPERIAL_MIN_THEATERS` (`2`), `IMPERIAL_MAX_THEATERS` (`6`), `IMPERIAL_HYBRID_MAX_DETAILED_REGIONS` (`26`), `--imperial-mode` CLI flag, and dynamic Governor/Hybrid sizing (`compute_theater_count`, `_hybrid_budget_for_size`).
- **GPT-6.2 Sol (`xhigh`) audit (`campaign_data/sol62_speed_audit.md`) & fixes implemented (`153/153` tests passing in `32.776s` via `python -m unittest discover -s tests -v`):**
  - `watch_turns.py`: Eliminated duplicate final `2s` settle sleep and redundant post-turn UI probe when `_after_step_settle` already settled the final step; propagated `InterruptedError` on save reload.
  - `run_turn.py` & `briefing.py`: Made `refresh_live_state()` in-process (no subprocess/stdout capture), batched `query_treaty` + `probe_force_management` + `probe_character_recruit` + `probe_siege` into one `state_writer` tick when unmocked, skipped unused initial world-map render in `hybrid`/`council` (`include_map=False`), tightened `build_or_repair_retry` to avoid extra LLM turns when builds already succeeded, passed `current_state` to offline retry fallback, and stopped `type=12` (`offer_peace`) blocked-vassal retry loops.
  - `memory.py` (`apply_memory_update`): Cooldown tracking now records all `unavailable` deals (not just `trade_agreement`).
  - `executor.py` & `imperial.py`: Fixed `set_stance("DEFAULT"|"MARCH")` + same-turn `move_army` duplicate rejection, supported `"upgrade_building"` alias, enforced finite float coords (`math.isfinite`), retried only failed actions in `_retry_transient_immediate_batch`, filtered `notable_factions` per-entity inside `cluster_empire_theaters`, enforced Governor theater scope + ignored stray `memory_update` items in `_merge_council_orders`.
  - Universal build legality (`briefing.py`): Filtered `_resource` / `resource_` generic chains and separated `major` (`city_major`/`city_walled`) vs `minor` (`city_minor`/`city_unwalled`) secondary chains dynamically from map state; refined WRE prompt (`wre_imperial_survivor.txt`) against disbanding positive-treasury fleets.
- **Live 20-turn runs (`Turns 1 -> 21`, `5–7` turns/block via `campaign_data/run_universality_smoke.py`, `0` crashes, `0` unrecovered errors; unique per-turn deduplicated stats):**
  - **Vanilla ATTILA (`vanilla4`, `80` unique turns across `4` factions, end-turn times down from `~135s` to `~95–111s` on non-review turns):**
    - `att_fact_western_roman_empire` (`Council`: Flash Govs + Luna Emperor): `374` valid / `17` rej (`95.7%`), `36.24s` avg hold, ended Turn 21 with `46` regions, `54,736` treasury, `5` trade deals, `11` wars.
    - `att_fact_eastern_roman_empire` (`Hybrid`: `gemini-3.8-flash-low`): `263` valid / `3` rej (`98.9%`), `32.51s` avg hold, ended Turn 21 with `24` regions, `54,109` treasury, `7` trade deals, allied `att_fact_ghassanids`.
    - `att_fact_sassanid_empire` (`Full`: `gpt-6-luna` medium): `116` valid / `5` rej (`95.9%`), `22.79s` avg hold (`T16–20: 15.54s`), ended Turn 21 with `6` regions, `32,077` treasury, `4` trade deals, allied `att_fact_arran`.
    - `att_fact_visigothi` (`Full`: `gemini-4-hydrogen-low`): `87` valid / `0` rej (`100.0%`), `22.04s` avg hold, ended Turn 21 with `3` regions, `17,078` treasury, allied `att_fact_macedonia`, trade w/ WRE & Macedonia.
  - **Dawnless Days / LotR (`lotr`, `60` unique turns across `3` factions, normal end turns `54–72s` vs earlier `79.2s` mean):**
    - `rom_fact_erebor` (`gemini-3.8-flash-low`): `74` valid / `0` rej (`100.0%`), `20.13s` avg hold, ended Turn 21 with `4` regions, `16,348` treasury, allied Dale & Woodland Realm.
    - `rom_fact_woodland_realm` (`gemini-3.8-flash-low`): `67` valid / `0` rej (`100.0%`), `18.66s` avg hold (`T16–20: 11.78s`), ended Turn 21 with `4` regions, `2,403` treasury, allied Erebor, Dale, Lothlórien, Woodsmen.
    - `rom_fact_lothlorien` (`gemini-4-hydrogen-low`): `66` valid / `1` rej (`98.5%`), `20.09s` avg hold, ended Turn 21 with `3` regions, recovered from `0` deficit to `1,890` treasury, allied Woodland Realm.
  - **Between-turns async strategic review (`STRATEGIC_PLAN_ASYNC = True` in `config.py`, `run_turn.py`, `watch_turns.py`):** High-thinking periodic/shock strategic reviews now run in a background thread after releasing the faction hold (during other turns and the human player's turn) instead of freezing End Turn, verified by `test_watch_turns_defers_strategic_review_between_turns` (`154/154` tests passing in `32.230s`).
- **MK 1212 AD Iberia (`iberia`, `60` unique turns across `3` factions, normal end turns `71.9–95.4s` vs earlier `122.6s` mean):**
    - `mk_fact_castile` (`gemini-3.8-flash-low`): `51` valid / `1` rej (`98.1%`), `18.97s` avg hold (`T16–20: 9.97s`), ended Turn 21 with `4` regions, `12,172` treasury, `5` trade deals.
    - `mk_fact_aragon` (`gemini-3.8-flash-low`): `66` valid / `0` rej (`100.0%`), `15.49s` avg hold, ended Turn 21 with `2` regions, `1,290` treasury, `6` trade deals.
    - `mk_fact_almohads` (`gemini-4-hydrogen-low`): `175` valid / `7` rej (`96.2%`), `35.86s` avg hold (`T16–20: 30.69s`), ended Turn 21 with `4` regions after separatist rebellion, `44,646` treasury, `5` trade deals.

### 22 Nov 2026 — Compass Bearings, Big-Empire War Initiative, and Zero-Cost Session Pre-Warm
- **Implemented across `briefing.py`, `planner.py`, `imperial.py`, `ai_agent/agy_agent/client.py`, `run_turn.py`, `watch_turns.py`, and prompts (`wre_imperial_survivor.txt`, `ere_eastern_hegemon.txt`, `sassanids_eastern_hegemon.txt`, `universal_strategist.txt`):**
  1. **Compass bearings & distant war-target fallback:** Added 8-way compass labels anchored to owned settlements (or armies for cityless hordes), surfaced as `dir` in both `tactical` and `distant` entries (`notable_factions`); active-war factions beyond `90` tiles now still expose their nearest city or spotted army target instead of empty target lists.
  2. **Big-empire aggressiveness & treasury use:** Added `raiding_home_soil` (`home_raid` in compact prompt) on hostile armies inside owned regions, `war_chest_surplus: true` when treasury exceeds `15,000` at war without losing money, and compact `rally_opportunities` pairs for mobile land stacks `12.5–42` tiles apart near active war fronts; updated `planner.py` dynamic `War initiative` rules, Council Governor/Emperor instructions, and faction prompts.
  3. **Silent `FactionTurnStart` session pre-warm:** Added `AgySession.prestart()` / `TurnSession.prestart()` to spawn the CLI stream subprocess on `stdin` with zero API call/token cost while native CAI thinks during `FactionTurnStart -> FactionAboutToEndTurn`, cleanly closed on early popups/missed turns/exceptions.
- **Verification:** `python -m unittest discover -s tests -v` — `Ran 157 tests in 32.832s - OK` (added 3 new tests in `TestCompassInitiativeAndPrewarm`; live in-game verification pending player test session).

### 22 Nov 2026 — Option 1 Live-Play Setup & Campaign Difficulty Audit (`TODO #35`)
- **Live Playtest Prep (`campaign_data/live_play/play_option1.py`, `prompts/`, `used_mods.txt`):**
  - Prepared MK 1212 AD load order (`<ATTILA_GAME_ROOT>\used_mods.txt`) and verified `state_reader` + `state_writer` are installed in `main_attila`.
  - Created `campaign_data/live_play/play_option1.py` (interactive popups enabled, auto-detects player faction with `mk_fact_sicily` default, watches `mk_fact_venice` on `codex`/`gpt-6-luna` `medium`, `mk_fact_milan` & `mk_fact_bulgaria` on `agy`/`gemini-4-hydrogen-low`, `mk_fact_austria` & `mk_fact_nicaea` on `agy`/`gemini-3.8-flash-low`, opens live diplomacy chat console, and logs every AI turn to `turn_logs.jsonl`, `watch.log`, `memory/`, and `prompts/`).
  - Removed stray `mk_fact_england` chat blocks from `nicaea_imperial_restorer.txt` and `latinempire_crusader_pragmatist.txt` and enabled neighbor chat in `bulgaria_balkan_warlord.txt`.
- **Difficulty Audit (`TODO #35`, `briefing.py`):**
  - Confirmed live 20-turn states ran at `difficulty_level: -2` (Very Hard), where `state_reader/state.json` shows LLM factions still flagged `is_human: false` inside `Attila.exe` (retaining engine AI upkeep discounts e.g. `2224` vs `2482` DB upkeep for Portugal / `4177` vs `4391` for Castile, high AI `public_order`, tax boosts, and MK 1212 script modifiers).
  - Exposed human-readable `difficulty` (`easy`/`normal`/`hard`/`very_hard`/`legendary`) on `build_briefing()` output whenever `difficulty_level` is present in `state.json`.
  - Verified with `python campaign_data\live_play\play_option1.py --help` and `python -m unittest discover -s tests -v`: `Ran 157 tests in 34.096s - OK`.
- **Player Live Playtest Turns 1–2 (`campaign_data/live_play/turn_logs.jsonl`, `watch.log`, player=`mk_fact_sicily`, `difficulty=very_hard`):**
  - **Turn 1:** `4/5` AI turns executed cleanly (`29` valid / `0` rejected); Milan (`35.2s`), Austria (`22.9s`), Bulgaria (`45.8s`), Nicaea (`28.5s`); Nicaea & Venice accepted Sicily's `trade_agreement` offers via RPC; `mk_fact_venice` (`gpt-6-luna`) hit 1 JSON delimiter parse error and skipped safely.
  - **Turn 2:** `5/5` AI turns executed cleanly (`24` valid / `0` rejected, `129.85s` combined held time across 5 rivals: Milan `37.12s`, Venice `21.39s`, Austria `13.94s`, Bulgaria `32.92s`, Nicaea `24.48s`). Milan captured Turin (`att_reg_liguria_segusio`, `victor` army `cqi=83` `100% -> 85.8%`), sent 300g NAP to Austria (accepted via RPC), and raised a 2nd army; Venice & Austria handled native CAI treasury spend (`9,000` Venice, `0` others) cleanly and consolidated winter armies (`Wolfgang` into Vienna); Bulgaria & Nicaea coordinated two-front anti-Latin squeeze (`Boril` linked toward `Strez`, Smyrna siege response prepared).
  - **Fixes from Turn 1 log (`Ran 159 tests in 8.240s - OK`):** Fixed false `"Detected save reload"` reset in `watch_turns.py` when late minor factions finish Turn N after the last watched faction bumps `min_turns` (`test_watch_turns_no_false_reload_during_late_ai_turn_end`), and added trailing-comma tolerance + 1-shot in-session JSON repair retry in `planner.py` (`test_strip_json_trailing_comma_and_session_repair_retry`). Ready on next watcher start.

## 23 November 2026 — End-to-End Speed & Architectural Optimizations + Live MK 1212 AD Benchmark

- **Implemented optimizations across reader/writer IPC, Lua mods, C++ native DLL, session backends, diplomacy RPC, and watcher/runner loops (zero strategic-model downgrade):**
  1. **State Reader & File Polling (`state_reader/scripting.lua`, `state_reader/read.py`, `run_turn.py`, `launch_continue.py`):**
     - Replaced per-call `try(function() ... end)` closures with zero-closure `try_m` / `_invoke_method` / `not_null`, added static caches (`LOC_CACHE`, `UNIT_DB_CACHE`, `BLD_DB_CACHE`), omitted noisy selection listeners, added `encode_state_fast` (always emitting `request_id` in bytes `0..80`), and added scoped `|focus=...|full=1` mode (dropping unused introspection/per-entity debug fields and scoping O(N^2) `trading_with`/`attitudes`/`levy_pool` to focused + player factions while preserving `at_war_with`/`allied_with` for all active factions).
     - Switched Python polls (`read.py`, `refresh_live_state`, `read_campaign_state`) to 512-byte header prefix checks + `0.02–0.03s` intervals, lowered `wait_for_campaign_ready` probe sleep to `0.15s`, and cached Win32 `OpenProcess` handles (`_PROCESS_HANDLE_CACHE`) in `launch_continue.py`.
     - Live-discovered and fixed a Lua 5.1 VM bug in Attila where 4-argument `string.find(..., 1, true)` inside `parse_request_spec` corrupted the Lua stack (`string.sub` / C++ methods); replaced with safe `:match(...)` pattern matching.
  2. **Batched Writer IPC & Auto-Prepared Briefings (`state_writer/scripting.lua`, `state_writer/write.py`, `game_controler/end_turn/end_turn.py`, `executor.py`):**
     - Added `lite_snap`, `skip_before`, `dump_state`, `commands` multi-command bundles, and `prepare_briefing` (`FactionAboutToEndTurn` pre-dump + `query_treaty` + `probe_force_management` + `probe_character_recruit` + `probe_siege` + `peer_factions`), cutting turn startup probe/refresh round-trips.
     - Lowered `wait_for_result` (`0.03s`), `_wait_prev_command_consumed` (`0.015s`), `end_turn` (`0.3s`), and `executor.submit_batches` default `deal_wait_s` (`0.6s -> 0.0s` with `0.2s` conflict retry); added cross-writer `is_command_pending_on_disk` / `wait_for_command_slot` protection and backed off idle watcher probes during player turns so `watch_turns` and `end_turn` never clobber `command.json`.
  3. **Persistent Sessions & Diplomacy Fast Paths (`ai_agent/codex_agent/client.py`, `state_writer/native/state_writer.cpp`, `planner.py`, `run_turn.py`, `watch_turns.py`):**
     - Added persistent `CodexAppServerSession` (`codex app-server --listen stdio://`) for warm `TurnSession` turns with automatic `codex exec` fallback, and enabled session pre-warming for `codex` alongside `agy`.
     - Added Windows Named Pipe RPC (`\\.\pipe\tw_attila_dip_rpc`, `25ms` fallback sleep) in `state_writer.cpp` (compiled x86 `state_writer.dll`, `175,104` bytes, `luaopen_state_writer`) + `_DipRpcPipeServer` and deterministic `diplomacy_policy` guardrails in `watch_turns.py` (never auto-deciding human offers, gold demands, active wars, or peace/alliance/vassal treaties).
     - Narrowed `ASYNC_ORDER_TYPES` to `{"move_army", "attack_settlement", "attack_army"}`, pruned unaffordable `build_or_repair_retry` / broken `army_raised` follow-ups, compacted & parallelized multi-recipient court replies (`_court_reply` via `compact_chat_briefing` + `ThreadPoolExecutor`), and deferred `save_memory`/mailbox writes via `defer_post_writes` until after faction release.
  4. **Turn-End Parallel Fan-Out & Strict Invalidation (`run_turn.py`, `watch_turns.py`):**
     - Launched speculative Step-1 planning in `ThreadPoolExecutor` (`spec_pool`) on prepared peer snapshots when the first watched faction enters `FactionAboutToEndTurn` (`speculative_plan_step1`), enabled across Turn 1 and subsequent turns (`next_peer_list`), verified with `compute_turn_invalidation_fingerprint` + `attach_chat_context` (`CACHE HIT` on exact match, warm delta replan in the same active session via `build_invalidation_replan_prompt`, or fresh Step 1 on major diplomatic/territorial resets).
- **Offline Verification (`python -m unittest discover -s tests -v`):**
  - `Ran 167 tests in 44.163s - OK` (zero failures, zero skipped/relaxed assertions; `state_writer/install.py --dry-run --with-state-reader` zero warnings).
- **Live MK 1212 AD Before/After Benchmark (`campaign_data/speed_bench/run_bench.py --turns 2`, disposable `AI_TEST_SPEED_BENCH.save` cleaned up afterward, `Attila.exe` exited cleanly, `mk_fact_milan` / `mk_fact_austria` / `mk_fact_bulgaria` on `agy`/`gemini-4-hydrogen-low` and `mk_fact_venice` on `codex`/`gpt-6-luna`):**
  - **Baseline (`campaign_data/speed_bench/baseline/`):**
    - `boot_s = 32.16s`, `initial_state_json_bytes = 4,030,570` (`250 ms` reader)
    - End Turn 1: `wall = 198.56s` (`controller = 176.41s`, `state_json = 4,085,023 B`, `272 ms`)
    - End Turn 2: `wall = 210.47s` (`controller = 166.56s`, `state_json = 4,193,105 B`, `303 ms`)
    - Totals across 8 AI turns: `wall_end_turn = 409.03s`, `total_held_s = 269.61s`, `total_logged_llm_s = 141.01s`, `total_unlogged_gap_s = 128.60s`, `valid = 50`, `rejected = 1`.
  - **Optimized (`campaign_data/speed_bench/optimized/`):**
    - `boot_s = 33.67s`, `initial_state_json_bytes = 1,352,795` (`-66.4%`, `166 ms` reader, `-33.6%`)
    - End Turn 1: `wall = 112.86s` (**`-43.2%`**, `controller = 106.37s`, `state_json = 1,365,077 B`, `175 ms`)
    - End Turn 2: `wall = 113.03s` (**`-46.3%`**, `controller = 98.73s`, `state_json = 1,398,989 B`, `195 ms`)
    - Totals across 8 AI turns: `wall_end_turn = 225.89s` (**`-183.14s` / `-44.8%`**), `total_held_s = 155.38s` (**`-42.4%`**), `total_logged_llm_s = 105.14s` (**`-25.4%`**), `total_unlogged_gap_s = 50.24s` (**`-60.9%`**, `-78.36s`), `valid = 55`, `rejected = 1`.
    - Per-faction Turn 1 -> Turn 2 (`optimized` vs `baseline` held times): `mk_fact_milan` `36.17s / 26.69s` (vs `39.75s / 57.09s`), `mk_fact_venice` `13.38s / 9.25s` (vs `48.65s / 23.98s`), `mk_fact_austria` `12.57s / 8.43s` (vs `22.67s / 21.00s`), `mk_fact_bulgaria` `21.95s / 26.94s` (vs `32.58s / 23.88s`). Parallel Step-1 fan-out fired cleanly on both Turn 1 and Turn 2; neighboring treaties/armies triggered warm delta replans on the precomputed active sessions without stalling or losing strategic context.

## 23 November 2026 — Round 2 & 3 Optimizations (Speculative Validation, Batch Bundling, Court Telemetry, & Bug Fixes) + Live Benchmark

- **Implemented safe, non-degrading optimizations & bug fixes verified against live `turn_logs.jsonl`:**
  1. **Lua IPC & Prep (`state_reader/scripting.lua`, `state_writer/scripting.lua`):**
     - Added O(1) `M.last_raw_command` / `last_request_file_raw` raw-string fast-skips before `json.decode` / `parse_request_spec`, dropped redundant `is_completed_on_disk` inside bundle sub-command loops (`M.seen_ids`), added `REGION_STATIC_CACHE` for invariant settlement coordinates/adjacencies/slot metadata, scoped `propose_deal` diplomacy unlock/re-lock via `DIPLOMACY_UNLOCK_MAP` (2–6 calls instead of 62), added `nat.probe_slot(model, slot_obj, nil)` `constructing_slots` / `unbuilt_locked_slots` detection into `collect_faction_prep_data`, and added inline `recruit_units` support inside `raise_army`.
     - **Live `cm:add_time_trigger` test (`optimized_v2` -> `optimized_v3`):** Testing `POLL_INTERVAL_SECONDS = 0.1` / `TICK_INTERVAL_SECONDS = 0.1` in `optimized_v2` increased non-held End Turn time (`70.51s -> 84.65s`, `+14.14s`) due to Attila clamping sub-second timer triggers; reverted both timers safely to `1` while keeping O(1) fast-skips, restoring clean non-held execution.
  2. **Briefing, Validation, Bundling & Court Telemetry (`briefing.py`, `executor.py`, `planner.py`, `run_turn.py`, `watch_turns.py`, `end_turn.py`, `run_bench.py`):**
     - Excluded `constructing_slots` across steps in the same turn, excluded `unbuilt_locked_slots`, filtered Tier-2+ (`*_2` with 0/1-indexed levels >= 1 when no Tier-1 `*_1` exists in `db_buildings`) empty-slot `new_building` options, and added explicit per-state `derived_cache` reuse (no global state cache).
     - Enforced `can_trade` / `trade_route_limit_reached` in `validate_orders` (stripping impossible `trade_agreement` from multi-action deals cleanly without breaking valid NAPs, or rejecting sole impossible trade), validated optional inline `raise_army.recruit_units`, lowered `submit_batches` default `stance_wait_s` `1.5 -> 0.0`, and bundled consecutive non-siege batches via `build_command_bundle` when `stance_wait_s <= 0.0 and deal_wait_s <= 0.0`.
     - Filtered `_visible_enemy_sets` to enemies (`at_war_with` / `relation == "at_war"` / same-turn `declare_war`), exempted routine 0-gold `non_aggression_pact` / `trade_agreement` / `military_access` AI declines from `deal_followup`, suppressed `validation_rejected` on `"already "` / `"can_trade=false"` / `"trade_route_limit_reached"`, added lightweight `inspect` verification for peaceful `move_army` steps, and tightened `_after_step_settle` (`0.85s` peaceful move, `0.0s` pure stance, `skip_before=True`).
     - Added persistent per-recipient `TurnSession` (`court_sessions` / `court_locks`, isolated per faction), compact per-turn court briefing cache, and logged court LLM latency (`role: "court_reply"`) into `planning`.
     - Added strict Layer 2 `can_fast_validate_speculative_plan` (re-validating orders, enemy visibility, chat/offers, and enforcing `< 400g` treasury drift guard) plus distant non-war neutral coordinate filtering in `compute_turn_invalidation_fingerprint`.
     - Added `skip_before` to `probe_live_snapshot` + passive yield in `end_turn.py:wait_for_next_turn` during `FactionAboutToEndTurn` holds (`age < 25s`), lowered `wait_for_hold_trigger` poll default to `0.03s`, added `2.5s` `prep_command_id` probe grace, and scoped `run_bench.py:_enforce_observer_peace` with `focus_factions=[player_faction]`.
- **Offline Verification (`python -m unittest discover -s tests -v`):**
  - `Ran 171 tests in 44.736s - OK` (all 171 tests passed cleanly after the final code/Lua edits, zero failures/skipped/relaxed assertions; deployed via `state_writer/install.py --install --with-state-reader`).
- **Live MK 1212 AD Benchmark (`campaign_data/speed_bench/run_bench.py --turns 2`, same disposable save & model assignments, `Attila.exe` exited cleanly, `AI_TEST_SPEED_BENCH.save` removed):**
  - **`optimized_v2` (`campaign_data/speed_bench/optimized_v2/`, diagnostic intermediate run with `0.1s` TimeTrigger):**
    - `boot_s = 29.47s`; End Turn 1 `wall = 94.04s`, End Turn 2 `wall = 127.38s`, total `wall_end_turn = 221.42s`, `total_held_s = 136.76s`, `total_logged_llm_s = 109.96s` (now includes court replies), `total_unlogged_gap_s = 26.80s`, `speculative_hit = 2/6` (`T1 Austria` saved `9.86s`, `T1 Bulgaria` saved `13.67s`), `valid = 47`, `rejected = 1`.
  - **`optimized_v3` (`campaign_data/speed_bench/optimized_v3/`, final verified build):**
    - `boot_s = 32.32s`, `initial_state_json_bytes = 1,352,795` (`157 ms` reader)
    - End Turn 1: `wall = 108.52s` (`controller = 100.69s`, `state_json = 1,363,713 B`, `167 ms`)
    - End Turn 2: `wall = 106.06s` (**`-48.0%` vs Baseline**, `controller = 90.40s`, `state_json = 1,396,105 B`, `174 ms`)
    - Totals across 8 AI turns: `wall_end_turn = 214.58s` (**`-47.5%` vs Baseline `409.03s`**, `-11.31s` vs Round 1 `225.89s`), `total_held_s = 118.72s` (**`-56.0%` vs Baseline `269.61s`**, **-23.6% vs Round 1 `155.38s`**), `total_logged_llm_s = 100.40s` (including `court_reply` calls), `total_unlogged_gap_s = 18.32s` (**`-85.8%` vs Baseline `128.60s`**, **-63.5% vs Round 1 `50.24s`**, `2.29s/turn` average overhead), `speculative_hit = 2/6` (`T1 Austria` `1.60s` held / `0.00s` LLM saving `11.27s`; `T1 Bulgaria` `8.16s` held saving `14.24s`), `valid = 42`, `rejected = 3`.

## 23 November 2026 — Desktop launcher MVP

Double-click [launch.pyw](../../campaign_data/launcher/launch.pyw) with a Tk-enabled Windows Python installation, or run the module from the repository root.

```powershell
python -m campaign_data.launcher.app
```

- **Play & AI Setup** loads the MK 1212 AD Option 1 preset or a custom profile. It lists Attila saves, checks the active mod list and bridge, scans the faction roster, and supports an ordered list of watched factions with AI and prompt overrides. Start optionally copies the selected save to a timestamped backup before loading that save. Attach verifies an already-loaded campaign. Install Bridge is an explicit action for the reader, writer, and native DLL. The launcher reads the active `used_mods.txt`.
- **Live Monitor** displays watcher phases, model and held timings, speculative hits, order counts, and release results. A dedicated JSONL worker owns the bridge for the session. Pause AI releases queued and held work, and Resume rechecks the loaded campaign. Stop AI leaves Attila open. Recover Controls retries the same worker's unresolved cleanup. An in-flight provider call or game acknowledgement can delay cooperative release. Keep standalone game-writing and state-request CLI tools idle during a launcher session because they share the same files.
- **Diplomacy Chat** uses the existing mailbox. Player replies run outside the diplomacy RPC lock, and the input is archived after the reply or a clean failure is posted. User JSON profiles live in `campaign_data/launcher/profiles/`. Per-profile memory, chat, and backup files live in `campaign_data/launcher/sessions/<profile>/`. Use a different profile ID for a different campaign to isolate memory.
- **Offline verification** ran `python -m unittest discover -s tests -v` and passed all 190 tests in 46.159 seconds. The 19 new tests cover profile resolution and validation, backup copies, worker JSONL including real pipes, bridge ownership, watcher interruption and release, concurrent diplomacy RPC during player chat, and non-display Tk logic. A hidden Tk window smoke test verified all three tabs and the five preset factions. A separate `pythonw.exe` JSONL smoke test passed.
- **Read-only installation preflight** passed the configured MK 1212 setup checks for the executable/App ID, active mod list and scripts pack, engine hash, TWASE auto-load, campaign Lua scripts, writer DLL, and both CLI executables. Attila stayed closed during verification. Provider login/model availability, live launch and release, and bridge installation were untested. The installed packs and `used_mods.txt` were read for verification.

## 23 November 2026 — Native bridge failure after reloading Sicily

- **Observed in the user's live session** TWASE logged successful writer probes and an enabled diplomacy hook before the reload. The first writer probe after loading Turn 3 reported a native compatibility failure at the hooked diplomacy function. The installed engine DLL's SHA-256 matched the expected hash. The reader still identified Sicily on the player turn, and the writer snapshot showed an interactive End Turn button. The log also reported a missing Sicily faction script during the initial campaign load, before the writer failure.
- **Python change** A negative native version reply now ends the watcher with a short diagnostic. Teardown attempts to clear queued work and restore movement, diplomacy, and End Turn controls without forcing the turn to advance. The launcher reports the outcome of cleanup. For the observed hook failure, fully exit Attila and relaunch the save before attaching again.
- **Offline verification** ran `python -m unittest discover -s tests -v` in an isolated copy of the project while the live session was open. All 192 tests passed in 47.840 seconds. The two new regressions cover the failed probe during a hold wait and concise startup and watcher diagnostics. In-game recovery after the fix remains unverified.

## 23 November 2026 — Sicily's paid alliance offer to Austria

- **Observed** Austria's Turn 4 memory recorded the request for an offensive war, the demand for 2,000 gold plus a defensive pact, and the rejection of the formal payments-and-alliance offer for apparent lack of gold. The player reported offering 4,000 gold. The bridge recognizes the payment action, but sources the amount fields from the outbound AI proposal builder. A player offer made in Attila's diplomacy UI lacks that amount and payer data.
- **Changed** The watcher explicitly declines and reports unverified human payments in Live Monitor. It keeps the sensing failure out of strategic memory. Proposals with a supplied amount still reach the model with their recent chat context. Austria's prompt and the shared chat instructions require an independent strategic case for an offensive war and distinguish defensive treaties from offensive commitments. The native amount and payer capture for player-originated offers still requires a separate fix and live verification.
- **Offline verification** ran `python -m unittest discover -s tests -v` from an isolated copy while Attila was open. All 194 tests passed in 48.340 seconds, including regressions for an unverified UI payment and a supplied amount reaching the model with the transcript. Live behavior after the changes remains unverified.

## 23 November 2026 — Capture one-time gold payments from Attila's offer UI

- **Engine evidence** Static analysis of the hash-matched installed engine identified the payment action's signed amount and payment mode. The engine's transfer routine debits faction B and credits A for positive amounts, and reverses the transfer for negative amounts. The writer now reads the signed amount for a single active lump-sum payment and maps the payer relative to the identified proposer. It checks the action's type, vtable, and owning negotiation before decoding. Ambiguous and non-lump-sum terms retain the unverified-payment behavior.
- **Verification** Built the x86 `state_writer.dll` and verified its Lua export. Native compile-time cases cover offered and demanded amounts for both proposer orientations and reject invalid or unsupported terms. All 195 tests passed in 48.406 seconds from an isolated copy, including the Live Monitor payment-direction display. The installed DLL was read for comparison while Attila was open. A live player-offer test remains pending.

## 23 November 2026 — Wait for Muster before recruitment

- **Observed** The Turn 5 stance commands for Venice's Damiano, Milan's Uberto, and Nicaea's Andronikos reported success with the armies still in Default. Recruitment from the same command bundle failed for those armies, while Milan's and Nicaea's already-mustered armies queued units. On Turn 6, Uberto's initial recruitment failed in Default and the same units queued on the follow-up after his snapshot showed Muster.
- **Changed** The executor separates a Muster request from recruitment that depends on it. It checks the affected armies on later game ticks for up to four seconds. It sends orders for armies confirmed in Muster and records any skips for the others. Explicit Muster orders also suppress duplicate automatic stance requests. Turn reports and stored notes show recruitment receipts when orders are skipped or rejected, with the planner's text labeled separately.
- **Offline verification** `python -m unittest discover -s tests -v` passed all 196 tests in 48.704 seconds in an isolated copy. The new regression covers a mixed batch with one army reaching Muster and one remaining in Default, including receipt ordering and the reported outcome. The active campaign and installed game files were untouched. The updated timing still needs a live turn check.

## 23 November 2026 — Sicily Turn 9 monitoring and construction receipts

- **Observed** An independent state read confirmed Sicily on the player turn with no pending battle. The watcher had released its Turn 8 hold, cleared the queued holds, and detached. The last complete set of model turns was Turn 7. Milan queued three units across two already-mustered armies. Venice's older worker sent two recruitment orders while Damiano remained in Default and Attila rejected both. Austria secured two non-aggression pacts, and Attila rejected the Vienna industry order despite the model reporting it queued. Nicaea's Turn 7 move did not secure Dorylaion, which belonged to Germiyan by the Turn 9 snapshot.
- **Changed** Construction and repair failures now appear alongside the existing recruitment outcomes in the turn report and faction memory. The summary shows how many projects started and identifies the failed slots when the bridge supplies them. The planner's note is labeled unverified. A read-only replay of Austria's Turn 7 receipt reported zero construction starts and one rejection at Vienna slot 4.
- **Offline verification** `python -m unittest discover -s tests -v` passed all 196 tests in 46.491 seconds in an isolated copy. The existing construction retry regression now verifies that the live report and saved memory both put the engine's result before an inaccurate planner claim. The fix requires a new Python worker process. No saves, game packs, or installed files were changed.

## 24 November 2026 — 100-Turn MK 1212 AD & 74-Turn Vanilla ATTILA (WRE/ERE) Long-Run Stress Tests + Fixes

- **Reusable Campaign-Agnostic Archetype Prompts Created (`ai_agent/faction_ai/prompts/`):**
  - `archetype_pragmatic_expansionist.txt` (balanced homeland well-being, disciplined economy/disband brakes, opportunistic expansion)
  - `archetype_trickster_schemer.txt` (Trickster #1: deceptive diplomacy, divide-and-rule, opportunistic `break_treaty` + `declare_war` backstabs, gold extraction)
  - `archetype_trickster_tycoon.txt` (Trickster #2: aggressive expansion + wealth/trade maximization + betrayal & island sea-breakout)
  - Iterated mid-run alongside `planner.py` (anti-pleasantry chat spam rule) to fix bankruptcy loops, 80-tile distant chases, passive peace hoarding, and island isolation.
- **Bugs Found & Fixed Live During Stress Tests:**
  1. `state_writer/scripting.lua` (`prepare_briefing`): Fixed `has_garrison_residence()` skipping `probe_character_recruit` for all mobile field armies stationed inside settlements (distinguished true 0-upkeep static garrisons + added `garrison_residence():region()` fallback; redeployed via `install.py --install --with-state-reader`).
  2. `ai_agent/agy_agent/client.py`: Added 1-shot transparent startup retry in `AgySession.ask()` for transient initial `[Errno 32] Broken pipe` (`empty conversation id` seen on Bulgaria T3).
  3. `ai_agent/faction_ai/executor.py`: Allowed same-turn `break_treaty` + `declare_war` (+ `attack_*`) on one target by sorting `break_treaty` first and tracking diplomacy orders by type (fixed Venice T20 betrayal rejection; verified live on Venice T27 vs Milan).
  4. `ai_agent/faction_ai/briefing.py`: Suppressed `repair_options` while `under_siege` (Bulgaria T24) and added opposite-direction subculture prefix filtering (`_west_`/`_east_`, `_north_`/`_south_`) so ERE is no longer offered `att_bld_roman_west_*` buildings.
  5. `state_writer/scripting.lua` & `game_controler/end_turn/end_turn.py`: Fixed `appoint_new_general` observer-turn lock (`button_end_turn` stuck `inactive` with `blocking_ui: []` on MK 1212 T29/48/70/71/73) by prioritizing `button_hire` inside `respond_dilemma` + Win32 fallback when `button_end_turn` remains inactive (zero blocks across MK T73–T101 and Vanilla T1–T74).
  6. `ai_agent/faction_ai/run_turn.py`: Marked succeeded `construct_building` orders' slot and `region:building_key` in `new_busy_slots` so multi-turn builds are not re-offered in adjacent empty slots next turn.
  7. `ai_agent/faction_ai/planner.py` & `ai_agent/faction_ai/imperial.py`: Added `json.JSONDecoder().raw_decode` fallback in `_strip_json_fences` (fixed WRE T9 `Extra data`), wrapped Emperor Council call/parse in `try/except` so malformed Emperor JSON falls back cleanly to Regional Governor orders instead of dropping the empire turn (fixed WRE T12), and lifted misplaced `{"type":"memory_update"}` items out of Emperor `orders` into `memory_update`.
- **Live 100-Turn MK 1212 AD Stress Test (`campaign_data/stress100/`, disposable `AI_TEST_STRESS100.save`, `mk_fact_england` observer forced to peace, Turns `1 -> 101`, `443` deduplicated AI turns):**
  - Overall: `1,490` valid / `43` rejected (**`97.2%`** accuracy), **`11.35s`** avg hold, `72` speculative Step-1 cache hits, only `2` CLI/quota errors across 443 turns (`0` errors after T72).
  - `mk_fact_milan` (`archetype_trickster_schemer`, `gemini-4-hydrogen-low`): `100` turns, `436/436` (**`100.0%`**), `17.25s` avg hold; peaked at `6` regions (`#5` world power, T34) & `89,586` gold (T30), ended `1` region / `68,883` gold / `3` armies (`44`u), `minPO=100`.
  - `mk_fact_venice` (`archetype_trickster_tycoon`, `codex`/`gpt-6-luna` `medium`): `100` turns, `276/296` (**`93.2%`**), `11.03s` avg hold, `30` spec hits; peaked at `3` regions (T23), `11` trade partners (T1), `46,127` gold & `1,914` trade value (T101), `minPO_ever=-2`, `0` food shortages; extorted Milan in court chat (T14), executed same-turn `break_treaty` + `declare_war` on Milan (T27), demanded gold across 11 deals (`500–3,000g`).
  - `mk_fact_austria` (`archetype_pragmatic_expansionist`, `gemini-4-hydrogen-low` T1–71 -> `gemini-3.8-flash-low` T72–100): `100` turns, `288/294` (**`98.0%`**), `8.94s` avg hold; recovered from T10 `0` treasury bankruptcy, `minPO_ever=0`, `0` food shortages, ended `2` regions / `82,226` gold / `3` armies (`43`u) / `0` wars.
  - `mk_fact_hungary` (`archetype_pragmatic_expansionist`, `gemini-3.8-flash-low`): `100` turns, `329/342` (**`96.2%`**), `8.20s` avg hold, `31` spec hits; peaked at `6` regions (T30), survived 6-war `0` treasury crisis & counterattacked Milan to liberate Pecs and Veszprem, ended `2` regions / `15,278` gold / `3` armies (`31`u).
  - `mk_fact_bulgaria` (`archetype_pragmatic_expansionist`, `gemini-3.8-flash-low`): `43` turns, `161/165` (**`97.6%`**), `11.30s` avg hold; peaked at `5` regions (T24) & `31,554` gold (T40), eliminated by Nicaea on T44 (`watch_turns` handled elimination cleanly).
- **Live 74-Turn Vanilla ATTILA WRE & ERE Stress Test (`campaign_data/vanilla_roman100/`, disposable `AI_TEST_VANILLA_ROMAN100.save` from `AI_VANILLA_AKSUM.save`, `att_fact_axum` observer forced to peace, Governors `gemini-3.8-flash-low` + Emperor `codex`/`gpt-6-luna`, Turns `1 -> 74`, stopped cleanly on user request at T74, `142` deduplicated AI turns):**
  - Overall: `1,603` valid / `42` rejected (**`97.4%`** accuracy), **`15.9s`** avg hold, `2` errors (both WRE T9/T12 before Council JSON fix; `0` errors across T13–T74). All three Imperial Scaling tiers (`council` -> `hybrid` -> `full`) transitioned seamlessly mid-campaign.
  - `att_fact_western_roman_empire`: `68` turns (`council: 16`, `hybrid: 23`, `full: 29`), `788/806` (**`97.8%`**), `16.8s` avg hold; held `68 -> 48` (T17) -> `19` (T32, `#1` power) -> `2` (T52) against 15–17 simultaneous wars, eliminated on T70, then re-emerged on Crete (`att_reg_mediterraneus_orientalis_gortyna`) on T74 (`6,730` gold, `13`u).
  - `att_fact_eastern_roman_empire`: `74` turns (`hybrid: 45`, `full: 29`), `815/839` (**`97.1%`**), `0` errors, `15.1s` avg hold; cleared T17 food shortage, built up to **`394,910` peak gold (T73)** and **`185` peak mobile units (T65)**, ended T74 with `6` regions, `390,010` gold, `11` armies (`139`u), `avgPO=+60.2`, `0` damaged slots.
- **Cleanup & Verification:** Closed `Attila.exe`, deleted disposable saves (`AI_TEST_STRESS100.save`, `AI_TEST_VANILLA_ROMAN100.save`) from AppData, restored original `auto_save.save`, `Quick Save.save`, and `used_mods.txt` (MK 1212 AD, `1,444` bytes). `python -m unittest discover -s tests -v`: **`Ran 199 tests in 44.580s - OK`** (added regression coverage for `AgySession` startup broken-pipe retry, same-turn `break_treaty` + `declare_war` + `attack_*`, opposite-subculture `_west_`/`_east_` filtering, besieged `repair_options` suppression, succeeded-build `busy_slots` tracking, `_strip_json_fences` `raw_decode`, and Council Emperor fallback + `memory_update` lifting).
- **Post-Report Follow-Up Fixes (Dynamic Prereq Filter + Native CAI `MUSTER` Guard):**
  - `ai_agent/faction_ai/memory.py`, `briefing.py`, `run_turn.py`: Added faction-wide prerequisite suppression (`*:bkey`, 18-turn TTL, cleared on later success) when Attila rejects upgrades or repeated new buildings, plus target-region primary culture prefix filtering in `briefing.py` (blocking cross-culture chains like `mk_bld_ortkingdoms_*` from captured Balkan cities leaking into `mk_bld_itakingdoms_*` cities).
  - `state_writer/scripting.lua` & `ai_agent/faction_ai/watch_turns.py`: Snapshotted mobile army stances/movement at `FactionTurnStart` (`disable_movement_for_faction`) and added `restore_stolen_cai_muster` at the start of `build_prepared_briefing` (`FactionAboutToEndTurn`, before `dump_state`) to revert involuntary native CAI `MUSTER` hijacks back to `DEFAULT` and restore stolen movement points (`cm:replenish_action_points`).
  - **Verification:** Redeployed Lua via `python state_writer/install.py --install --with-state-reader` and verified `python -m unittest discover -s tests -v`: **`Ran 201 tests in 44.870s - OK`** (added `test_dynamic_prereq_suppression_and_region_culture_prefix_filter` and `test_restore_stolen_cai_muster_in_prepare_briefing`). Live in-game verification of these two post-report fixes is pending the next campaign run.
- **Siege-Viable Assault Odds & Anti-Hoarding Expansion Cues (`briefing.py`, `planner.py`, `prompts/archetype_*.txt`):**
  - `_annotate_assault_odds` now adds `rally_ratio` + `rally_cqis` for multi-stack convergence within 35 tiles, labels `0.90–1.24x` as `WINNABLE` (instead of timid `EVEN`), and distinguishes walled cities (`is_walled: true`) with `SIEGE_VIABLE` + `can_besiege: true` (`>= 0.72x` or `rally_ratio >= 1.05x`) so AI initiates multi-turn sieges (`attack_settlement` -> `maintain_siege` -> assault) instead of idling in `hold`.
  - Lowered `war_chest_surplus` from `15,000` (war-only) to `8,000` (war OR peace), added `can_expand_forces: true` (`treasury >= 6,000` and `army_count < army_cap`), and added peacetime `expansion_targets` (top 2 weak close non-allied neighbors) wired into `planner.py` anti-hoarding rules and all three reusable archetype prompts.
  - **Verification:** `python -m unittest discover -s tests -v`: **`Ran 202 tests in 46.396s - OK`** (added `test_siege_viable_rally_odds_and_peacetime_anti_hoarding_expansion_cues`). Live in-game verification pending next campaign run.

## 24 November 2026 — ATTILA Smart AI desktop launcher redesign

- The launcher now has a three-step Play tab, a Campaign Feed with turn and court status, and a Diplomacy Chat sidebar with unread counts. Advanced paths, campaign rules, and bridge diagnostics are in one dialog. Existing profile files and worker messages use the same formats.
- Offline verification passed all 202 tests with `python -m unittest discover -s tests -v` in 44.338 seconds. Hidden Tk checks exercised the setup dialog, faction editing, bridge status, turn reports, chat replies, recovery controls, and resizing at 125% DPI.
- The hidden `pythonw.exe` smoke test used `launch.pyw` and received preflight results from the real worker. Live campaign actions remain unverified.

## 24 November 2026 — MK 1212 AD 30-turn live verification

- Loaded a disposable copy of `AI_TEST.save` as England and forced observer peace before advancing. Ran five watched factions for 30 retained turns and verified T31 by reloading it. Each block used a sixth native-only End Turn to flush the autosave for the five-turn checkpoint.
- Baseline is Turns 1–30 of `campaign_data/stress100/`. Both sides have 150 deduplicated faction turns and 31 player-turn snapshots. Austria used Gemini 3.8 Flash Low in this run and Gemini 4 Hydrogen Low during the matched baseline. The tactical and Lua changes below took effect at the recorded boundaries.
- Attila became unresponsive on T7 after the five watched turns. Restarted from the verified T7 autosave, rolled back faction memory, and excluded the interrupted T7 attempt. The first T21 launch timed out waiting for the state reader. Its retry loaded the checkpoint and completed. Both incidents have logs under `campaign_data/stress30_v2/diagnostics/`.

| Checkpoint | Builds accepted / tried | Valid orders / total | End gold | Settlement attack orders | Armies raised | Hold orders |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| T5 | 6/17 → 5/18 | 91/92 → 113/115 | 37,312 → 32,799 | 0 → 2 | 1 → 4 | 30 → 8 |
| T10 | 6/22 → 6/20 | 182/185 → 203/205 | 61,748 → 31,507 | 0 → 7 | 2 → 6 | 49 → 16 |
| T15 | 7/25 → 6/21 | 258/265 → 267/275 | 82,611 → 31,369 | 2 → 13 | 3 → 6 | 63 → 31 |
| T20 | 7/29 → 6/23 | 333/342 → 341/350 | 110,237 → 42,241 | 3 → 25 | 3 → 6 | 87 → 49 |
| T25 | 9/34 → 8/30 | 393/407 → 441/454 | 106,763 → 38,318 | 5 → 30 | 3 → 9 | 94 → 70 |
| T30 | 12/44 → 10/36 | 478/498 → 556/571 | 106,927 → 40,164 | 8 → 32 | 6 → 12 | 103 → 85 |

Each checkpoint compares cumulative results, baseline → verification. An accepted build means Attila started the project. Order accuracy measures planner validation. The turn reports retain engine receipts separately.

| Faction | Builds accepted / tried | T31 gold | T31 regions | T31 mobile forces |
| --- | ---: | ---: | ---: | ---: |
| Milan | 1/11 → 2/10 | 85,623 → 13,428 | 3 → 5 | 4 → 7 |
| Venice | 0/7 → 1/5 | 5,556 → 11,602 | 1 → 1 | 4 → 2 |
| Austria | 2/5 → 0/2 | 3,440 → 2,601 | 2 → 2 | 1 → 2 |
| Hungary | 3/9 → 3/8 | 2,015 → 754 | 5 → 5 | 3 → 3 |
| Bulgaria | 6/12 → 4/11 | 10,293 → 11,779 | 2 → 4 | 2 → 3 |

- **Construction.** Engine acceptance was 12/44 (27.3%) → 10/36 (27.8%). Same-key rejection repeats fell from 11 to 8. No active faction-wide suppression key was reoffered in the inspected following-turn build options. Milan's grain upgrade failed at T1, stayed suppressed through T19, and failed again when retried at T21. For captured settlements with a visible primary chain, 19 of 65 culture-specific new-build options in the baseline used a different culture prefix from the primary building, compared with 0 of 46 during verification.
- **Offense.** Settlement attack orders rose from 8 to 32 and field-army attacks fell from 25 to 9. Both runs recorded seven settlement gains between player snapshots, with seven losses in the baseline and three in verification. Hold share fell from 103/478 (21.5%) to 85/556 (15.3%). Both runs recorded zero planner orders to maintain a siege or build siege equipment. The new run dispatched five automatic follow-ups of each type. Attila returned 'character force is not besieging' for all ten. Bulgaria's T22 and T29 captures completed in the attacking turn.
- **Activity and reliability.** Order validation improved from 478/498 (96.0%) to 556/571 (97.4%). Mean faction hold rose from 10.66s to 11.39s. Tactical turn errors were 1 → 0. Austria had one independent asynchronous review timeout during the new run. The last T30 force probes reported land armies / cap of Milan 4/6, Venice 2/3, Austria 2/3, Hungary 3/6 and Bulgaria 3/6 at their respective holds. The T31 column is the later player-turn snapshot.
- **Diplomacy.** Court chat stored 31 messages in the baseline and zero in verification. Milan demanded 1,000 gold from Pisa and 300 each from Dauphiné and Schwyz in formal deals. Venice demanded 1,000 from Hungary in a peace proposal and lost its capital to Croatia. The baseline's Venice broke its pact with Milan and declared war on T27. No treaty-break order was issued by either verification Trickster.
- **Faction outcomes.** Milan captured Pisa, Rome, Naples and Taranto and hit zero gold mid-campaign before recovering. Venice briefly captured Zagreb on T5, lost it before the following player snapshot, and finished with Candia. Austria retained two regions with zero accepted construction and no validated city or field attacks. Hungary retained five regions, hit zero gold, and trimmed its forces. Bulgaria lost Sredets and Tarnovo, retook Sredets, and captured Targoviste and Philippopolis.

- **Changes during verification.** T6 guidance calls for staging support before a direct fight at WINNABLE odds against reinforced targets. Bulgaria's T1 Philippopolis assault was rated 1.18× and lost. T11 corrected the executor's use of the real, indexed undefended-settlement move receipt and preserved unaffected orders in mixed siege batches. The companion prompt clarifies that artillery can trigger a direct assault. T16 added readback. T21 corrected the inverted movement percentage in the Lua guard. The T16–T20 audit had 25 start snapshots with zero eligible armies, and the corrected T21–T30 audit had 50 start snapshots covering 119 eligible army-turns and zero natural qualifying flips.
- **Controlled T31 check.** On a fresh disposable T31 reload, deliberately flipped mk_fact_austria army 168 to MUSTER and spent its movement. The guard reported 0% before restoration and the later state read showed MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT with 100% movement. Its position changed from [332, 490] to [337, 489] after a move order. The immediate prepared state still showed MUSTER. A final Python change refreshes the state and probes on a later game tick when stance restoration is still pending, and the new live planner briefing showed DEFAULT with movement available.
- **Cleanup.** Restored and verified SHA-256 for the original autosave, Quick Save, source save and active mod list. Closed Attila and deleted the disposable AppData save. The six saved checkpoints, comparable KPI windows, logs and controlled probe evidence remain under `campaign_data/stress30_v2/`. The full suite passed 202 tests at the original baseline and 205 tests after the final source change. Lua was redeployed after T15 and T20 with the state reader.
- **France vs LLM England.** Keep this in observer testing. The run showed stronger expansion in Milan and Bulgaria and lower combined treasury, with continued construction failures, bankruptcies and no sustained siege. England was the observer during verification.

## 2026-11-24 — Engine-Backed Buildables, Recurring Faction Finance, Native `attack_garrison`, and Conditional Auto-Siege Follow-Ups (Live Verified)

Implemented and live-verified four targeted fixes addressing the remaining defects from the `stress30_v2` 30-turn verification:

1. **Undefended settlement attacks (`nat.attack_garrison` / `MoveOrderMgr::AttackGarrison`):**
   - Added SEH-safe `nat.attack_garrison(model, attacker_char, garrison_residence)` in `state_writer/native/state_writer.cpp` calling verified `empire.retail.dll` functions `MakeCharHandle (0x006D1600)`, `Faction_MarkCommanded (0x00716690)`, and `MoveOrderMgr::AttackGarrison (0x00A42350)` (checking its `bool` return value) via `World + 0x1C30`.
   - Updated `state_writer/scripting.lua` `attack` handler to dispatch `nat.attack_garrison` against `region:garrison_residence()` whenever `resolve_region_defender` returns `nil` (falling back to `cm:move_to` only if native dispatch fails or is unavailable).
   - **Live test (`AI_TEST_VERIFY_FIXES.save`, Turn 1):** `mk_fact_england` army `cqi=46` dispatched `attack` with `prefer_native_garrison=True` against `att_reg_britannia_inferior_segontium` (`mk_fact_wales`). Across two legs, the army marched from `(148, 588)` -> `(116, 589)` -> `(108, 589)`, set `under_siege=True`, and triggered `pending_battle` (`is_active=True`, `contested_region=att_reg_britannia_inferior_segontium`, `battle_type=settlement_standard`).

2. **Engine-verified legal build options (`nat.probe_slot(..., "buildables")` + `twase.building_level`):**
   - Extended `nat.probe_slot` in `state_writer/native/state_writer.cpp` to invoke Attila's `site->vtable[0x78](&vec, 1, 1, 0, 0)` (returning exact legal `BuildingLevel` keys for that slot, already filtered by Attila for tech, culture, religion, prerequisites, and chain rules) and free the vector via `RVA_CampaignFree (0x000E98C0)`.
   - `state_writer/scripting.lua` collects `buildable_by_slot` and caches exact `create_cost` / `create_time` / `upkeep_cost` / `chain` / `level` via `twase.building_level` into `buildable_meta` during `prepare_briefing`.
   - `ai_agent/faction_ai/briefing.py` and `run_turn.py` treat probed `buildable_by_slot` as authoritative (strictly excluding unprobed/tech-locked/unaffordable buildings, round-robining across occupied slots so every upgradeable slot is represented, and skipping `*_generic` / `*_generic_1` placeholders in the unprobed offline fallback).
   - **Live test (`AI_TEST_VERIFY_FIXES.save`, MK 1212 AD):**
     - Direct multi-faction construction check from engine-verified `build_options`: **4/4 (100%) accepted** by Attila (`mk_fact_milan`: `att_bld_religion_catholic_major_monestary_2`, `mk_fact_austria`: `mk_bld_cenkingdoms_major_churchland_1`, `mk_fact_hungary`: `mk_bld_cenkingdoms_castle_2`, `mk_fact_bulgaria`: `mk_bld_ortkingdoms_city_walled_1`), with zero `cost=0` entries.
     - 2-campaign-turn (4 live LLM turns) `watch_turns.py` check (`mk_fact_milan` + `mk_fact_bulgaria`, `agy/gemini-3.8-flash-low`): **2/2 (100%) LLM `construct_building` orders accepted** (`att_bld_all_resources_gold_mine_2` on T1 and `mk_bld_ortkingdoms_civic_butcher_2` on T2), `0` rejected orders across all 4 turns (`19/19` valid). Combined live construction acceptance: **6/6 (100%)** vs `10/36 (27.8%)` in `stress30_v2`.

3. **Recurring faction income / expenses / net income (`nat.probe_faction_finance`):**
   - Added SEH-safe `nat.probe_faction_finance(model, faction)` reading `faction + 0x168` via `RVA_Econ_GetCurrent (0x0083FC90)`, `RVA_Econ_RecurringIncome (0x0085D840)`, and `RVA_Econ_RecurringExpense (0x0085D7F0)` (`net_income = income - expenses`).
   - Wired through `prepare_briefing` -> `run_turn.py` -> `briefing.py` (`our_faction.income`, `our_faction.expenses`, `our_faction.net_income`) and noted in `planner.py` rules.
   - **Live test (`AI_TEST_VERIFY_FIXES.save`, Turn 1):** Milan `5309 - 3954 = +1355`, Austria `4806 - 4014 = +792`, Hungary `8060 - 5824 = +2236`, Bulgaria `6043 - 4681 = +1362` (all matching `losing_money=False`). During the live 2-turn LLM run, Milan T2 explicitly cited `maintaining positive net income` in its turn plan.

4. **Conditional automatic siege follow-ups (`only_if_besieging`):**
   - Marked automatic `build_siege_equipment` and `maintain_siege` follow-ups appended by `ai_agent/faction_ai/executor.py` with `"only_if_besieging": True`.
   - Updated `state_writer/scripting.lua` so conditional follow-ups return `ok=true, skipped=true` when the army is not besieging (e.g. after an immediate same-turn capture), while explicit planner orders keep strict `ok=false`.
   - **Live test (`AI_TEST_VERIFY_FIXES.save`):** Verified `3/3` on non-besieging `mk_fact_milan` army (`only_if_besieging=True` skipped both cleanly with `ok=True, skipped=True`; explicit `maintain_siege` returned `ok=False, character force is not besieging`).

- **Build, deployment, tests, and cleanup:** Rebuilt x86 `state_writer/native/build/state_writer.dll` (`sha256: 3bd08cfaa67137160dad0ad2325f0fe06bcbe9bdd13cb2b8883b91bd85191c9d`), deployed Lua + DLL with `python state_writer/install.py --install --with-state-reader`, added unit/Lupa tests (`207/207` passing via `python -m unittest discover -s tests -v`), closed Attila, deleted the disposable save and scratch folder, restored `auto_save.save` and `Quick Save.save`, and confirmed `used_mods.txt` hash unchanged.


## 25 November 2026 — France vs Smart AI Playtest Fixes, Zero Human-Leak Hardening, & Code Review

- **User-driven live playtest observations (MK 1212 AD, human France vs Smart AI England/Flanders/Toulouse/Aragon/etc.):**
  - England left an embarked army idling off Rouen for 4 turns due to tunnel-visioning on an old plan and lacking sea-parking/transport-safety guidance, while Eustace wasted all of Turn 6 in Nottingham after `set_stance: DEFAULT` cleared `MUSTER` without replenishing AP.
  - Flanders launched a suicidal war because `state_reader` and `prepare_briefing` did not expose other factions' puppet states (`vassals`/`vassal_of`), and attacked with two stacks more than 6 tiles apart so the second stack could not reinforce.
  - Toulouse did not see besieged-city attrition on its starving garrison, and after losing its last settlement (0 regions, taking homeless attrition with two full stacks besieging Toulouse) agreed in Diplomacy Chat to peace for 30,000 gold without its city (neither knowing `homeless_survival_crisis` nor seeing its own region count / besieging armies in chat/offer prompts).
  - Launcher `Pick N Factions…` spinbox had gray-on-white unreadable text, and random prompt assignment needed to stay restricted to general `★` universal archetypes.
- **Implemented fixes (including pre-handoff UX/lore/diplomacy additions & full Code Reviewer audit):**
  1. **Launcher & Faction Lore (`campaign_data/launcher/app.py`, `profiles.py`, `ai_agent/faction_ai/faction_lore.py`, `state_writer/native/state_writer.cpp`):**
     - Styled `TSpinbox` for the dark theme, removed custom-prompt mixing from random faction setup, and hardened `profiles.pick_random_prompts` fallback to prefer general `archetype_*.txt`/`universal_strategist.txt` prompts.
     - Added official `.loc`/`.esf` faction background parser (`faction_lore.py`, toggleable via `include_faction_lore`), ruler profile tags (`our_faction.leader`), attitude tiers (`att`/`attitude_tier`), and `UninstallCaiRespondHook` on `DLL_PROCESS_DETACH`/`disable_diplomacy_hook`.
  2. **Lua Bridge (`state_writer/scripting.lua`, `state_reader/scripting.lua`):**
     - `force_character_force_into_stance(..., DEFAULT)` now calls `cm:replenish_action_points` when exiting a prior-turn stationary stance (`MUSTER`/`LAND_RAID`/`RAIDING`/`SET_CAMP`/`AMBUSH`) with `before_mp_spent >= 95` and no action yet taken this turn (`M.acted_this_turn`, scoped per turn, reset on `FactionTurnStart`, and tracking `move_to`/`attack`/`recruit_unit`/`initiate_siege_assault`/`leave_garrison`/`join_garrison` plus `raise_army` with inline `recruit_units`).
     - Extended `restore_stolen_cai_muster` to revert involuntary native CAI flips into `MUSTER`, `LAND_RAID`, `RAIDING`, `SET_CAMP`, or `AMBUSH`.
     - Added `pcall`-isolated `world_vassals` scan (`nat.query_treaty`) in `build_prepared_briefing` (propagated to speculative peer turns in `watch_turns.py` and preserved across Step-2+ refreshes in `run_turn.py`), and emitted `home_region` in `state_reader` fast mode (removing duplicate `full`-mode recomputation).
  3. **Tactical & Diplomatic Awareness (`config.py`, `briefing.py`, `planner.py`, `run_turn.py`, `memory.py`, `watch_turns.py`, `imperial.py`, `prompts/*.txt`):**
     - Tightened `REINFORCEMENT_CANDIDATE_RADIUS` from `12.0` -> `6.0`, updated `_annotate_assault_odds` 6-tile target cluster check, and updated all prompts (`universal_strategist.txt`, `bulgaria_balkan_warlord.txt`, `ere_eastern_hegemon.txt`, `iberia_almohads.txt`, `lotr_woodland_realm.txt`, `sassanids_eastern_hegemon.txt`, `visigoths_horde_conqueror.txt`, `imperial.py`) to `<= 5–6` tiles.
     - Exposed besieged city attrition (`siege_attrition_risk`, `garrison_avg_strength_pct`, `garrison_men`), world `vassals`/`vassal_of`, and `homeless_survival_crisis: true` + `region_count` + persistent ancestral `home_region` (saved in `memory.py` so it survives losing the last settlement) across turn briefings, Diplomacy Chat, formal Diplomacy Offers, chat deltas, and Grand Strategy Reviews (also fixing a Python `0 == False` filter bug in `build_strategic_summary` that previously dropped `region_count: 0` and `treasury: 0`).
     - Added prompt rules for anti-tunnel-vision plan pivoting, balanced sea/transport safety (no idling at sea or ending a turn in transports beside enemy ports/armies when not attacking this turn), same-turn retreat pursuit (`attack_army` again when `can_move: true`), home-seat pride, and Attila's inability to gift settlements in diplomacy.
     - Added a `0.85s` settle wait in `watch_turns.py:_after_step_settle` for `set_stance` orders so Attila's async stance commit completes before Step-2 state refresh.
  4. **Zero Human-vs-AI Identity Leaks (`planner.py`, `run_turn.py`, `memory.py`, `watch_turns.py`, `imperial.py`, faction prompts):**
     - Stripped `player_faction_key`, `is_human_player`, `"human": true`, and `"HUMAN PLAYER"` wording from all prompts, warm replan deltas, imperial prompts, and chat headers; merged `diplomatic_player_chat` seamlessly into `diplomatic_court_chat`; renamed prompt-exported `pending_human_deals` -> `pending_deals`; removed `"Player"` labels from milestones and deal history; and sanitized `dispatched_to_human`/`human_outcome` from Step-2+ deltas — while keeping the player faction symmetrically listed in `chat_recipients` so AI courts still chat with the player identically to peer AI courts.
- **Deployment & Verification:**
  - Installed updated Lua mods across all 5 campaign folders via `python state_writer/install.py --install --with-state-reader` (`Attila.exe` closed, `0` warnings).
  - Offline test suite (`python -m unittest discover -s tests -v`): **`Ran 219 tests in 46.956s — OK`** (added `test_homeless_crisis_siege_attrition_vassals_6tile_reinforce_and_no_human_leak` and `test_muster_and_raid_to_default_restore_ap_unless_acted_this_turn`). Live in-game verification of the 25 Nov fixes (especially async `MUSTER -> DEFAULT` AP persistence and `world_vassals` in a live turn) is pending the next Attila session.

## 26 November 2026 — Vanilla four-faction checkpoint trials

- Started from a disposable copy of `AI_VANILLA_AKSUM.save` with an empty `used_mods.txt` and Aksum held at peace. The live Turn 1 region graph confirmed that Geats (`att_fact_gauti`, pragmatic expansionist) and Himyar (`att_fact_himyar`, trickster tycoon) were settled and had no land border with either Roman empire. Their nearest Roman settlements were about 148 and 134 map tiles away, respectively.
- Two setup runs reached T6 before changes were deployed. Both produced 20 faction-turn reports. The first accepted 51/51 construction orders and Geats took Hafn. The second accepted 39/40 orders. The engine listed a farm at Neapolis and then rejected that specific start. The same building key succeeded elsewhere, so the correction limits the cooldown to the affected building and region instead of treating that receipt as evidence against the whole slot or faction. The engine's reason for the rejection remains unknown.
- At the second T6 gate, the audit scanned 71 recorded model requests with zero identity markers. Code review separately reproduced an identity marker in the raw diplomacy receipt pathway to follow-up prompts and legacy memory. The prompt-facing copy now uses neutral receipt text. The raw game acknowledgements remain available for audit.
- Verified vassal data before planning and in the submitted briefings. On the second attempt, all 11 prompt views of besieged owned settlements included the attrition warning, garrison strength and garrison manpower. This verifies visibility. Garrison losses and the other tactical scenarios are tracked separately.
- Fixed two additional prompt paths found during review. Field army targets retain their six-tile reinforcement candidates in the compact prompt. A changed vassal relationship invalidates stale speculative orders even when the set of visible enemies is unchanged.
- The stock TWASE release sometimes crashed during process teardown. Reproduced the sequence, rebuilt TWASE v1.4.0 with a scoped teardown fix, and tested the rebuilt DLL in disposable sessions. The harness parks and restores the installed third-party DLL. Earlier rolling autosaves represented the turn being left, so the v2 bridge now uses a reserved filename for exact checkpoints. The live save probe wrote a T1 checkpoint, verified the header and reloaded it at T1.
- In a separate disposable setup probe, Aksum general CQI 163 switched from MUSTER to DEFAULT and movement remained restored after the async commit (100% spent to 0%). RAIDING was not exercised by that probe.
- Redeployed the state-writer and state-reader through the additive installer. The offline suite passed all 228 tests before the post-fix campaign restart. Both T6 attempts and the save/reload probe closed Attila and restored `used_mods.txt`, `auto_save.save`, and `Quick Save.save` with matching SHA-256 hashes. The source save also matched its recorded hash. These results are from setup and initial checkpoint trials.
- The first accepted block reached T6 and produced an exact, reloadable checkpoint. The following attempt stopped at T9 when a scripted Himyar declaration bypassed the engine diplomacy lock and the attack on Adulis opened a blocking battle. Attila exited with code 0 and all protected hashes matched. The harness now rejects scripted declarations and attacks against Aksum before dispatch while the normal game rules remain in effect for other targets. The full suite passed 229 tests, and the campaign reloaded T6 to replay that block.
- The T6–T11 replay passed inspection. Aksum stayed at peace, and the validator rejected a prohibited order under the campaign rules. The engine accepted 48/49 construction starts, and the audit found zero identity markers in 77 recorded model requests. At T11, WRE held 54 regions with 33,940 gold and +25,817 recurring net income. ERE held 35 regions with 22,030 gold and +22,785 net. Geats held one region and Himyar held two. The exact T11 checkpoint was saved and the next block started.
- T11–T16 passed inspection with 48/50 accepted builds and zero identity markers in 71 recorded requests. At T13 two Himyar armies exited camp and regained movement after the engine tick without another order consuming movement. All 41 besieged-city briefings included the attrition warning, and 38 supplied garrison strength and manpower. Both construction rejections were ERE aqueduct starts in solvent cities on different turns, despite the engine listing the building. At T16 WRE held 48 regions and 40,572 gold, and ERE held 35 regions and 46,847 gold. Geats held one region and Himyar held two. The exact T16 checkpoint was saved and the next block started.
- T16–T21 passed inspection with 41/43 accepted builds and no identity markers across 57 recorded model requests. WRE shifted from Council to Hybrid on T20. At T21 it had 38 regions and 27,192 gold. ERE had 34 regions and 45,723 gold. Geats held one region with 20 mobile units, and Himyar held two with 32. A Geats army regained movement on T18 and T19 but still read as MUSTER after each probe. That army was in DEFAULT by the T21 snapshot, so the earlier readings do not verify a same-turn stance change. The exact T21 checkpoint was saved and the next block started.
- The first T21–T26 attempt paused after the construction gate found six rejected starts. Two WRE construction orders followed ten repairs that debited 14,358 gold and left only 1,034 for projects listed at 4,200 and 1,500. The validator previously reserved construction funds without accounting for repairs. It now reserves the damaged share of the base construction cost before local discounts, matching the pattern in the live repair receipts, and validates subsequent orders against the remaining treasury. All 229 tests passed. Attila exited cleanly, the protected hashes matched, and the replay launched from T21. Four construction rejections in that attempt were at apparently solvent treasuries and remain unexplained.
- The T21–T26 replay passed with all 30 construction starts accepted, no control issues, and zero identity markers in 39 recorded model requests. At T26 WRE held 21 regions, 28,644 gold and +19,520 net income. ERE held 34 regions, 50,845 gold and +34,332 net. Geats held one region with 22,773 gold and 18 units. Himyar held two with 5,023 gold and 32 units. The exact T26 checkpoint was accepted and the next block started.
- The first T26–T31 attempt accepted 39/43 starts. All four rejections were Western Roman water buildings listed by the engine at adequately funded sites. Inspection of the installed engine showed that the construction entry point re-enumerates with the same flags as the briefing probe, then separately dispatches the start. The exact downstream rejection condition remains unverified. Smart AI now records affordable rejections of engine-listed choices separately from successful construction and backs off the faction-wide choice after failures in two settlements. A successful start clears that evidence. The 229-test suite passed, and the replay launched from T26 after a clean close and verified restoration.
- The T26–T31 replay accepted 35/38 builds. The three remaining rejects were the known Roman water-building issue, and both affected building keys were on cooldown by T29. WRE submitted no further attempts for those keys on T29–T30. I accepted the exact T31 checkpoint after reviewing the construction exceptions. The audit found no control issues and zero identity markers in 50 recorded model requests. WRE ended at 13 regions and 21,574 gold, ERE at 34 regions and 79,615 gold, Geats at one region with 43 mobile units and Himyar at two regions with 32.
- T31–T36 passed with 26/26 accepted builds and no identity markers in 37 recorded model requests. WRE fell to eight regions, shifted to Full mode on T32, and ended with 12,875 gold, +7,592 net income, and 35 mobile units. ERE held 33 regions and grew to 142,829 gold, +40,237 net income, and 151 mobile units. Geats held one region and Himyar held two, with 43 and 32 mobile units respectively. The exact T36 checkpoint was saved and the next block started.
- T36–T41 accepted 24/26 construction starts. I reviewed two unrelated ERE rejections on T38 at Ephesus and Thessalonica. Both had adequate treasury, and the evidence did not identify a new common defect. Aksum stayed at peace, and no control problems or identity markers appeared in the 40 recorded model requests. ERE grew from 142,829 to 164,515 gold while Smart AI construction, repairs, recruitment and army raises produced 64,359 gold in immediate treasury debits. ERE finished with 32 regions and 180 units. WRE fell to two regions and 5,841 gold. Geats held one region and Himyar held two. The exact T41 checkpoint was released after inspection.
- T41–T46 passed with all 34 builds accepted and zero identity markers in 40 recorded model requests. WRE still held two regions and 41 units. ERE held 32 regions and 199 units, and its treasury rose to 282,294 gold. Geats held one region and Himyar held two. The user revised the endpoint to the start of T60, so the final four-turn block will be inspected separately and the baseline compared at the same player turn.
- T46–T51 passed with 29/30 construction starts accepted and zero identity markers in 37 recorded model requests. ERE's upgrade rejection was the same military building key seen on T38. ERE held 32 regions with 376,060 gold and 191 mobile units. WRE still held two regions, but had only 1,803 gold and −787 net income. Geats and Himyar held one and two regions respectively. The run will save and stop at T56 so the final four turns can end exactly at the revised T60 endpoint.
- T51–T56 passed with 26/26 accepted builds. Himyar gained a third region. Western Rome remained at two regions with 1,769 gold, while Eastern Rome's treasury passed 500,000. The runner saved T56 and closed Attila with exit code 0. The restoration hashes matched, and the saved block was audited before the final T56–T60 replay.

### Final result at the revised Turn 60 endpoint

The measured run ended on the player turn at T60, covering 59 end turns across eleven five-turn blocks and a final four-turn block. All four factions remained active and produced 236 faction-turn reports with zero reported turn-handler errors on the accepted trajectory. Attila accepted 399 of 413 measured construction orders (96.6%). The final block accepted 16 of 17. Aksum remained at peace on the accepted trajectory. Abandoned attempts remain in the experiment archive and are excluded from these totals.

| Faction | T60 regions | Gold | Net income | Mobile units | Public order |
| --- | ---: | ---: | ---: | ---: | ---: |
| Western Rome | 2 | 5,705 | +1,665 | 34 | +92.0 |
| Eastern Rome | 31 | 639,262 | +59,459 | 173 | +66.5 |
| Geats | 1 | 36,721 | +3,090 | 43 | +98.0 |
| Himyar | 3 | 24,726 | +4,343 | 32 | +38.3 |

Compared at T60 against the 24 November run, Western Rome went from one region and two units to two regions and 34 units. It was alive at T60 in both runs, so this run cannot establish later survival. Western Rome moved from Council to Hybrid on T20 and to Full on T32. Its construction acceptance rose from 90/151 to 121/126. Formal diplomacy fell from 18/87 accepted proposals to 10/65. It dispatched 28 attacks versus 16, with no confirmed settlement capture or assault in either T60 window.

Eastern Rome held 31 regions versus 10, had 173 units versus 139, and ended in three wars versus seven. It remained in Hybrid. Immediate debits for Smart AI builds, repairs, recruitment and army raises totalled 746,854 gold, yet its closing treasury grew to 639,262 versus 327,526 at the matching turn and 390,010 at the baseline's T74 close. The excess treasury problem persisted alongside increased investment. Construction rose from 65/130 to 233/242, while formal proposals fell from 15/41 accepted to 9/29. Both T60 windows contained one confirmed settlement capture. The new run's capture was Marcianopolis on T56. Neither run showed improved siege conversion at this horizon. The two extra controlled factions and replayed turns limit causal comparisons.

Geats remained at Hrefnesholt, built up from 26 to 43 units, and ended at peace with two trade partners. It dispatched 16 attacks and recorded one confirmed victory and no confirmed settlement captures. The Hafn capture was from an abandoned setup run. Himyar captured Hira on T54, ended with one trade partner and a war with Lakhmid separatists, and grew from 13 to 32 units. Public order fell after expansion. Its two dispatches yielded one confirmed defeat and one victory.

- Vassal data reached all 236 live turn preparations, and submitted briefings showed the relationships. All 2,142 recorded reinforcement candidate appearances were within six tiles. The audit found zero player-identity markers in 610 captured requests and 339 saved briefings.
- All 185 briefing views of besieged owned cities carried the attrition warning. 179 also provided garrison strength and manpower. Snapshot matching could not confirm actual attrition losses. Homeless survival, direct retreat pursuit, and RAIDING-to-DEFAULT restoration were unexercised or unverified.
- The separate MUSTER probe observed movement restored after the engine tick. Five regular-run MUSTER samples showed restored points while the stance still read as MUSTER. Twelve live camp exits restored movement after settling. A later audit correction used the cached Vanilla water map to confirm 35 transport snapshots, including ten consecutive stationary locations and three exposures near enemy ports or forces. Sea-parking avoidance remained inconsistent.

### Final code review

- Reviewed the v2 runner's save isolation, backup verification, process shutdown, replay sidecars, audit gates, and exact final-turn limits. The runner checked the T60 save header before teardown. The comparison script validated contiguous accepted blocks, used the shared T60 snapshot and T1–T59 action window, and excluded abandoned attempts. The audit now detects land armies on Vanilla water tiles even when the engine's sea-turn counter is zero. Transport location alone cannot explain why an army stopped.
- Reviewed the Lua, C++ and Python checkpoint path for wrong turn or phase, active battles, wrong campaign or observer, unexpected model pointers, and file collisions. The native action requires experiment opt-in and uses one reserved basename. It preserves the supported existing command paths and checks the engine ABI. The TWASE teardown patch is temporary for the run. The original DLL was restored.
- Reviewed planner, memory and turn-runner changes for prompt receipt redaction, legacy memories, vassal changes during speculative planning, reinforcement serialization, and construction cooldowns. The engine receipts remain intact in audit logs. The cooldown requires independent, affordable rejections in two settlements and clears on successful construction. The engine's downstream rejection conditions remain undocumented.
- Reviewed briefing, executor, configuration and watcher changes for repair estimates, cumulative budgets, guarded observer attacks, opt-in telemetry, and cleanup of pending holds. Repair estimates use the damaged share of the base price before discounts. The rule is conservative where local discounts apply, and no exact estimate is available from a missing building record. Observer protection applies only when the harness configures it. Regression coverage includes faction identity, reinforcements, vassal invalidation, observer protection, repair budgeting, and repeated construction rejection.
- Attila exited with code 0 and the watcher released its holds. The original mod list, auto save, Quick Save, and source save matched the recorded SHA-256 hashes. The temporary engine and launch saves were gone, and 16 generated checkpoint or probe saves were removed. Logs, audited snapshots, backup copies and structured results were retained.
- The final full offline suite passed all 229 tests after the audit and reporting changes. A separate final check confirmed Attila was closed, no generated checkpoint saves remained, and all four protected file hashes still matched.

## 26 November 2026 — Deep Code Review Targeted Bugfix Batch (16 Approved Fixes)

- **Bridge & Native DLL (`state_writer/native/state_writer.cpp`, `state_writer/scripting.lua`):**
  - Replaced both 4-arg `:find("not besieging", 1, true)` calls in `build_siege_equipment` and `maintain_siege` with 2-arg `:find("not besieging")` (preventing Attila Lua 5.1 stack corruption).
  - Hardened `restore_stolen_cai_muster` to check `has_acted_this_turn` and consume `M.turn_start_armies` entries one-shot per turn.
  - Closed the same-turn stationary-stance AP exploit (`DEFAULT -> RAIDING/AMBUSH/MUSTER -> DEFAULT` now marks `acted_this_turn`, plus `zero_action_points`), and restored prior stance/AP when `recruit_unit` forces `MUSTER` and native recruitment fails.
  - Fixed C++ SEH/memory safety in `SehProbeNegotiation` (closes temp negotiation on SEH via `SehCloseNegotiationSafe`), `TryBuildBodyguardCost` (guards `cfree` with `IsAlignedPtr`), and `SehRaiseArmy` (only invokes `cands_dtor` when `PopulateLandCandidates` succeeded).
- **AI Brain, Prompts, Terrain & Imperial Council (`executor.py`, `briefing.py`, `planner.py`, `imperial.py`, `terrain_map.py`, `prompts/*.txt`):**
  - Allowed besieging `attack_settlement` to bypass the `can_move` gate so besieging armies with `can_assault: true` (or artillery/unwalled targets) can launch assaults cleanly.
  - Fixed `propose_deal` validation so stripping an already-active or untradeable treaty never silently degrades a deal with `offer_gold` into an unconditional gold gift.
  - Removed remaining human-vs-AI identity leaks (`build_court_reply_prompt` now uses `compact_chat_briefing`; removed `is_human_player` emission and `other_key == player_key` special-casing in `briefing.py`).
  - Removed enemy cities from `hostile_army_pts` (undefended border enemy cities no longer mark own cities `threatened: true`) and deleted the four contradictory economy flags (`war_chest_surplus`, `can_expand_forces`, `upkeep_pressure`, `consolidate_hint`) from `briefing.py`, `planner.py`, `imperial.py`, and faction/archetype prompts.
  - Fixed Imperial Council mode (forwarded `allied_with`/`vassals`/`net_income`/`force_management`/`levy_pool`/scoped `rally_opportunities` and theater-scoped `assault_odds` to Governors; gave Emperor its 25% reserve budget, compact owned `regions`, diplomatic inbox/chat, and conditional rules; enforced treasury cap and `transfer_units` `target_cqi` / `upgrade_building` conflict checks in `_merge_council_orders`).
  - Fixed `terrain_map.py` (`is_water()` matches `classify_raw_tile` so A* crosses fordable rivers; army overlay prefers `"name"`; offshore navies/at-sea forces excluded from land ZoC & A* obstacles; A* skips 45k retry when an island's full connected component is exhausted without hitting the bounding box) and added Turn-0 water-tile `is_at_sea` detection in `briefing.py`.
- **Watcher, Save-Reload, Fullscreen Focus & Launcher (`watch_turns.py`, `run_turn.py`, `diplomatic_chat.py`, `state_writer/install.py`, `launch_continue.py`, `campaign_data/launcher/{worker,app}.py`):**
  - Made `derived_cache` thread-safe via `_DERIVED_CACHE_LOCK` + atomic `_entry` swap and isolated per-batch `spec_derived_cache` for `spec_pool`.
  - Fixed save-reload rollback (enabled periodic reload detection in default CLI mode, switched to `max_expected` so eliminated factions don't freeze detection, re-applied `lock_native_diplomacy` after reload, cleared `buffered_offers`, added `diplomatic_chat.prune_future_turns` + unread inbox turn filter, and called `sync_memory_for_turn` in `handle_pending_diplomacy_request` and `preloaded_state_briefing`).
  - Added `CREATE_NO_WINDOW` + hidden `STARTUPINFO` to `tasklist` calls in `state_writer/install.py` and `launch_continue.py` to stop console-flash fullscreen focus loss.
  - Extracted `_prune_dead_factions` in `launcher/worker.py` so `resume` prunes eliminated AI factions identically to `_start()`, and updated `launcher/app.py` to show real pause error reasons instead of always overwriting them with the popup prompt hint.
- **Verification & Deployment (Offline-verified; live in-game verification pending next Attila run):**
  - Rebuilt x86 `state_writer/native/build/state_writer.dll` (`181,760` bytes, `luaopen_state_writer`, SHA-256 `38180f8d1580ffebb31b4434d1c98b79f6e7a167e8991fa3cb65e36e74604b56`).
  - `python -m unittest discover -s tests -v`: **`Ran 232 tests — OK`** (updated 4 economy-flag tests and added 3 regression test suites covering all 16 fixes).
  - Synced updated Lua mods and rebuilt DLL across all 5 Attila campaign folders (`bel_attila`, `cha_attila`, `main_attila`, `main_attila_map`, `pro_attila`) via `python state_writer/install.py --install --with-state-reader` (`0` warnings, `Attila.exe` closed).


### 2026-11-26 — Hardcoded rule & prompt cleanup from user review (`pravila-smart-ai-s-biljeskama.html`) + independent code-review audit
- **Implemented rule changes (offline code + prompt + launcher wiring):**
  - Economy & spending: removed `war_chest_surplus`, `can_expand_forces`, `consolidate_hint`, and all hardcoded gold thresholds across all 25 prompt `.txt` files; added general spend-each-turn guidance plus a conditional `>= 15,000` large-treasury warning (`planner.py`, `imperial.py`).
  - Peacetime `upkeep_pressure`: kept `upkeep_pressure` ONLY when not in active war/battles/sieges/blockades/threatened/rebel regions and only when `total_army_upkeep > 0 or bool(own_armies)` (`briefing.py`, `planner.py`, `imperial.py`).
  - `repair_options`: filtered repairs whose `estimated_cost > treasury` across initial briefing (`briefing.py`), offline retry briefing & follow-up check (`run_turn.py`), and Council Governor local budget (`imperial.py`).
  - Combat & coordination: clarified `<= 5–6` tile max reinforcement distance and unified `rally_opportunities` into the 2-step move-then-attack rule (`planner.py`); fixed `assault_odds` distant-cluster inflation, amphibious self-exclusion, `0.0%` strength handling (`briefing.py`), and Council Governor `cqi_a`/`cqi_b` rally key mismatch (`imperial.py`).
  - Neutral next-turn holding estimate: removed `relief_trap` and `[TRAP]` alerts while preserving `enemy_1turn_units`/`threat_1turn_ratio` as neutral `|1t_relief=Xu@Yt(hold=Zx)` (`briefing.py`, `planner.py`).
  - `enemy_1turn_threat`: switched from raw unit counts to `_estimate_combat_power` (unit health × quality) plus nearby/containing own city garrisons and `1.15x` wall bonus when inside a walled city (`briefing.py`).
  - Softened `home_raid` guidance (`planner.py`, `imperial.py`, and 6 personality `.txt` prompts) from mandatory immediate intercept to threat-aware assessment.
  - Conditional `disband_army`: removed from default schema/rules; activates only when a 1–2 unit non-leader shell army sits outside cities/threatened regions (`planner.py`, `imperial.py`, `executor.py`), with `is_faction_leader` tagged on the leader army even when `include_leader_profile=False`.
  - Removed `ENEMY_ZOC_ALERT_RADIUS` / `enemy_zoc_nearby` and visual `z` map clutter (kept silent A* obstacle routing in `terrain_map.py`; cleaned stale `z` mentions from 3 prompts).
  - `winter_attrition_risk`: removed `turns_in_enemy_regions` trigger and field; kept winter cold zones and attrition terrain tiles (`desert`/`swamp`/`marsh`/`winter tundra`) via `terrain_map.is_attrition_tile`.
  - Ruler profile (`profile_tags`): injected `=== CURRENT RULER PROFILE ===` at the top of turn, diplomacy, player-chat, court-reply, strategic-review, and imperial prompts, controlled together with official faction lore by the launcher `include_faction_lore` checkbox (`briefing.py`, `planner.py`, `imperial.py`, `run_turn.py`, `watch_turns.py`, `campaign_data/launcher/app.py`).
  - Confirmed Attila Lua `FACTION_SCRIPT_INTERFACE` exposes only `imperium_level` (not 1..N strength rank), so `_compute_power_ranks` remains.
  - Added the 4 `"Ostaje za diskusiju"` items (`build_options`, `_prioritize_build_options`, `STRATEGIC_PLAN_INTERVAL`, `_busy_slot_ttl`) to `TODO.txt`.
- **Independent read-only code-review audit & fixes:** Spawned a read-only reviewer subagent against every row of `pravila-smart-ai-s-biljeskama.html`; caught and fixed 8 genuine issues (`include_leader_profile=False` stripping `leader_cqi` from `disband_army` protection, `repair_options` missing budget/retry filtering & wrong `cost` key in follow-up delta, `imperial.py` `rally_opportunities` `cqis` vs `cqi_a`/`cqi_b` mismatch, `turns_in_enemy_regions` still emitted, 0-army `upkeep_pressure` guard, `enemy_1turn_threat` open-field wall-bonus leak, stale `z` / hard `home_raid` prompt lines, and test fixture fixes).
- **Offline verification:** `python -m unittest discover -s tests -v` -> **233/233 OK** (no C++/Lua files changed in this pass; live in-game verification pending next campaign run).


### 2026-11-27 — Topological campaign theater graph & concrete operational directives for periodic Grand Strategy Review (`topology.py`, `planner.py`, `memory.py`, `imperial.py`, `run_turn.py`, `watch_turns.py`, `launcher/app.py`)
- **Implemented changes (offline code + unit tests; live in-game verification pending next Attila run):**
  - Added `ai_agent/faction_ai/topology.py` (`build_campaign_topology`) rendering a compact tree-branch topological map (`├──(...)──>`, `└──(...)──>`) of owned regions (`[UNDER SIEGE!]`, `[CRISIS / THREATENED]`, `[FRONTIER:WAR]`, `[FRONTIER]`, `[INTERIOR]`, `[SAFE INTERIOR]`, compacting internal `Own links:` per city into one line and folding excess quiet interior cities on large empires into `[QUIET INTERIOR xN]`), adjacent foreign settlements, coastal port-to-port sea crossings (`sea X tiles / ~Y turns`), walkable A* land march distances & mountain/river detours (`land X tiles / ~Y turns, detour`) when `TerrainMap` is loaded, own-army mutual support tags (`[GROUPED <=6 tiles ...]`, `[1-turn support: ...]`, `[ISOLATED: ...]`, `[EMBARKED AT SEA]`), expeditionary/besieging field forces, and active war theater depth (`deeper:...`) while strictly respecting Fog-of-War (`nearby_armies` / `nearby_regions` only; zero unspotted army or garrison leaks and zero player-identity markers).
  - Added peacetime & flank opportunity intel (`EXPANSION & NEIGHBOR VULNERABILITY` in `topology.py`) ranking reachable non-allied neighbors into `[VULNERABLE OPENING]`, `[BORDER CANDIDATE]`, `[FRIENDLY PARTNER]`, `[COALITION RISK]`, and `[TREATY-BOUND (break_treaty needed first)]` using foreign war distractions (`at_war_with`), coalition/overlord protection, attitude tiers, unwalled/soft border garrisons, spotted border stacks, and static deeper settlement links.
  - Upgraded the Grand Strategy Review output schema (`build_strategic_plan_prompt`, `extract_strategic_plan` in `planner.py`, `record_strategic_plan` in `memory.py`) from abstract prose essays to concrete ID-grounded operational fields: `army_directives` (`cqi`, `role`, `target_region_key`, `link_with_cqis`, `plan`), `diplomacy_moves` (`target_faction_key`, `intent` including `prepare_war` stage-before-striking vs `declare_war`, `plan`), and `region_focus` (`region_key`, `priority`, `plan`), plus automatic dead/merged-CQI pruning in `build_turn_prompt`/`build_emperor_prompt`, local theater scoping in `imperial.build_governor_prompt`, and GUI memory display in `campaign_data/launcher/app.py`.
  - Removed duplicate region/army JSON bloat from `STRATEGIC CAMPAIGN OVERVIEW` (`omit_topology_duplicates=True` in `build_strategic_summary` when topology is present, compacting `notable_factions` into 1-line entries and omitting `our_faction.regions`/`our_faction.armies` duplicates while preserving `army_value`, `upkeep`, `LOW_HP`, and `1t_threat` inline in `topology.py`).
  - Optimized cold incoming-diplomacy (`build_diplomacy_response_prompt`) and cold diplomatic-chat (`build_player_chat_prompt`, `build_court_reply_prompt`) prompts in `planner.py` & `briefing.py`: switched `indent=2` JSON to compact single-line JSON, gated `HOMELESS SURVIVAL & HOME-SEAT PRIDE` conditionally (`_needs_homeless_or_homeland_guard`) while keeping the permanent settlement-transfer rule, stripped build-slot/writer-ack memory noise (`locked_slots`, `last_order_results`), enriched `proposer_standing` (`power_rank`, `at_war_with`, `allied_with`, `vassals`, `vassal_of`, `border_regions`, `spotted_armies`), aligned AI-to-AI `build_court_reply_prompt` (cold & warm) with strict `attitude` tone calibration, and scoped cold chat military detail to `counterpart` + mentioned factions + up to 2 closest active war fronts (measured on 31-region ERE: cold diplomacy `13,062 -> 7,778` chars, cold player chat `14,354 -> ~8.9 KB`; WRE cold chat `11,126 -> ~8.3 KB`).
  - Independent read-only review pass: accepted and fixed 5 concrete findings (including up to 2 closest active war fronts in cold chat, preserving `power_rank`/`net_income`/`rebel_army_present` in `compact_chat_briefing`, keeping `army_value`/`upkeep`/`1t_threat` & expeditionary `region_key` in `topology.py`, scoping Governor `army_directives` strictly to `local_cqis` in `imperial.py`, and preserving `query_treaty`/`world_vassals` + `terrain_map` across `handle_pending_player_chat` refreshes in `watch_turns.py`); skipped out-of-scope pre-existing architecture rewrites.
- **Offline verification:** `python -m unittest discover -s tests -v` -> **238/238 OK** (live in-game verification pending next campaign run).


### 2026-11-28 — Main Turn Prompt ASCII Map Redesign (`STRATEGIC THEATER` + `1:1 TACTICAL PATCH`) & Live 3-Way ABC Benchmark (`terrain_map.py`, `config.py`, `imperial.py`, `run_turn.py`, `campaign_data/map_abc_test/`)
- **Standard production map redesign (`ai_agent/faction_ai/terrain_map.py`, `ai_agent/faction_ai/config.py`):**
  - **Map 1 (`STRATEGIC THEATER`):** Replaced terrain-cluttered (`#`/`F`/`!`) overview cells with clean land (`.`), sea (`~`), and sea-strait crossings (`B`) plus entity symbols (`S`/`1..9`, `E`, `A`, `N`, `H`, `X`, `c`); expanded max overview grid up to `56x20..24` with balanced cell aspect ratio and cropped non-own outliers `>85` tiles from owned cities/armies so distant vision does not squish active fronts; replaced the single `[:8]`-truncated `Theater markers:` line with separate `Theater armies:` (`cqi`, unit count, `@(x,y)`) and `Theater cities:` (`region_key`, `@(x,y)`) lines while preserving co-located city + army labels on identical `(x, y)` tiles.
  - **Map 2 (`1:1 TACTICAL PATCH`):** Enlarged tactical window budget up to `58x38` (`half_w=18, half_h=11`), added core+comfort merging so nearby armies on the same front share one unified `1:1` coordinate frame instead of emitting overlapping patches, framed nearby hostile cities/armies and threatened own cities within `<=26` tiles inside the patch, and skipped standalone `1:1` patches when local terrain is not actionable (exhausted `can_move=False` `DEFAULT`/`MARCH` non-besieging stacks and calm garrisoned armies `>38` tiles from enemies). Added `config.TERRAIN_MAP_MODE = "standard"`.
- **Independent read-only bug review & fixes (`terrain_map.py`, `imperial.py`, `run_turn.py`):**
  - Fixed 6 real edge cases found by independent review: restricted overview `B` markers to sea-touching strait bridges (`_touches_sea_tile`) so inland river bridges do not print orphan `B`s on `.` land; clamped candidate core/comfort/target boxes to `[0, width-1]` / `[0, height-1]` before merging so map-edge factions do not waste padding budget out-of-bounds; fixed overview trailing-cell ruler midpoints; marked `"rebel"` factions/owners as hostile (`X`/`E`) even without `declare_war`; propagated `climate_phase_index` and `needs_map` gating into `imperial.build_governor_briefing`; and split dense `TACTICAL PATCH` `Markers:` into separate army (`[:12]`) and city (`[:12]`) budgets while keeping `_entity_overlays` return-tuple backward compatibility (`labels_out`).
- **Offline verification:** `python -m unittest discover -s tests -v` -> **239/239 OK** (including `test_clean_theater_map_and_smart_merged_tactical_patch`).
- **Live in-game 3-turn ABC comparison (`campaign_data/map_abc_test/`, MK 1212 AD, `mk_fact_bulgaria` on disposable `AI_TEST_MAP_ABC.save` copied fresh per run from `AI_TEST.save`, `agy` / `gemini-4-hydrogen-low` / `low`, `STRATEGIC_PLAN_INTERVAL=0`):**
  - **Variant A (`new_standard` — new production maps):** Avg prompt `34,906 B` (map block `4,116 / 5,948 / 4,741 B`), `47.31s` total LLM (`60.08s` held), `19` valid / `2` rejected orders, `0` `stuck_move`. Seeing the full Balkan theater cities + armies on Turn 1 and a unified `(1=Boril + 2=Strez)` `1:1` tactical patch on Turn 2, `Boril` (`cqi:235`, `15u`) marched `~70+` tiles west/south via Sredets and Scopie (`(504,407) -> (463,409) -> (443,395) -> (439,383)`) to link up cleanly within `7` tiles of `Strez` (`cqi:239`, `8u` at `(433,390)`) above `Thessalonica`, finishing Turn 4 with **both stacks intact at `100%` HP (`23` combined front-line units)** plus gold-mine & civic upgrades and Serbia/Epirus diplomacy.
  - **Variant B (`old_legacy` — old `44x14` `#/F/!/~` overview + `[:8]` marker cap + unmerged `35x17` patches):** Avg prompt `32,188 B` (map block `3,385 / 3,386 / 3,317 B`), `42.56s` total LLM (`50.69s` held), `18` valid / `3` rejected orders, `0` `stuck_move`. Stalled in Tarnovo on Turn 1, dropped **all city labels** off `Theater markers:` on Turn 3 behind 8 army labels, failed to link `Boril` with `Strez`, and marched `Boril` solo to `(445,375)` outside `Thessalonica`, where **`Boril`'s entire 15-unit army (`cqi:235`) was destroyed during Turn 3->4 AI resolution**.
  - **Variant C (`simple_hints` — compact A* `waypoint_xy`/`stage_xy` text hints, no Step-1 ASCII grid):** Avg prompt `30,539 B` (map block `1,207 / 1,440 / 1,198 B`, `-74%` map chars), fastest LLM time (`37.98s` total LLM / `52.31s` held), `18` valid / `3` rejected orders, `0` `stuck_move`. Pre-computed A* waypoints avoided mountains cleanly, but without 2D macro/merged spatial context `Boril` tunneled solo toward heavily defended `Philippopolis` and stalled at `(490,407)` (`14` tiles total progress across 3 turns) after combining recruitment `MUSTER` with movement attempts.
  - **Conclusion:** Kept **Variant A (`new_standard`)** as the production standard in `terrain_map.py`. Verified `Attila.exe` terminated, disposable `AI_TEST_MAP_ABC.save` removed, and `auto_save.save` / `Quick Save.save` restored byte-identical.
- **Main Turn / Imperial prompt & stance-validator cleanup (`planner.py`, `imperial.py`, `executor.py`):**
  - Made `homeless_survival_crisis` survival rule conditional (`has_homeless_survival_crisis`) across `build_turn_prompt`, `build_governor_prompt`, and `build_emperor_prompt` so settled and horde factions never see dead 0-region survival instructions.
  - Corrected `Stances:` wording from `` `MUSTER` works anywhere `` to `` `MUSTER` works in owned/allied territory (in settlement or open field) `` and added matching `set_stance: MUSTER` validation in `executor.py` (rejecting `MUSTER` inside foreign non-allied regions or while besieging, pointing to `SET_CAMP`).
  - De-biased `Diplomacy & attitude (att)` in `_order_schema_text` so `att` informs treaty acceptance likelihood and hostility risk alongside strategic opportunity, military balance, and flank security rather than forcing blind attitude-driven war/refusal choices.
  - Made `home_raid` role-header mentions conditional in `imperial.py` (`build_governor_prompt` & `build_emperor_prompt`) and clarified `Unstable / threatened cities` (`rebellion_risk` vs `threatened`).
  - **Offline verification:** `python -m unittest discover -s tests -v` -> **240/240 OK**.
- **Universal need-aware & chain-diverse `build_options` ranking (`briefing.py`, `imperial.py`):**
  - Added `classify_building_category` and `rank_and_diversify_build_options` in `ai_agent/faction_ai/briefing.py`, shared by both `_build_region_slots_and_options` (probed & offline fallback paths) and `imperial._prioritize_build_options` / `build_hybrid_briefing`.
  - Replaced pure alphabetical `building_key` slicing and ascending-cost calm tie-breaking with: (1) urgent regional need priority (`sanitation < squalor` -> sanitation #1, `public_order <= -10` / `rebellion_risk` -> PO/religion, `has_food_shortage` -> food/fishing, distinguishing wealth `bazaar`/`estate` branches from PO `prison`/`madrasa` inside multi-branch `civic` chains), (2) 1-per-slot upgrade deduplication + reserved empty-slot quota so branching upgrades never starve empty slots to `0` options, (3) mod-agnostic `(category, chain)` round-robin so even unknown custom mod chains diversify 1-per-chain, and (4) value-ordered calm investment ranking (primary settlement -> port/resource -> economy/food -> military, higher-tier before cheap filler, plus 1-per-province round-robin in `top_interior_upgrades`).
  - **Offline verification:** `python -m unittest discover -s tests -v` -> **241/241 OK**.
- **`recent_events` de-noising & `char_cqi` faction enrichment (`briefing.py`):**
  - Added `PositiveDiplomaticEvent` and `NegativeDiplomaticEvent` to `_NOISE_EVENTS`, filtered out character-only events (`char_cqi` without `faction`/`region`) belonging to distant/irrelevant factions, resolved `char_cqi -> faction` and `battle.contested_region -> region` on nearby relevant events, stripped empty `"str": ""` and `"char_type"` fields, and deduplicated twin attacker/defender `CharacterCompletedBattle` records so real nearby war/peace/siege events are never pushed out of `recent_events[-10:]`.
  - **Offline verification:** `python -m unittest discover -s tests -v` -> **241/241 OK**.
- **`★ Legend of Total War` universal personality preset (`archetype_legend_of_total_war.txt`, `launcher/app.py`, `launcher/profiles.py`):**
  - Created `ai_agent/faction_ai/prompts/archetype_legend_of_total_war.txt` (~960 B, zero duplicated engine rules) and registered it in `PERSONALITIES`, `RANDOM_PROMPT_POOL`, and `PROTECTED_PROMPTS` so it appears as `★ Legend of Total War` in the Launcher (`tests.test_launcher` -> `32/32 OK`).

## 28 November 2026 — Legend of Total War, Vanilla and MK 1212 AD

- Verified the Attila installation and the active 13-pack MK 1212 AD load order before launch. Vanilla uses an empty mod list, a disposable copy of `AI_VANILLA_AKSUM.save`, and Aksum as a peaceful observer. The Vanilla setup probe wrote an exact T1 checkpoint, reloaded it live, then restored the protected file hashes.
- Vanilla watches Western Rome, the Franks, the Saxons, and the Vandals. The four factions use `archetype_legend_of_total_war.txt` with periodic Strategist reviews, imperial scaling in automatic mode, and faction and ruler descriptions disabled. Trial artifacts are in `campaign_data/legend40_20261128_vanilla`.
- The opening block (T1–T6) used GPT-6.2 Sol. At the user's request, the run preserved its trajectory and switched to GPT-6 Luna at medium effort from the exact T6 save and AI memory sidecars. The live turn reports show Luna from T6 onward. The first five checkpoints through T26 verified 100 faction turns in total. The runner restored and hash-verified the three protected files during the T6 model switch. The installation-dependent offline dry-run test passed when rerun with the original MK 1212 mod list restored.
- Vanilla reached the exact T41 endpoint after 40 end turns and eight reviewed blocks, with 153 faction-turn reports and zero turn-handler errors. The Vandals ceased to appear in the live roster from T34. The final checkpoint was released, Attila exited cleanly, and the three original files and the source save matched the backup manifest.
- The MK 1212 AD probe used a disposable copy of the existing T9 Sicily save. The game readback confirmed Sicily as the local observer and England, Scotland, France, and Flanders as active AI factions. The campaign wrote and reloaded the exact T9 checkpoint and the probe restored the original files. The measured run starts at T9 and targets T49. All four opening factions used GPT-6 Luna medium for faction actions and Strategist reviews in the first block.
- The first MK 1212 block reached the exact T14 checkpoint with 20 reports. The audit flagged one French force still showing spent movement immediately after a stance change. The next campaign snapshot recorded that force 14 tiles away and T13 showed full available movement, so this was retained as a timing observation. The game closed cleanly and restored the manifest files.
- At T14 the same campaign reloaded with its saved memories. France and Scotland returned to native AI, England stayed on GPT-6 Luna medium, Flanders switched to Gemini 4 Hydrogen low, and Venice and Nicaea entered model control on Gemini 3.8 Flash low. All four assignments are visible in the T14 turn reports. The opening block and post-switch roster have separate audit evidence.
- At T39 the game wrote and verified the correct save, but Windows denied the final staging-directory rename for the AI sidecars. The game closed and restored the protected files. All six staged memory files matched the live-run memory directory by SHA-256, and the audit verified five consecutive player-turn transitions and 20 model turns from the saved snapshots and logs. The MK runner now retries transient Windows rename failures for five seconds. The run resumed at T39 with the same save and sidecars and later wrote full T44 and T49 checkpoints.
- MK 1212 AD reached the exact T49 endpoint after 40 end turns and eight reviewed blocks. The six factions controlled across its two rosters produced 156 faction-turn reports with zero turn-handler errors. Sicily's T46 snapshot briefly showed a war with its separatist faction. The observer peace routine resolved it before the next end turn, and the same five settlements remained in Sicily's hands. The final gate was released after inspection. Attila exited cleanly and the original mod list, both rolling saves, both trial source saves, and the temporarily qualified state writer all matched their recorded hashes.
- At Vanilla T41 the Saxons held two regions, up from one, with 67,108 gold and +3,690 recurring net income. The Franks held their original Flevum with 19,377 and −879. Western Rome fell from 68 regions to nine, with 6,000 and +5,814. The Vandals established a two-region domain from a landless start, then lost it by T34. Attila accepted 220 of 230 submitted construction starts.
- At MK T49 England held Bordeaux only, down from four regions at T9, with 3,020 gold and +1,027 recurring net income. Venice grew from two to three regions under the revised roster and held Rhodes, Candia, and Venice with 2,298 and +722. Nicaea fell from four regions to one, retook Constantinopolis from Trebizond, and finished with two, 11,325 gold, and +3,475. Flanders took Rouen, then Brabant gained both Rouen and Tournai between T44 and T45. The snapshots do not identify the transfer mechanism. Attila accepted 66 of 77 submitted construction starts.
- The briefings repeatedly showed Vanilla Council Emperor siege summaries without the explicit garrison-attrition flag. Venice made repeated assault attempts against Smyrna after taking Rhodes, and the game still showed Smyrna as Nicaean at T49. The experiment did not change combat, diplomacy, economy, or model-planning mechanics.
- The full offline suite passed all 241 tests after Attila closed and the original mod list was restored. The final file check found no parked originals or reserved saves in the live save directory.

- **Mechanical fixes from the two 40-turn audits (offline code and tests only; not yet verified in-game):**
  - Unembarked land armies ordering `attack_settlement` or `attack_army` across sea water are now rejected with a coastal water tile to embark from. Targets show `|EMBARK_FIRST@x,y`. Attack receipts containing `queued=true` are recorded as `dispatched_queued` rather than success. Repeated unconfirmed attempts on one target increment `stalled_attempts`. The siege follow-up distance cutoff moved from 25 to 32 tiles.
  - Armies in `SET_CAMP`, `MUSTER`, `RAIDING` or `AMBUSH` show `can_restore_move_via_default`. `set_stance DEFAULT` is processed before moves and attacks, so a move or attack in the same order list is accepted even when the briefing shows 0% movement. The rejection message now says to issue `set_stance DEFAULT` first.
  - The briefing emits `redevelop_for_military_hint` for settled factions with at least 6,000 gold, no recruit options and no military build options. It suggests dismantling a non-primary secondary slot. After a successful dismantle, step 2 refreshes that region's build options and retries construction on the same turn.
  - The Council Emperor prompt now keeps `siege_attrition_risk`, `garrison_avg_strength_pct`, `garrison_men`, `siege`, `rebel_army_present` and `rebellion_risk`.
  - Existing tests were updated for the new `set_stance` ordering. The independent review subagent hit a quota limit and did not run, so no independent review was done.
- Follow-up verification of the mechanical fixes passed all four targeted offline regression tests. I also ran the current validator on archived MK 1212 snapshots using the cached terrain for the recorded mod load order. Four logged Venice assault orders from Rhodes to Smyrna (T23, T34, T38 and T48) were rejected with a coastal embarkation waypoint. The original attack receipts showed queued dispatches, and Jacopo was still in Rhodes in those snapshots.
- Revalidation of England's archived T9 orders accepted each of the three French expedition movements when preceded by DEFAULT. The T10 and T11 attacks from France toward Britain still required embarkation after DEFAULT. The current military redevelopment hint did not appear when rebuilding the Saxon briefing from the archived T23, T30, T35 and T41 snapshots without live engine build and recruitment probes. These checks verified validator behavior offline. No replay or engine-side execution was performed.

## 28 November 2026 — Manual Trier campaign review at start of Turn 30

- Verified a fresh player-turn snapshot at T30 in the manually advanced MK 1212 AD Trier campaign on Very Hard. The watcher records cover T1–T29 for England and Kiev and T6–T29 for Venice, for 82 faction turns. Venice's earlier memory entries belonged to a previous session using the same launcher profile. The manual run retains bridge receipts and bounded faction histories. It does not retain a full prompt and decision log for every turn.
- England held five British settlements with 10,447 gold and a 13-unit field army. It lost Bordeaux, lost the T18 assault on Caernarvon, defeated Llywelyn in the field on T21, and lost William's army by T23. Latest observed recurring net income was +6,366 at T29. Venice lost its capital to Verona and held Candia and Rhodes with 12,663 gold, 15 field units, and +2,609 recurring net at T29. Its capture of Rhodes was visible in a later T22 snapshot and remained unconfirmed in the immediate combat record for the T21 assault. Kiev held one region with 2,696 gold, a 20-unit army, and −41 recurring net at T29.
- Reproduced the Halych embarkation warning using the recorded MK 1212 terrain and Kiev's T29 coordinates. The briefing and executor use broad water classification in their route checks and recommend (512, 529), which the cache classifies as non-passable light forest with no sea flag. This establishes a bad embarkation hint. Engine movement along a complete inland route to Halych was not tested.
- Found repeated hold-plus-recruit plans that spent the army's order slot before recruitment. England's T25 and T27–T29 records contain eight such rejected recruits. Unqualified planner summaries still claimed rejected actions were completed. In the retained run receipts, 45 of 51 construction orders started and all 24 recruitment orders that reached the writer queued successfully. England's T23 dismantle reported the building still present. The attempted barracks also failed. These receipts do not establish the engine-side prerequisites for individual construction rejections.
- Five targeted regressions passed. No game orders, code, or campaign settings were changed for the review. A matched Luna medium and Sol medium comparison remains unmeasured.

## 28 November 2026 — Manual Trier campaign fixes before restart

- Unified the briefing and executor sea-crossing checks. They now require an open-sea or coastal tile and use reachable shore tiles for embarkation hints. In the recorded MK terrain cache, Kiev's route to Halych no longer yields an embarkation hint. Rhodes to Smyrna still yields the sea waypoint (522, 293). Engine reachability of the Halych route is unverified.
- Made hold a fallback when the same army submits a valid recruit. A hold followed by two legal recruits now produces two recruit orders. The existing cap, budget checks, and muster requirements still apply.
- Separated validation rejections, writer dispatches, and observed results from model-authored turn notes. An unverified dismantle does not free a virtual build slot. Recent attack orders are reconciled against later regional ownership and identifiable battle events. The archived Venice faction checkpoints reproduce a T21 Rhodes order whose ownership first appears at T23. The replay of that ownership observation resolves the target while retaining an unconfirmed battle result.
- Split staged friendly reinforcement estimates from rally potential. An attack that names required support must have friendly armies in the reported target neighborhood and matching movement domain before validation. The planner also sees guidance to vary stalled approaches and drops offensive strategic directives aimed at already-owned regions.
- With the launcher attached at a fresh Turn 1, prior profile memory and chat move into a dated campaign archive, including memory for factions enrolled later. A same-campaign midgame resume retains the active memory. Same-player midgame attachments still rely on the selected profile because the existing state export has no save lineage identifier.
- No live replay was run during these fixes.
- Verification with Attila closed: all 249 tests passed in the full suite. The targeted regression and archived checkpoint replay also passed for the final two-turn combat reconciliation window. The terrain checks used the recorded MK cache.

- Added GPT-6 Sol low, medium, and high to the desktop launcher model picker. Verified option mappings and Sol medium profile resolution offline.
- Updated the launcher options to use the explicit GPT-6.2 Sol model identifier. Verified the medium picker mapping and profile resolution offline.

## 28 November 2026 — Sol run peacetime movement probe

- Corrected the quick movement probe to convert Attila's movement spent percentage to movement remaining before applying its 25 percent threshold. Missing movement data falls back to a full state refresh for a stationary army.
- All six turn-runner tests passed. A replay with bridge writes mocked detected Portugal's stationary army in all six retained T6–T11 inspection receipts. The live game was open, so no live order or full-suite run was attempted.

## 29 November 2026 — Recruitment cap and port attack validation

- Raised the standard recruitment limit to three orders per army per turn. The turn runner accounts for recruits already accepted by the writer when validating follow-up orders. Eligibility, funds, army size, stance and the engine queue still apply.
- The validator rejects fleet attacks against settlements with no reported port. Port briefings show a separate solo fleet estimate against the reported naval garrison or the land garrison used as a fallback. Missing defender strength leaves the fleet ratio unknown. Land and transport odds keep their existing calculation.
- The guarded offline suite passed all 250 tests. Added coverage within the existing tests for the third recruit, fourth-order rejection, follow-up cap, fleet versus inland rejection, land and fleet orders to a port, and naval defender estimates. The Lua naval-target fixture passed. No live port attack was issued.

## 29 November 2026 — Movement coordinate log

- Executed faction turns now append move requests to a `.movement.jsonl` log alongside each faction's memory. Each entry records turn, planning step, starting position and movement state, the coordinates requested by the planner, any validation rejection and the prepared writer coordinates, queue flags and receipt IDs. The entry is written before submission so failed or interrupted dispatches leave an audit trail. A prepared command does not establish arrival.
- The guarded offline suite passed all 250 tests. The turn-loop test traced a requested destination to the writer waypoints and retained a rejected duplicate. The dry-run test verified that preview mode creates no movement log. No live game orders were issued.

## 29 November 2026 — Siege decisions and sally estimates

- The tactical rules allow maintaining an active siege to wait for attrition or surrender when the besieger can withstand a sally and enemy relief. Assault remains an option when the game permits it and the odds are already favorable. Nearby settlement briefings preserve reported siege timers, including zero turns until attrition.
- Active land sieges with an identifiable besieger now show estimated field odds from the city's perspective. The estimate uses visible armies in the city, the besieger, and nearby same-faction support candidates. A second ratio shows the effect of the known static garrison roster if it joins. City walls affect the assault estimate.
- All 251 unit tests passed with Attila closed. Fixtures covered both sides of the sally estimate, missing garrison roster data, timer preservation, and maintenance after an assault becomes available. An offline replay preserved the timers from 13 archived siege probes. No live siege or sally was issued.

## 29 November 2026 — Strategic memory review

- The Strategist records a primary objective and its dependencies. The runner checks the objective before planning and after a same-turn refresh. A confirmed ownership change, unavailable required army, or contradicted war requirement can retire the active strategy and request a replacement. An out-of-sight foreign settlement stays unresolved.
- Background strategy proposals retain the turn and ownership information used to prepare them. The runner tests the proposal against the current briefing before saving it. The Strategist can also request retirement of the tactical notes it reviewed. A newer tactical update takes precedence. Retired notes and objectives remain in private memory history.
- The tactical prompt gives the field commander authority to adapt to current conditions and rewrite operational goals. The full 253-test suite passed with live bridge writes, live refreshes, and external Strategist calls blocked. The tests covered ownership changes, rejection of a late plan based on the old owner, and protection of newer tactical notes. No live campaign turn was run.

## 29 November 2026 — Verified trade options and turn timing

- The faction briefing now offers trade only after the existing native negotiation probe reports an available, unblocked trade action for that exact pair. The probe reads a temporary negotiation and sends no offer. Existing negotiations, missing responses, and responses from a different turn context supply no trade option. The validator applies the same list and speculative plans are reconsidered when the list changes.
- The launcher records timed phases in each profile's `turn-timing.jsonl`. Records include the turn, faction, worker's game-process identity, phase duration and offset, and the step number where applicable. They distinguish native-turn preparation, state reads, trade probes, briefing and prompt construction, model calls, validation, command publication and receipt waits, movement and Muster waits, popup handling, release, and memory writes. Background Strategist calls have separate records. Timing spans can nest. Incomplete held turns leave a timing record.
- A read-only replay of the matching terrain cache reproduced the blocked Hungarian T10 and T16 destinations. The audit also found that Python sometimes sends only the first two A* waypoints to the game. Native movement readback showed Pál's successful T10 reroute spent all available movement in about seven tiles. David's T30 endpoint was an intermediate waypoint and its remaining movement is unknown. No movement behavior or Legend preset was changed.
- Verification in an isolated workspace passed all 255 tests with unmocked external Strategist calls blocked. The trade parser also matched the saved native negotiation receipt format. No live turn, bridge update, or in-game eligibility probe was run.

## 29 November 2026 — Movement recovery and city entry

- The planner can request owned settlement entry by region key. A land army aiming at its own city's exact coordinates also registers as an entry attempt. Nearby armies use the existing writer join_garrison action. More distant armies approach by coordinates. Entry is recorded only when the readback confirms the army is inside the target settlement.
- The movement validator selects an alternate for a known blocked land destination when the terrain cache supplies a path. For an observed failed land move with movement remaining, the held-turn runner may try one alternate. If the alternate still fails, the same-turn follow-up receives the observed position and remaining movement when a planning step is available. Terrain-based alternates are estimates, and the game readback supplies the outcome.
- Movement JSONL now records the requested and dispatched destination, actual position, city entry, and movement percentages before and after each observed attempt. A stance change that obscures movement use leaves the used figure unknown. The reader and writer expose remaining movement and static terrain. The current bridge has no verified per-army reachable-area query.
- Replayed the two blocked Pál destinations from sol_test2 against the matching cached terrain. The terrain-only search selected passable alternatives (408, 505) and (404, 518). Attila did not execute these alternatives during verification.
- The isolated suite passed all 258 tests with unmocked Strategist calls blocked. The four targeted movement tests also passed on the final source. They covered city-order translation, blocked terrain, one retry with same-turn feedback, and movement-point readback. No live game, save, existing memory, or installed bridge files were changed.

## 29 November 2026 — Prewar assault and relief estimates

- The tactical and strategic briefings now show hypothetical assault and relief estimates for visible nearby factions when considering a new war. The estimates assume the attacker can reach the target. They cover the target's potential defensive partners. A cached war declaration is reconsidered if the updated briefing changes the target's tactical picture.
- Kept the 30-tile straight-line cutoff used by the existing one-turn relief estimate. The nearest visible force of at least six units beyond 30 tiles, within the scouting radius, appears as a separate warning with unknown arrival time. A Sol test receipt showed a Hungarian army spend its movement covering about 37 tiles on T9. Pál spent his movement covering about seven tiles on T10.
- Replaying the saved T31 snapshot for Hungary showed 2.33x estimated assault strength at neutral Wroclaw against its nine-unit garrison, with Albrecht's 20-unit army flagged 35.8 tiles away. This replay describes T31 only.
- All 258 tests passed in the isolated workspace. Coverage included the changed tactical and strategic output, fog-of-war, defensive allies, and stale speculative war plans. No live turn or bridge update was run.

## 29 November 2026 — Codex and agy clients run without coding context

- Every Codex process (`app-server` session, `exec`, `exec resume`) and every agy process now starts in an empty temporary folder that is deleted on close. A Codex session keeps one folder for its whole life, so `exec resume` runs where the thread began. The Claude Code client already did this.
- Codex (codex-cli 0.171.0-alpha.13.2): `thread/start` now passes `cwd` and `baseInstructions` (a short game instruction instead of the Codex coding prompt), and keeps the read-only sandbox with approvals off. Each run adds per-run `-c` overrides: web search, the user's `notify` program, permission, environment and skills instructions are switched off; tool features (shell, unified exec, plugins, apps, browser and computer use, image tools, goals, hooks, memories, multi-agent v1, code-mode host and others) are switched off when `codex features list` names them; and MCP servers defined in `~/.codex/config.toml` are disabled by name. `codex exec` also gets `--sandbox read-only` and `-c instructions=...`. Nothing is written to the user's config.
- Measured with the quota-free `codex debug prompt-input` for gpt-6-luna, the model-visible prompt fell from about 69,000 to about 22,000 characters. Before the Codex quota ran out, a live app-server probe of the same change on gpt-6-luna with "Reply with only OK" reported 14,592 input tokens before and 5,424 after, with replies taking about 2.8 s in both cases. The gpt-6 models still receive the `exec`/`wait` JavaScript tools, `request_user_input` and the multi-agent collaboration tools from the model catalog, and no config key tried removed them. With the shell tool off and the read-only sandbox, these tools have no file or command access.
- agy 1.5.20 gets `--disable-slash-commands` and `--sandbox` when `agy --help` lists them. agy has no flag or `--settings` key that removes tools or replaces its system prompt. Its init event still lists 60 tools. The empty folder stops it from reading project files.
- The unit suite went from 273 passing tests before the change to 281 after. Quota-free checks: `TurnSession.prestart()` and `close()` for codex (initialize and `thread/start` included) and agy, each in an empty folder that was removed afterwards; `python -m ai_agent.model_catalog` listed 10 Codex and 27 agy models. Live Codex and agy prompts were skipped because the quota was used up. The Claude live smoke test could not run: no standalone `claude` CLI is installed on PATH, and the copy bundled with the desktop app reports "Not logged in".

## 30 November 2026 — Leaner Claude and Codex calls

- Claude Code 2.1.332: the client now also passes `--setting-sources ""`, `--safe-mode`, `--disable-slash-commands` and `--permission-prompts none` when `claude --help` lists them, and sets `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` and `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` unless the user already set them. `--bare` is not used because it ignores the subscription login. The subscription login still worked. On haiku, "Reply with only OK" used 689 input tokens before and 656 after. Each call took about 1.3 s instead of 2.2 s; the non-essential-traffic switch accounts for both differences. The remaining ~650 tokens could not be removed with any listed flag.
- Claude prompt caching works within a session: in a three-step `ClaudeSession` with a ~15,500-token first message, steps 2 and 3 read 15,102 and 15,518 tokens from the cache and added 441 and 82 newly cached tokens. A one-shot call writes its prompt to the cache and never reads it back.
- Codex 0.171.0-alpha.13.2: the gpt-6 models get JavaScript code-mode tools, multi-agent tools and apply_patch from the model catalog, not from config. Each run now writes a copy of the installed catalog (`codex debug models`) with only `tool_mode`, `multi_agent_version`, `apply_patch_tool_type` and the experimental tool list removed into its temp folder, and points `model_catalog_json` at it. The model-visible prompt measured with `codex debug prompt-input` fell from 22,323 to 2,713 characters, leaving the game instruction, the collaboration-mode note and `request_user_input`. A live gpt-6-luna app-server call used 536 input tokens, down from 5,424, and replied "OK" in 2.6 s. A `codex exec` call also replied "OK". `model/list` on the same server still returned the same 10 models. `project_doc_max_bytes=0`, `collaboration_mode_instructions=""`, `features.multi_agent_v2=false` and `include_apply_patch_tool=false` made no difference.
- agy 1.5.20 is unchanged and was not prompted because it had no quota. A custom agent file in the temp workspace (`.agents/agents/tw_game.md`, started with `--agent tw_game`) is accepted, and its frontmatter `tools` must be a list. The init event still lists 60 tools, so its effect on tools and the system prompt needs a live test before it is used.
- Game prompts already use compact JSON, and same-turn follow-ups send only the step delta. Nothing was changed there.
- The unit suite had 281 passing tests before and 285 after.

## 30 November 2026 — Launcher turn audit

- The launcher writes `turn-audit.jsonl` under `campaign_data/launcher/sessions/<profile>/`. It records the active faction assignments and personality files, submitted tactical prompts, parsed plans, validator decisions, writer publication attempts and receipts, observed state, and follow-up triggers. The audit contains local campaign and court text. Use `watch_id` and `hold_command_id` to match it to `turn-timing.jsonl`. Both logs move into the dated campaign archive when the profile starts a new campaign.
- The audit preserves force and commander IDs, positions, unit counts, movement spent, settlement entry flags, and game events available at each existing state read. A force missing from the next snapshot is flagged without assigning a cause. The reader source now keeps a 256-event window for battle, loss, siege, ownership, and war events. The launcher deduplicates that window and reports gaps. Old readers still supply relevant events from the general rolling window.
- Timing spans now retain probe command IDs, scheduled phases, errors and receipt context. Speculative attempts record whether the plan was reused, replanned or discarded and why, with call duration when available. The audit uses the existing game reads and model calls.
- The guarded offline suite passed all 285 tests. The fixtures covered an attack receipt without a confirmed outcome, a force missing from a later snapshot, event retention after the general window rolls over, probe timeouts, and speculative reuse and replanning. No bridge installation or live campaign run was performed.

## 30 November 2026 — agy game agent and JSON-schema options

- Gemini CLI 0.71.1 was not added as a provider. Its Google sign-in for individuals is no longer supported, and the project does not use API keys. No Gemini files were created, and the suite stayed at 285 passing tests.
- Two agy switches, both off by default, were added to `config.py`. `AGY_GAME_AGENT` writes `.agents/agents/tw_game.md` into the run's temp folder and adds `--agent tw_game`. The file's frontmatter is `tools: []`, `mainAgent: true`, `subagent: false` and `model: inherit`, and its body is the short game prompt. `AGY_JSON_SCHEMA` adds `--json-schema {"type":"object"}` and uses `structured_output` only when it is non-empty. Each flag is passed only if `agy --help` lists it. agy's result `usage` is now kept in `AgySession.last_usage`, and `TurnSession.last_usage` exposes it. Tactical model-call timing spans record it as `usage`.
- Live A/B on agy 1.5.20 with `claude-sonnet-5-5-low`, "Reply with only OK": with the switch off, 7,238 input and 8,581 cache-read tokens in 4.1 s. With `AGY_GAME_AGENT` on, 2,809 input and 521 cache-read tokens in 3.6 s, with the correct reply and a clean end of turn. A two-step `TurnSession` with the game agent kept its context: step 2 returned the remembered number 41 in 1.3 s. A raw run without the client measured 7,232 + 8,581 against 3,326 + 0. `agy agents` prints nothing even when the agent file is present, but the stream-json init event reports `"agent":"tw_game"`.
- `AGY_JSON_SCHEMA` is harmful on this version. `structured_output` came back as `{}`, agy took 2 turns (4 together with the game agent, repeating the answer), and token use rose to 7,692 input plus 24,237 cache-read tokens. The fallback text parsing still produced the right plan. It stays off.
- To repeat the A/B test, run from the project folder: `python -c "from ai_agent.faction_ai import config; from ai_agent.agy_agent import client as a; [print(on, a.send_message('Reply with only OK', model='claude-sonnet-5-5-low'), a.last_usage) for on in (False, True) if not setattr(config, 'AGY_GAME_AGENT', on)]"`
- The unit suite went from 285 passing tests to 291.
- Later on 30 November 2026, `AGY_GAME_AGENT` was switched on by default at the user's request, based on the Claude-model A/B above (~15,800 to ~3,300 tokens of context). agy's Gemini models have not been tested with it. Tests for both settings remain, and the suite has 292 passing tests.

## 30 November 2026 — Movement and trade checks during AI turns

- Movement inspection and outgoing trade eligibility now explicitly request immediate writer execution. The earlier requests inherited `FactionTurnStart` and timed out while the watcher held the current turn. Both readers check the turn and active faction in the receipt before using its data.
- Failed and incomplete trade checks show `unknown` or `partial` eligibility in the briefing and timing. The validator still requires a verified partner for new trade. An already-open negotiation, a mismatched turn or faction, and missing action data supply no verified option.
- All 292 guarded offline tests passed. The updated fixtures checked immediate command scheduling, rejection of stale readback, a blocked move followed by one alternate, and one allowed and one blocked trade pair through validation. No live campaign replay was run. Actual trade eligibility with the native diplomacy lock active and post-fix held time remain unmeasured.

## 1 December 2026 — Optional turn preparation and named movement goals

- Launcher Advanced settings offer `current`, `building_shortlist`, and `split_turn`. Existing profiles resolve to `current`. The separate **City and army movement goals** setting is off in existing profiles.
- In `split_turn`, a watched faction's hold gives later watched factions a chance to prepare with a short model call. A late draft is discarded and its elapsed time and reported usage are recorded separately. Without a ready peer draft, the faction uses the local shortlist. A ready draft can supply up to two free offers for trade, non-aggression, or mutual military access. The writer must advertise the held-turn guard, and the runner validates each offer against current state before dispatching it. War, peace, alliances, payments, and diplomacy with watched or human factions go through live planning. Construction suggestions are rechecked against current options. The live planner chooses spending, repairs, and demolition.
- Named land movement can enter an owned settlement, rally with another army, or stage near a settlement. A nearby city uses the existing native entry command. Distant targets use checked land waypoints, and a march can carry across turns. After a confirmed waypoint with movement left, one extra leg can run that turn. A nominated supporter already in range keeps its position and units. The planning prompt retains reinforcement, siege, and attrition cues, and the movement log records goal and order details alongside observed coordinates and remaining movement.
- All 306 guarded offline Python and Lua tests passed. Coverage included ready and late peer drafts, held actor validation on both sides of the bridge, duplicate suppression, eligible and blocked trade, army rendezvous, onward movement with AP, attrition waypoints, and reinforcement staging. The bridge in the game and the saves were left untouched. Install the updated bridge from Advanced before running a same-checkpoint A/B. Compare held time in `turn-timing.jsonl`, preparation outcomes and reported model usage in `turn-audit.jsonl`, and movement evidence in the faction's `.movement.jsonl`. Live speed, route choice, and battle outcomes still need campaign verification.

## 1 December 2026 — Live test of directed movement with a manual (Claude) planner

Setup: disposable copy of `stress30_v2/checkpoints/turn_026.save` loaded as `AI_CLAUDE_MOVE_TEST.save` (MK 1212, England player, Hungary watched). Bridge Lua refreshed first (installed copies were older than the repo; DLL hash already matched). Harness `campaign_data/claude_movement_live/run_live.py` replaces `TurnSession` with a file-based manual session; validator, writer, readback and watcher are the real ones. `directed_movement=True`, `turn_planning="current"`, `parallel_fanout=False`, `imperial_mode="full"`, Strategist off, real providers blocked. Prompts/plans/logs are in that folder (`prompts/001-008.txt`, `plans/`, `logs/harness.jsonl`).

| Case | Result | Evidence |
| --- | --- | --- |
| Near entry into own city (András 4 tiles from Pécs, Mátyás 2 tiles from Veszprém), T26 | Passed | prompt 002: `entered_settlement`, `in_settlement: true`, writer `join_garrison` ok |
| Distant goal with no land route (Pál to Pécs), T26 | Rejected by validator ("no known land route with safe waypoints") | prompt 002; offline A* shows river/ridge between x≈412-430 |
| Same-turn march to a reachable tile (Pál, 34 tiles), T26 | Passed | state T27: Pál at (431,460) |
| Long goal over several turns (Mátyás Veszprém → Belgrade, 63 tiles), T27-T30 | Passed so far | legs (371,439) → (386,433) → (403,426) → (422,437); goal kept in `_movement_goals` and shown as `ongoing_marches` |
| Goal resumed with an empty plan, T28 | Passed | Pál entered Gyulafehérvár (`in_settlement: true`) without any new order |
| Raw coordinate order vs named goal (András) | Inconclusive | order dispatched to (378,464); the commander was replaced afterwards (cause not established) |
| rally_with, support_cqis, ZoC/blocked alternates, attack paths, older-checkpoint reload, `directed_movement=False` run | Not tested | |

Issue found: `run_turn.py` lines 1946-1949 treat `settlement_not_entered` as a stuck move even when the army has 0 movement left; the follow-up then labels the army `move_blocked: true` (line 2021) and spends an extra planning step (seen in prompts 004 and 008).

Cleanup: `auto_save.save` was overwritten by the game and restored from backup (SHA-256 verified), `Quick Save.save` and `used_mods.txt` unchanged. `AI_CLAUDE_MOVE_TEST.save` and Attila were left in place.

- **1 Dec 2026 fix (offline-tested only):** `_assess_step_and_build_delta` in `run_turn.py` no longer treats `settlement_not_entered` as `stuck_move` when `movement_left_pct` is 0; unknown or positive movement still counts. New test `test_out_of_movement_short_of_city_is_not_a_stuck_move` fails on the old code and passes now. The other 42 failures of the full suite in the Linux sandbox are identical before and after the change. Not yet re-run live.

## 1 December 2026 — Directed movement live test, second round (manual planner + real LLM)

Harness `campaign_data/directed_movement_live/run_live.py` (single Windows Python process, `launch_continue` + background `watch_turns` + `end_turn`, serialized writes, observer peace; no `.bat`, no Computer Use). Isolation: `turn_planning="current"`, `parallel_fanout=False`, `imperial_mode="full"`, Strategist off, `max_steps=5`. Phase 1 replaced only `TurnSession` with a file-based manual adapter (plans written from the prompt and follow-ups only); Phase 2 used real `agy` / `gemini-4-hydrogen-low` / `low`. Pre-flight: 307 offline tests OK; bridge Lua reinstalled.

Runs (all from `stress30_v2/checkpoints/turn_026.save`, SHA-256 `d38f638f…f630`, unless noted): A directed on T26–T28 (Hungary+Bulgaria, manual); B continuation from A's T29 autosave copy, which loaded as T28 (reload test); C directed off T26 (A/B); D real LLM T26–T28; E directed on T26–T27 (hold/SET_CAMP).

| Scenario | Result | Evidence (run, turn) |
| --- | --- | --- |
| 0 AP short of city, no false `stuck_move` | Passed | A/C T26 András (401,501), `settlement_not_entered`, no trigger |
| Goal resumes without new order; near entry next turn | Passed | A T27 András `in_settlement: true`; Mátyás resumed 3 turns (Belgrade entry not reached) |
| Premature attack with out-of-range `support_cqis` rejected | Passed | A, B, C, D |
| `rally_with` → `support_staged` | Passed (trigger) | B T28 |
| `stage_near_settlement` near enemy Philippopolis | Engine refused staging tiles at full AP | A T27–28, B T28, D T26–28 |
| Real battle / capture | Passed | B T28 and D T28: Philippopolis captured, owner confirmed by `state_reader` T29 |
| Blocked move with AP > 0 → alternate → `stuck_move` + patch | Passed (mechanics); `suggested_waypoint` repeats failed tile | A T27–28 |
| `SET_CAMP` survives tick; DEFAULT restores AP; join | Passed | E T26–27 |
| `hold` / replacement clears stored goal | Passed | E T27, B T28 |
| Reload older checkpoint, no phantom march | Passed | B T28 (memory rolled back to `last_turn 27`, T28-created goal gone) |
| A/B classic vs directed (Hungary) | Same engine endpoint when accepted; directed rejected 2/3 reachable targets | A vs C T26 |
| A/B Bulgaria | Invalid: native CAI state differed before planning (treasury 4642 vs 3517) | A vs C T26 |
| Sea embark/disembark, besieged-target branch | Not tested | |
| Real LLM | Used `enter_settlement` and `stage_near_settlement` correctly; never `rally_with` | D |

Main issues (not fixed, report only): directed goals hard-reject when the terrain cache A* has no path although the engine walks it (diagonal river gaps, `executor.py:1291-1295`, `terrain_map.py:1403`); winter exposure filter rejects `enter_settlement`/staging (`terrain_map.py:85-88`); uninformative rejection text; `suggested_waypoint` repeats the failed tile (`run_turn.py:3478-3486`); `support_staged` after a rally measures from the lead army; every completed scripted `move_to` reads 100% AP spent, so same-turn `next_goal_leg` never fired live.

Cleanup: Attila closed; `auto_save.save` (`35ee3ee2…147f`), `Quick Save.save` (`897cc4f9…f028`) and `used_mods.txt` (`ee1587c8…83e8`) restored and SHA-256 verified after every run; `AI_TEST_DIRECTED_MOVE.save` deleted after every run. The leftover `AI_CLAUDE_MOVE_TEST.save` from the first round was not deleted (deletion was blocked by the tool's permission guard).

- **1 Dec 2026 fixes after the second live round (offline-tested only, not yet replayed live):**
  - `executor.py`: a directed goal whose cached A* finds no path now goes to the engine as the raw destination, like a coordinate move, instead of being rejected. It is still rejected if the destination is not walkable land. `enter_settlement` may cross winter/attrition tiles; other directed goals over such tiles get a reason that names the terrain.
  - `directed_movement.py`: staging accepts a tile with no cached path. The rejection now says whether winter/attrition terrain or blocked/occupied tiles were the cause.
  - `run_turn.py`: `suggested_waypoint` never repeats a tile already dispatched or attempted for that army; it falls back to `nearby_land_move`.
  - `planner.py`: the SUPPORT STAGED tag says support counts only within 6 tiles of the attack target, not of the rally lead.
  - `terrain_map.py`: `route_move_waypoints` drops a first corner closer than 4 tiles.
  - Replayed offline against the real terrain cache with run A's T26 prompt: András → Esztergom and Pál → Pecs are now accepted (raw targets; the classic arm showed the engine reaches them); Mátyás's first waypoint from (371,439) is now (386,433) instead of (372,437). 3 new tests; full suite 310 OK. The `suggested_waypoint` change has no dedicated unit test.
  - Not changed: the 100%-spent AP reading after scripted `move_to` and the engine refusing staging tiles near Philippopolis (causes unknown).

## 1 December 2026 — Live probes: action points after scripted moves and staging near a hostile city

Probe mode in `campaign_data/directed_movement_live/run_live.py` (`--mode probe`, `probe_moves.py`) sends raw bridge `move_to` / `attack` / `inspect` during a held AI turn (no LLM, no validator), polling the readback for 6 s after each order. All from `stress30_v2/checkpoints/turn_026.save`; protected files restored and SHA-256 verified after every run. Runs F–I and K (probes), J (pipeline check of the fixes).

- **AP reading is unreliable after a move (F, G).** Pál read 0% spent after a 7-tile hop and 100% spent after 12 tiles, yet walked 36.7 tiles in 7 hops before the engine stopped him. Grigor read 100% spent after 11.3 tiles and walked 3.6 more. Mátyás's single 37.5-tile march could not add 3 tiles on open land, so the budget is about 37 tiles and the reading only becomes correct once it is truly spent. Moves are instant (target reached by the first 0.3 s poll).
- **Hostile city ring (F, G, J, K).** `move_to` is refused within about 7.1 tiles of Latin-held Philippopolis (5.1, 5, 3 and 7.07 refused; 7.28, 7.3 and 7.62 reached), and moving back out works.
- **Reinforcement (G, H, I, K).** A supporter 10 tiles from the city, 3 from the attacker's start, did not join (strength unchanged). Two `attack` orders in one batch did not combine: the first captured the city and the second only walked. A supporter 7.3 tiles (I) or 7.62 tiles (K) from the city did join: strength 100 → 91.7% without moving, while the weaker attacker took the city.
- **Fixes made (offline 312 tests OK, live check J):** hostile-city staging uses a 7.28–7.62 tile ring; settlement attacks accept `support_cqis` out to 7.62 tiles (`config.SETTLEMENT_SUPPORT_RADIUS`); the support rejection states the distance and the limit; `support_staged` for hostile staging lets any army within a turn's reach be the attacker; readback marks `movement_left_unreliable` when an army moved and reads 0, which lets the city-entry retry and the march continuation try once; prompt rules explain the ring and that attacks do not combine. In J, András's named goal to Esztergom was accepted and he entered the city in the same turn (0 AP flagged unreliable → `join_garrison` retry succeeded; before the fix it took two turns), and Grigor's `stage_near_settlement` reached (466,388), 7.62 tiles from Philippopolis.
- **Limits:** the ring and the join radius were measured on one walled city (Philippopolis) in MK 1212. A support attack with `support_cqis` through the full validator has not yet been run live (the staging and the engine join were each verified separately). Separately, the existing test `test_faction_ai ... player_live_chat_session_lifecycle` spawns the real `codex` CLI during the offline suite (it fails harmlessly with an unsupported model).
- **Correction (same day):** `movement_left_unreliable` is internal only. The follow-up whitelist never showed it to the model, and the refreshed briefing still marks such an army `can_move: false`, so a model-issued second move would be rejected. Removed the prompt sentence that mentioned it. The `support_staged` path now uses the same filtered `movement_outcomes` (`_prompt_movement_outcomes` in `run_turn.py`). Suite 312 OK.

## 1 December 2026 — More cities, exact movement API, and onward moves (runs L–P)

All from `stress30_v2/checkpoints/turn_026.save`; protected files restored and SHA-256 verified after every run.

- **No exact movement getter exists (L).** New read-only bridge action `probe_character_api` (Lua `SUPPORTED_ACTIONS` + `write.py`) listed 78 character and 20 military-force interface methods; the only movement ones are `action_points_remaining_percent` and `action_points_per_turn`. Polled after each of 8 hops, the percent read 0 after Pál left his city (7 tiles) and 100 after every later hop while he walked 25 more tiles. It acts as a "moved this turn" flag.
- **Ring at more cities (M).** Eblana (castle_1): 9.06 tiles reached, 8.06 refused, back-out moved. Neapolis, Abarshahr and Genua: refused at about 9 tiles, but confounded (Milan field armies 6–8 tiles from the Sicilian army; Genua's army ran out of AP 4.5 tiles short; Ilkhanate army 922 could not move at all with untouched AP). So the closest reachable distance varies from 7.28 (Philippopolis) to 9+.
- **Siege join (N): not established.** Wales' 56% army attacked Eblana and was destroyed. Seljuk 748's attack stopped 9.2 tiles from Nicomedia; 1117's attack then fought a battle that 748 joined, and both lost most units. No siege formed, so "second army joins an existing siege" remains untested.
- **Changes:** adaptive staging (`directed_movement.outer_staging_retry`: a refused hostile staging tile with movement left steps 1.2–3 tiles outward once; unit-tested, not exercised live because Wales' Eblana staging was refused for winter terrain first); distance-based movement estimate (`run_turn._record_walked` / `_apply_movement_estimates`, `movement_estimated`, ~86 points per tile, at least 20% left; a refused move by such an army counts as exhausted, not stuck); the follow-up lock lets an army that reached its committed tile and can still move make an onward move unless an attack was committed that turn; prompt rules state that the ring varies and support is confirmed only within 7.6 tiles. Suite 314 OK.
- **Live pipeline checks (O, P).** Grigor moved 14.2 tiles, the follow-up showed `movement_remaining_pct 61`, `movement_estimated: true` and the ESTIMATED MOVEMENT note, and his `attack_settlement` passed validation and captured Philippopolis (old code would have rejected it for 0 AP). Pál's second hop in a follow-up step (472,461 → 482,465) was accepted and arrived (it had been blocked as "already committed" in O before the lock change).
- Docs: `docs/agents/HOW_TO_RUN_LIVE_TESTS.md` gained the targeted runner, probe mode and a pitfalls list; `docs/agents/architecture.md` AP semantics updated.

## 1 December 2026 — Live A/B/C benchmark of `turn_planning` (`current` / `building_shortlist` / `split_turn`)

- **Setup & pre-flight:** Extended `campaign_data/directed_movement_live/run_live.py` with `--turn-planning`, `--parallel-fanout`, `--timeout`, `--expected-player`, `--runs-dir`, and launcher-compatible `turn-audit.jsonl` / `turn-timing.jsonl` / `result.json` logging (single Windows Python process, silent background Attila, serialized writes, no `.bat`, no Computer Use, no `run_legend40.py` monkey-patching). Offline suite `314/314` OK; bridge Lua reinstalled (`--lua-only --with-state-reader` so `early_diplomacy_held_guard` is active). All three CLIs verified live (`codex` / `gpt-6.2-sol` / `medium`, `claude` / `sonnet` / `medium`, `agy` / `gemini-4-hydrogen-low` / `low` with `AGY_GAME_AGENT=True`).
- **Checkpoint & roster:** Identical disposable copy of `campaign_data/turn_planning_abc/source/turn_024.save` (SHA-256 `f1b61340…9fb7c`, loads as Turn 24, observer `mk_fact_sicily`) with identical fresh starting memory, `directed_movement=True`, `parallel_fanout=True`, `imperial_mode="full"` (`IMPERIAL_SCALING_ENABLED=False`), `max_steps=3`, `timeout=240.0`, Strategist off, `auto_diplomacy="decline"`, `auto_dilemma="last"`, `auto_battle="autoresolve"`. Watched 3 rich multi-region factions spaced in turn order: `mk_fact_castile` (1st, 3 regions, 13,619 gold), `mk_fact_venice` (2nd, 3 regions, 10,277 gold), `mk_fact_denmark` (3rd, 6 regions, 19,689 gold). Earlier `turn_planning_abc` `sol_A`/`sol_B` Nicaea timeouts were diagnosed as intermittent `codex app-server` tail stalls (`155–240+s` seen on England and Flanders too, while Nicaea's T24 prompt completed in `20.3s+12.0s` standalone; Smyrna was also besieged with 0 `build_options`, and cross-watched `propose_deal` triggered 240s RPC waits).
- **Smoke tests (1 turn, `split_turn`) + full matrix (3 turns × 3 variants × 3 models = 81 faction turns, `runs_v2/`):** Zero errors and zero timeouts across all 90 faction turns (3 smoke + 9 full runs). Turn 24 starting state (treasury, CAI spent=0, all armies/positions/AP) was **100% identical across all 9 runs and all 3 factions**, so all factions were directly comparable.
- **Per-run timings (3 End Turns, T24→T27, `wall_s` sum / `held_s` sum / calls live+bg):**
  - **Sol (`gpt-6.2-sol` / `medium`):** A (`current`) `625.1s` wall / `351.3s` held / `26` calls (`20+6`); B (`building_shortlist`) `645.9s` wall / `375.9s` held / `25` (`19+6`); C (`split_turn`) `586.4s` wall / `429.0s` held / `27` (`21+6`). (`sol_C` wall time was lower only because native AI/non-held turns took `157.3s` vs `273.7s`/`270.0s` in A/B; AI held time was `+22.1%` slower in C.)
  - **Sonnet (`claude` / `sonnet` / `medium`):** A `317.7s` wall / `148.1s` held / `21` (`15+6`); B `272.8s` wall / `131.1s` held / `20` (`14+6`); C `332.0s` wall / `166.0s` held / `19` (`13+6`).
  - **Hydrogen (`agy` / `gemini-4-hydrogen-low` / `low`):** A `302.5s` wall / `156.2s` held / `19` (`13+6`, `live` session tokens `327,112` incl. `225,244` cache-read); B `329.9s` wall / `164.8s` held / `21` (`15+6`, `401,455` incl. `334,660` cache-read); C `500.6s` wall (`297.9s` non-held) / `202.7s` held / `19` (`13+6`, `live 249,842 + bg 38,345 = 288,187`). (`codex` and `claude` did not expose token `usage`.)
- **Prompt size (identical Turn 24 full initial prompt):** `building_shortlist` (B) trimmed Castile `-1,699 B` (`-4.8%`), Venice `-1,128 B` (`-2.7%`), and Denmark `-2,819 B` (`-6.9%`). In C (`split_turn`), injected `recommended_reason` + `early_diplomacy` text gave back part or all of the shortlist savings (Venice `+111 B` on Sol, `-597 B` Sonnet, `-567 B` Hydrogen; Denmark `-1,180 B` to `-1,951 B`).
- **Speculative Step 1 (A/B) vs `split_turn` (C):**
  - Across all 18 eligible peer turns in C, **`18/18` (`100%`) finished `split_ready`** (`hold_verified=True`, `0` late/failed/stale, `0` wasted prep calls). Building recommendations matched live options `40/53` times (`75.5%`) and were adopted `18/53` times (`34.0%`).
  - In A and B, old speculative Step 1 produced `2/6` hits (`exact_hit` / `validated_hit`) on Sonnet and `1/6` `validated_hit` on Sol and Hydrogen, plus warm-session `warm_replan` deltas on the remaining turns — which kept A/B held times faster than C across all three models (C runs a cold live Step-1 prompt instead of reusing a warm speculative session).
- **Concrete bugs & findings uncovered live:**
  1. **`split_turn.py:49` schema omission breaks `early_diplomacy` for Sonnet and Hydrogen:** The prep prompt asks for `propose_deal objects with target_faction_key, actions, optional offer_gold and demand_gold` without naming `"type": "propose_deal"`, while `choose_early_deals` (`split_turn.py:120`) skips orders where `order.get("type") != "propose_deal"`. Result: **0/29** Sonnet and **0/26** Hydrogen prep orders survived filtering. Only Sol emitted `"type": "propose_deal"` (`12/18` orders); of those, `7` failed validation (`can_trade=false` because the prep prompt carries `can_trade` before live trade probing), `4` were deferred, and **only 1** (`sol_C` T24 Denmark → `mk_fact_greaterpoland` NAP, `expected_held_turn=24`, receipt verified) was dispatched live and rejected by the AI (`0` early treaties accepted across all 18 peer turns).
  2. **`building_shortlist` hid useful Turn 24 builds:** On Turn 24, shortlist hid Santiago `port_trade_2` (built by `hydrogen_A`), Toledo `agriculture_cattle_2` (`sonnet_A`), Candia `port_fish_2` (`sonnet_A`), and Stralsund `civic_major_market_1` (`sonnet_A` and `hydrogen_A`). Ground-truth T27 snapshots confirmed completed builds in Toledo/León (Castile) and Graz capture by `sol_C` Venice.
  3. **`warm_replan` bypasses `building_shortlist`:** In `sol_B` T24 Venice, the speculative prompt hid `military_siege_1` (`building_shortlist`), but the `warm_replan` delta restored the unshortlisted build options (`has_military_siege_1=True`), and Sol built it.
- **Verdict:** Keep **`current`** as default for Sol and Hydrogen; **`building_shortlist`** was marginally faster on Sonnet (`-11.5%` held, `-14.1%` wall, `0` rejections) at the cost of hiding valid economic options; **`split_turn`** is not recommended in its current form for any of the three models until `split_turn.py` fixes the `"type": "propose_deal"` contract, live trade-eligibility visibility in prep, and the cold-session held-time penalty (`+12%` to `+30%` slower held time vs `current`).
- **2 Dec 2026 follow-up (offline-tested only, `current` stays default):**
  - Reworked opt-in `split_turn` ([split_turn.py](../../ai_agent/faction_ai/split_turn.py), [planner.py](../../ai_agent/faction_ai/planner.py), [run_turn.py](../../ai_agent/faction_ai/run_turn.py)) to match the intended strict split for future use: prep prompt now explicitly specifies `"type":"propose_deal"` and `can_trade: true`, `choose_early_deals` accepts omitted `type` and skips explicit `can_trade=false` trade deals, and when prep is ready the live tactical prompt uses `build_tactical_split_briefing` (only matched recommended `build_options` + `repair_options`/`slots` for repair/dismantle; `notable_factions` filtered to war/nearby/active-court/early-deal targets; `propose_deal`/`diplomacy_policy` rules omitted in favor of war/peace/break_treaty). Offline prompt replay on T24 non-map briefings shrank Venice `22,335 → 17,253 B` (`-22.8%`) and Denmark `27,154 → 19,594 B` (`-27.8%`).
  - Improved `current` speculative Step-1 hit rate without weakening safety ([run_turn.py](../../ai_agent/faction_ai/run_turn.py), [watch_turns.py](../../ai_agent/faction_ai/watch_turns.py)): added `_project_speculative_turn_start_ap` (projects deterministic `DEFAULT` non-besieging AP reset to `can_move=True` / `100%` before `FactionTurnStart` while keeping strict live `can_move` validation), lowered neutral-army proximity invalidation radius in `_enemy_tactical_snapshot` from `45` to `22` tiles (war enemies and prospective war targets unchanged), removed default `treasury_drift >= 400` rejection (unaffordable orders still invalidate via live `order_validation_changed`), and applied `shortlist_buildings` on `warm_replan` when `building_shortlist` is active.
  - Added fast `policy_only` Named Pipe handling for free routine native-AI offers (`trade_agreement`, `non_aggression_pact`, `military_access` with no `payments`) in [state_writer.cpp](../../state_writer/native/state_writer.cpp) + [watch_turns.py](../../ai_agent/faction_ai/watch_turns.py): evaluates `diplomacy_policy` in `< 1 ms` with zero LLM calls, blocks auto-accept against planned war targets (`_extract_planned_war_targets` from `strategic_plan`, `last_orders`, and `policy.war_targets`), blocks NAP/access auto-accept when `attitude < 0`, and falls through to `PushCapturedOffer` whenever undecided. Rebuilt x86 `state_writer.dll` (`182,272 B`, SHA-256 `d6aec2ba…e2427`) and installed via `state_writer/install.py --install --with-state-reader`. Offline suite: **`318/318` OK** (`57.1s`, pending live in-game verification).
- **Cleanup verified:** `Attila.exe` closed; `auto_save.save` (`35ee3ee2…147f`), `Quick Save.save` (`897cc4f9…f028`), and `used_mods.txt` (`ee1587c8…83e8`) restored and SHA-256 verified; disposable saves deleted. Full artifacts in `campaign_data/turn_planning_abc/runs_v2/` and `campaign_data/turn_planning_abc/analyze_runs_v2.py`.

## 2 December 2026 — Launcher audit `sol_test2` T1–T4, cached-route detour fix, poll-timing probe

- **Audit (read-only, launcher profile `sol_test2`, England `codex`/`gpt-6.1-terra`, Hungary `claude`/`sonnet`, Portugal `agy`/`gemini-4-hydrogen-low`, `current`, `directed_movement=false`; log archived in `campaign_data/launcher/sessions/sol_test2/campaign_archive/20261202-160638-hd9h6w3t/`):** 12 holds, 0 `turn_error`/`turn_interrupted`, held 6–36 s. Speculative Step 1: 1/8 hits; misses mostly `own_army_changed:<cqi>:can_move` on armies left in MUSTER after recruiting. Validator rejected 2 orders. All 5 England `propose_deal` "errors" were genuine native-CAI declines. One engine failure: Portugal T4 `instantly_dismantle_building att_reg_gallaecia_bracara:1` → `has_building=true` (cause unknown).
- **Movement bug (reproduced offline against the real terrain cache `terrain_main_attila_b20a9eafb3.twmap`):** on Portugal T4, Afonso at (57,305) asked for (59,321). The cached A* path was 105 tiles for a 16-tile straight line, because the cache treats the Guadiana near Badajoz as impassable. Only the first corner, (105,308), was sent, and readback showed the army at (96,306) in Castilian Cordoba. The repro reproduced the logged waypoints exactly: (105,308), (79,349) and (40,328).
- **Fix (offline-tested only):**
  - `terrain_map.is_cached_route_detour`: `route_move_waypoints` returns `None` when the cached path is longer than 2× the straight line **and** at least 10 tiles longer. Every caller already treats `None` as "send the raw destination and let the engine route".
  - `terrain_map.snap_outside_hostile_ring` + `executor.validate_orders`: a field `move_army` whose destination lies within 7.28 tiles of an at-war city (from `effective_war`, so a same-turn `declare_war` counts) is moved to the nearest free ring tile (7.28–7.62, as for `stage_near_settlement`). The order is tagged `ring_snapped_from`. This is skipped when the army is already inside that ring, when it is besieging or blockading, for water destinations, for the city tile itself, and for non-war cities.
  - Directed goals with no usable cached route now check the destination tile for winter/attrition exposure.
  - On the T4 case, Afonso → (57,321) and Mendo → (62,325), both with raw dispatch. The T3 refused (58,318) → (57,316).
  - A separate "first waypoint farther than start + 4 tiles" trigger was deliberately not added: the ratio test catches the logged cases, and corners around nearby hills stay unchanged.
  - 2 new tests.
- **Bridge latency analysis (no game interaction):** across 133 single-publish dispatches from 16 audit logs, publish→receipt latency is bimodal: 35 under 0.5 s, 88 between 3 and 5 s, almost none between 1 and 3 s. The result-file mtime confirms the delay is on the Lua side (England T4 bundle written 4.02 s after publish). This pattern does not fit a uniformly slow 1 s `TimeTrigger`; the cause is still unknown.
- **Probe added (installed with `install.py --lua-only --install` while Attila was running; active only after the next campaign load):** opt-in `tick_debug` in `state_writer/scripting.lua`. When `state_writer/tick_debug.flag` exists, each timer tick, turn event and command pickup appends one line to `tick_log.txt`. `campaign_data/tick_probe/record_ticks.py` sets the flag, stamps lines with wall-clock time and analyses them, and never writes `command.json`. 1 new Lua test. Not run live yet.
- Offline suite: **321/321 OK**.
- **Poll-timing probe, live results (same day, user's launcher session `sol_test2`, passive recorder only):**
  - The 1 s `TimeTrigger` is not slow. During held AI turns (`FactionAboutToEndTurn`) it fires about every 2 ms (28,448 ticks across England's holds), so `M.poll` reads `command.json` about 500 times per second.
  - Every 4.1–5.0 s stall (20/20 in run 1, 8/8 in run 2) was the first command after a `probe_negotiation` (the trade-eligibility probe, `run_turn._probe_trade_partners`). Commands after `query_treaty`, `version` and others were picked up within 0.1 s.
  - Fine-grained marks placed the whole stall inside `is_completed_on_disk`: reading `result.json` took under 0.02 s, then `json.decode` of the ~120–128 KB probe result took 4.1–5.0 s in Attila's Lua. The same decode takes 8 ms in lupa Lua 5.1. The probe itself took 0.13 s, including its encode.
  - Fix: `is_completed_on_disk` now decodes a result file only if it contains the command id (a plain `find`). Offline suite: 321/321 OK. Lua installed. Live confirmation pending.
  - The probe also explains the brief diplomacy-screen flash on every LLM faction turn: it opens and closes a temporary native negotiation with each of ~75 factions. It found 0 available trade partners in all 35 probes of these sessions and in all `turn_planning_abc/runs_v2` runs. Usefulness still open.
- **Live verification and a regression found on the way (same day, disposable `AI_TEST.save`, `run_live.py --mode llm`, agy `gemini-4-hydrogen-low`, Portugal/Hungary/France, `directed=on`):**
  - The `is_completed_on_disk` decode skip crashed Attila while the campaign was loading. Every launch after it was installed (17:21–17:39, including the user's launcher attach at 17:26) logged 22 `find_single_uicomponent ... is not a ui component` errors from the first `version` command's UI snapshot, reported `turn_number` as a function, then exited with 0xC0000005. Bisect: the 16:58 Lua (without the skip) loaded cleanly (0 errors, a turn completed); adding only the skip crashed again. Event timing was identical in good and bad runs (`version` ran 10 ms after `UICreated` in both), so the mechanism is not understood. Gating commands until `FirstTickAfterWorldCreated` did not help (still crashed). **The skip and the gate were reverted.** `state_writer/scripting.lua` is the 16:58 version plus the probe unlock below.
  - Replacement fix, Python only: after the trade probe, `write.compact_last_result` replaces the ~128 KB `result.json` with a small stub. The full receipt stays in `results/<id>.json`, which `wait_for_result` reads first.
  - Trade probe unlock: `probe_negotiation` now opens `trade agreement` for the probed pair with `force_diplomacy` and relocks it afterwards, as `propose_deal` does. Before, the watcher's native-diplomacy lock made every action read as blocked (`b1`), so the probe could never find a partner.
  - Trade probe cache: `run_turn._cached_trade_probe` reuses a `checked` result for up to `config.TRADE_PROBE_INTERVAL_TURNS` (5) turns while regions, wars, trade partners and the route limit are unchanged.
  - `launch_continue.wait_for_campaign_ready` retries the `version` probe (lite snapshot, 5 s apart) while `turn_number` is not an integer.
  - Result (`campaign_data/directed_movement_live/runs/bridge_fix_verify2_20261202/`): 2 End Turns completed, 0 UI errors, no crash, protected files restored and SHA-256 verified, disposable save deleted. Writer ack waits were 0.03–0.15 s, versus 4.0–4.9 s before (France had single 1.06 s and 2.22 s waits). Held times were 13.4–27.5 s. The probe found 30 (Portugal), 31 (France) and 1 (Hungary) trade partners, versus always 0 before, with `result_compacted: true`. On turn 2, France and Hungary reused the cache (no probe, so no diplomacy flash). Portugal probed again because its wars changed after declaring war.
  - New side effect: the models now send many `trade_agreement` offers (16 over 2 turns). Native CAI declined all 16 (`ai_evaluated outcome=2`). So "available" means the action is allowed, not that the AI will accept.
  - Not changed: the ~2 ms `TimeTrigger` cadence during held AI turns (about 500 `command.json` reads per second). Throttling would need a trustworthy wall clock in Attila's Lua.
  - Offline suite: 324/324 OK.

## 2 December 2026 (evening) — Launcher audit `sol_test2` T1–T5 with all bridge fixes active (read-only, user playing)

- **Setup:** launcher restarted 17:55; England `codex`/`gpt-6.1-terra`, Hungary `claude`/`sonnet`, Portugal `agy`/`gemini-4-hydrogen-low`; `current`, `directed_movement=true`, `lock_native_diplomacy=true`.
- **Stability:** 15 holds, 0 `turn_error`/`turn_interrupted`/timeouts, 0 UI errors at load, no forces missing. Held time per turn: Portugal 13.8–18.8 s, England 18.8–46.5 s (2–3 steps), Hungary 7.6–16.7 s. Writer ack waits mostly 0.02–0.15 s (max 0.78 s).
- **Tokens (agy only):** step 1 is 13–17k input with 0 cache read every turn; follow-up steps read about 13k from cache.
- **Trade (new):** the probe found 19–30 partners for England and Portugal and 0–1 for Hungary. England signed 8 trade agreements (trading partners 7 → 15) and Hungary signed 1. Portugal had 0 of 14 accepted. In total 34 offers were declined by native CAI.
- **Regressions caused by the probe fix, found in this audit and fixed (offline only, 325/325 OK, need a launcher restart):**
  - Speculative Step 1 had 0/10 hits: 8 misses were `trade_options_changed` (2 were `own_army_changed:<cqi>`, i.e. MUSTER/recruitment). The speculative briefing had no probe result, while the live briefing now lists partners (before both were empty). `speculative_plan_step1` now applies the same cached probe.
  - The cache only worked for Portugal. England and Hungary run through the speculative path, where `watch_turns` loads the live briefing with its own memory copy, so the cache was never saved. That copy's `_trade_probe` is now passed to `run_faction_turn` (`preloaded_memory_updates`).
  - Follow-up step refreshes re-ran the probe after every step that proposed a deal (England probed 3× in one turn). Both refresh calls now pass `memory`, so an unchanged trade situation reuses the cache.
- **Other findings:**
  - `stage_near_settlement` was rejected 5× because the target city belonged to a faction the army's owner was not at war with (Wales, Cumans). The old text ("requires an owned or visible hostile settlement") made Hungary store a wrong lesson about visibility. It now names the owner and suggests `move_army` (offline-tested).
  - `instantly_dismantle_building` failed again (Lisbon slot 2, `has_building=true` right after the call). Across all logs: 1 success, 4 failures. Cause unknown (possibly buildings the engine will not demolish). Not changed.
  - Portugal repeated the previous campaign's solo T2 assault on Badajoz and lost again; it then stored a sensible lesson and pulled back to Evora. Portugal's treasury jumped from 1,943 to 7,772 between T4 and T5, as in the previous campaign (1,365 → 7,751); the source is not visible in the logs.
  - England again marched Eustace back toward Lincoln on T2 (`settlement_not_entered`) before resuming the march on Wales.
  - No ring snaps or detour fallbacks were triggered. All moves arrived or moved as dispatched.
- **Why England was slow against Wales (from its own `thought_summary` / `plan_notes`, T1–T5):**
  - On T2, France declared war on England, so England shifted to Bordeaux (paid-peace offers, a raised army, recruitment).
  - The armies sheltered from winter: Eustace used SET_CAMP, and William was sent back to Lincoln to shelter and recruit, ended with `settlement_not_entered`, and lost a turn.
  - Every turn England repeated "declare war only once support is confirmed… neither army is within the six-tile support range".
  - Cause: the prompt contradicted itself. The general reinforcement rule (`planner.py`) and the `SUPPORT STAGED` tag said supporters count within 6 tiles of the target. `DIRECTED_MOVEMENT_RULES` and the validator (`SETTLEMENT_SUPPORT_RADIUS` 7.62) knew that the game refuses field moves within ~7.3 tiles of a hostile city. The briefing's `grp=` odds also counted city support only within 6 tiles, so a correctly staged army at 7.3–7.6 tiles never improved the odds.
  - Separately, `stage_near_settlement` only accepted cities of factions already at war, so pre-war staging (England → Caernarvon, Hungary → Suceava) was rejected. England fell back to a coordinate move at 8.1 tiles, just outside the join radius.
- **Fixes (offline-tested, 325/325 OK, need a launcher restart):**
  - Both prompt texts now give 7.3–7.6 tiles for city targets.
  - `briefing.py` odds use `SETTLEMENT_SUPPORT_RADIUS` for city targets.
  - `directed_movement._region_targets` includes every visible foreign city, so `stage_near_settlement` works before war; the ring and the outward retry are the same as for hostile cities.
  - Unknown targets still get a rejection (`_goal_target_rejection`).
- **Subagent code review of the day's changes (read-only, offline suite 325/325), then fixes (offline-tested, 325/325 OK):**
  - Confirmed: ring snap bounced an army that was already standing on the 7.28–7.62 ring when the model repeated its order inside the ring ((13,18) → (13,17) → (13,18) …). It now refuses the move ("already staged outside …; attack or hold"). An army closer than the ring is still left unchanged. The pre-snap target is also recorded in `attempted_moves`.
  - Confirmed: the speculative trade-cache lookup missed in the common case. The cache stored the raw state shape (`at_war_with: []`, `trade_route_limit_reached: false`), while the briefing omits empty lists and false values. Cache inputs are now normalised.
  - Ring snap no longer applies to directed-goal moves; a snapped tile would no longer match `staging_xy`, so the goal was dropped.
  - Removed the unreachable `stage_near_settlement` branch of `_goal_target_rejection`.
  - The readiness retry wait in `launch_continue` now checks cancel and process exit (`READY_RETRY_DELAY_S`).
  - Accepted, not changed: `next_goal_leg` sends no onward leg when the cached route is a detour. Winter/attrition exposure is checked only at the destination when the cached path is dropped. The trade cache ignores changes on the partner's side for up to 5 turns.

## 2 December 2026 (late) — Fresh launcher campaign `sol_test2` T1–T10 with all fixes (read-only audit, user playing)

- **Stability:** 30 holds, 0 errors/interruptions/timeouts. Held time per turn 1.8–37 s. Writer ack waits were at most 0.78 s.
- **Speculative Step 1:** 3/20 hits (Hungary: 2 `validated_hit`, 1 `exact_hit`), versus 0/10 in the previous campaign. `trade_options_changed` misses fell to 4 (T1, plus turns right after a re-probe). The largest remaining cause is `own_army_changed` (8: `can_move` / `unit_count` after recruiting or MUSTER).
- **Trade probe:** 11 probes in 30 holds, versus 23 probes in 15 holds before, so the diplomacy flash appears about once every 3 faction turns.
- **Tokens (agy):** step 1 is 13–18k input with no cross-turn cache; follow-up steps read 17–57k from cache.
- **Campaign:**
  - Portugal again lost a solo T2 assault on Badajoz, then captured it on T6.
  - Hungary broke its NAP with the Cumans and captured Suceava on T9, but its treasury fell to 0–245 (−843/turn) from over-recruiting; it recorded that lesson.
  - England captured nothing by T10 (war with France and Burgundy since T2).
- **Findings:**
  - Pre-war `stage_near_settlement` is now accepted as a target, but England's attempts on Caernarvon (T2, T8) were refused because every ring tile or route is winter/attrition terrain.
  - On T9 England moved Eustace by coordinates onto open sea (109,592), so the engine embarked the army. It was stuck at sea on T10 and still had not attacked Wales.
  - Portugal staged on the ring outside Granada on T8. An 18-unit army sallied out and left both stacks at ~32% strength; they retreated to Badajoz.
  - England sent 41 deal proposals in 10 turns: 4 trade agreements accepted, 32 declined. Portugal sent 19, all declined. Validator `can_trade=false` rejections worked.
  - 2 engine-rejected constructions.
  - Portugal's treasury jumped again between T4 and T5 (2,695 → 11,442); the source is not visible in the logs.
  - Portugal's force 367 "missing" on T10 was not a loss: Afonso had entered Badajoz on T9.
- **Changes after this audit (user decision; offline-tested, 326/326 OK, need a launcher restart):**
  - Winter/attrition terrain no longer blocks movement goals. `stage_near_settlement` / `rally_with` choose a dry ring tile when one exists, otherwise the nearest one, and are never refused for winter or attrition. This also applies to goal resume (`winter_attrition_risk` no longer pauses it), `next_goal_leg`, `outer_staging_retry`, and the executor's directed-goal route check.
  - A land army's `move_army` onto open sea is refused unless the order has `"embark": true`; the refusal names the nearest land tile. The embark hints for cross-sea attacks and the prompt's sea rule now include the flag. Armies already at sea are unaffected.

## 2 December 2026 (night) — 7 automated End Turns in the user's launcher campaign (T1→T8, all fixes active)

- **How:** scratch driver around `end_turn.run_end_turn(confirm_warning=True, auto_diplomacy="decline", auto_dilemma="last", auto_battle="autoresolve")` with serialized writes (`require_ack=True`), next to the user's launcher watch (`directed_movement=true`). All 7 End Turns completed, 61–95 s each.
- **Stability:** 21 holds, 0 errors/interruptions, 0 rejected orders, max writer ack 0.91 s, held time 6.9–38.7 s.
- **Speculative:** 1/14 hits (`validated_hit`). Misses: `own_army_changed` 7 (`unit_count` / `can_move` after recruitment or MUSTER), `trade_options_changed` 4 (turn 1 and turns after a re-probe), plus `war_changed` and `offers_changed` (1 each).
- **Trade probe:** 12 probes in 21 holds.
- **Campaign:**
  - Portugal staged outside Badajoz on T1 (`stage_near_settlement` before declaring war) and captured it on T2, with no repeat of the earlier solo defeat. It won a battle at Seville on T3. As Granada and Castile took cities around it, Portugal moved its staging target to Granada and then Murcia.
  - Hungary built Joachim up to 15 units, staged next to Suceava (3.16x), broke the Cuman NAP and attacked on T7 (result unconfirmed at T8). Its treasury fell to 500 and it stopped recruiting because net income was negative.
  - England never attacked Wales. Its stated priorities moved from winter shelter (T2) to a conditional French campaign at Rouen (T3), to Scottish armies near York (T5–T7), while it kept reinforcing Bordeaux.
- **Remaining issues:**
  - England sent 39 deal proposals in 7 turns; 2 were accepted (1 trade, 1 NAP). Portugal had 2/15 accepted, Hungary 1/6.
  - `instantly_dismantle_building` at Braga slot 1 failed again (the same slot failed in the first campaign).
  - Hungary's enter-Apulum order on T6 did not move the army.

## 3 December 2026 — Final Publish-Readiness Live Evaluation (Vanilla T1–T15, LotR 50T, MK 1212 AD 50T)

- **Harness & settings:** Resumable multi-world runner `campaign_data/final_eval_50/run_eval.py` (silent background `Attila.exe`, SHA-256 verified backup/restore of `auto_save.save`, `Quick Save.save`, and `used_mods.txt`, disposable saves deleted on exit). All watched factions used `archetype_legend_of_total_war.txt` with `include_faction_lore=False` (both faction lore and leader profile off), `turn_planning="current"`, `parallel_fanout=True`, `directed_movement=False`, `IMPERIAL_SCALING_ENABLED=True`, and 7–8 turn checkpoint blocks.
- **Live bugs found and fixed during testing:**
  1. `state_reader/scripting.lua` (reinstalled to all 5 campaign folders): only hooked `cm:register_first_tick_callback(...)`, causing Dawnless Days (`main_attila_map`) to time out on startup. Added idempotent `FirstTickAfterWorldCreated` + `UICreated` listeners matching `state_writer/scripting.lua`.
  2. `game_controler/end_turn/end_turn.py`: added `_is_transient_diplomacy_dropdown` (tolerates closing animation / probe-flash `diplomacy_dropdown` with hidden `offers_panel`/`faction_panel`/`subpanel_group` instead of aborting End Turn) and raised `auto_battle` animation wait (`ai_blocker_streak < 50`, `same_popup_clicks <= 40`).
- **Live bugs found and logged (not yet patched):**
  1. `ai_agent/faction_ai/watch_turns.py:3117`: in multi-faction mode, if a mid-campaign `arm_faction_hold` call times out transiently (`armed_cmd_id is None and not hold_active`), `watch_turns` exits the watcher thread instead of retrying, leaving later turns unwatched (observed once on LotR T27/28; rolled back to `turn_026.save` and replayed).
  2. `config.py:153`: `DEBUG_KEEP_BRIDGE_RESULTS = True` still has `# TODO: set False before public release`.
  3. Embarked/naval armies still attempt `enter_settlement` occasionally (16 validator rejections across Vanilla + LotR).
  4. Subscription 5-hour quotas: `claude` CLI hit its 5-hour limit on Vanilla T11 (~105 parallel Council calls for WRE) and MK 1212 T32 (~32 Sonnet + 4 Opus turns); `codex` hit its 5-hour limit on MK 1212 T28 (~220+ total Codex faction turns across Vanilla + LotR + MK 1212).
- **Live campaign results (`472` unique AI turns across 3 worlds):**
  - **Vanilla ATTILA (`AI_VANILLA_AKSUM.save`, T1–T15/20, skipped remainder per user after Claude 5h limit):** `72` unique AI turns (WRE `council` 23.0s avg hold, 94.7% valid, 68→50 regs; ERE `hybrid` 29.3s, 99.0% valid, 38→31 regs; Sassanids `full` 38.6s, 96.1% valid, 10→9 regs; Visigoths `full` 21.1s, 100% valid, settled 0→3 regs before elimination T12). End Turn avg `146.7s`.
  - **LotR / Dawnless Days (`AI_LOTR_TEST.save`, full 50 turns T1→T51):** `200` unique AI turns, `0` errors in deduplicated turns, **`1,244/1,256` valid orders (`99.04%`)**, End Turn avg `138.0s`, avg hold `16.2s–30.1s`. Mordor (`terra` med) doubled `11→22` regions (`99.7%` valid); Rohan (`terra` med) held `14→14` (`100.0%` valid, `7` speculative direct hits); Erebor (`terra` low) grew `3→5` (peaked `7`, `99.5%` valid); Gondor (`hydrogen` low) fought Mordor `19→8` (`hybrid→full`, `97.6%` valid, `1.89M/2.52M` = `74.7%` prompt-cache read tokens). Speculative: `4` exact + `5` validated hits, `163` warm replans; `[policy]` fast-path: `10` `<1ms` responses; trade-probe cache skipped `106/200` turns (`53.0%`).
  - **MK 1212 AD (`AI_TEST.save`, full 50 turns T1→T51):** `200` unique AI turns, `0` errors in deduplicated turns, **`1,822/1,848` valid orders (`98.59%`)**, End Turn avg `135.2s`, avg hold `15.8s–31.0s`. Denmark (`claude/sonnet` med T1–31, `hydrogen` T31–50) expanded `4→7` before a 9-war coalition pushed it to `3` (`13.6s–16.9s` avg hold, `97.8%` valid); Ayyubids (`terra` med T1–28, `hydrogen` T28–50) survived the Fifth Crusade `13→15` (`98.7%` valid, `30` trade partners); Nicaea (`hydrogen` low) recovered from `4→2` to recapture Cyzicus, Nicaea, and Constantinople (`4` regs, `26` trade partners, `97.2%` valid, `2.10M/2.27M` = `92.5%` prompt-cache read tokens); France (`terra` low / `opus` low / `hydrogen` low) survived 7 wars `4→2` (`100.0%` valid `502/502`). Speculative: `3` exact + `5` validated hits, `114` warm replans; `[policy]` fast-path: `22` `<1ms` responses; trade-probe cache skipped `19/200` turns (`9.5%`, frequent war/treaty churn).
- **Cleanup & offline verification:** `Attila.exe` closed, disposable saves deleted, original `auto_save.save`, `Quick Save.save`, and `used_mods.txt` restored and SHA-256 verified. Offline test suite re-run after all fixes.

## 4 December 2026 — 50-Turn Vanilla ATTILA WRE Hybrid-Mode Evaluation (`T1 → T51`)

- **Harness & settings:** Dedicated resumable runner `campaign_data/wre_hybrid_eval_50/run_eval.py` (silent background `Attila.exe`, `AI_VANILLA_AKSUM.save`, empty `used_mods.txt`, observer `att_fact_axum`, 7–9 turn checkpoint blocks). Forced Hybrid mode (`IMPERIAL_COUNCIL_ENABLED = False`, WRE pinned to `"hybrid"`, Sassanids `auto` → `"full"`). Both factions used `archetype_legend_of_total_war.txt` with `include_faction_lore=False`, `turn_planning="current"`, `parallel_fanout=True`, `directed_movement=False`.
- **Models & quota limits observed:**
  - **WRE (`att_fact_western_roman_empire`, `hybrid` all 44 LLM turns):** Official `claude` CLI `opus` / `low` for **T1–T20** (20 unique turns + 2 checkpoint replays = 22 completed WRE turns, 47 live tactical calls + 13 speculative calls + periodic `high`-thinking background strategic reviews) until `claude` hit its **5-hour subscription limit on T21** (`resets 1:40pm Europe/Zagreb`). Per user instruction, switched WRE to `codex` CLI `gpt-6.2-sol` / `medium` for **T21–T44** (24 unique turns, 0 errors).
  - **Sassanid Empire (`att_fact_sassanid_empire`, `full` all 44 LLM turns):** Official `codex` CLI `gpt-6.1-terra` / `medium` for **T1–T44** (44 unique turns, 0 errors).
  - On **T45**, `codex` hit its **5-hour usage limit** (`try again at 1:45 PM`, after ~68 combined Codex faction turns across Sassanids T1–T44 + WRE T21–T44 plus checkpoint replays). Turns **T45–T50** (6 turns) fell back cleanly via fail-safe release to native AI with zero hangs or crashes, reaching **T51**.
- **Speed (deduplicated):**
  - End Turn avg: **`96.0s`** on T1–T20 (`opus`+`terra`, min `73.2s`, max `156.9s` incl. T20 Hunnic cutscene auto-dismissal), **`121.4s`** on T21–T44 (`sol`+`terra`, min `94.0s`, max `147.0s`), **`109.9s`** across all 44 LLM turns (`101.9s` across all 50 turns including T45–T50 fail-safe turns at `43.5s` avg).
  - Held time per AI turn: WRE `opus` low (T1–T20) **`33.4s`** avg (`22.9–46.3s`); WRE `sol` med (T21–T44) **`59.8s`** avg (`36.3–87.1s`); WRE overall T1–T44 **`47.8s`**; Sassanids `terra` med (T1–T44) **`29.8s`** avg (`17.0–45.1s`).
- **Cache hits (T1–T44 deduplicated):**
  - **Speculative Step 1:** `0` direct hits (`exact_hit`/`validated_hit`), **`22` warm replans** (WRE: `10` on Opus, `12` on Sol), `8` discarded, `14` not scheduled (background strategic review in flight). Sassanids go first in turn order (`44` not scheduled). Top invalidation causes: `offers_changed` (`9`), `strategic_plan_changed` (`3`), `own_army_changed:245:unit_count` (`3`).
  - **Trade-probe cache:** Skipped live probe on **`34/88` LLM turns (`38.6%`)** — WRE skipped `6/44` turns (58 probe runs across 38 probed turns due to frequent war/treaty churn), Sassanids skipped **`28/44` turns (`63.6%`, 19 probe runs)**.
  - **`[policy]` instant diplomacy responses:** `1` (`att_fact_abarshahr -> att_fact_sassanid_empire: trade_agreement`, auto-accepted in `<1ms`).
  - **Prompt-cache token stats:** Neither `claude` nor `codex` CLIs exposed token `usage` dicts (`0` reported).
- **Order accuracy, rejections & bugs (T1–T44):**
  - `0` game-breaking bugs, `0` crashes, `0` watcher thread exits. Turn 20 scripted cutscene (`event_movie_panel`) caused a 60s `state_reader` timeout and was auto-dismissed by non-activating Escape recovery.
  - WRE: **`1,065/1,103` valid orders (`96.6%`)** — Opus low `486/497` (`97.8%`), Sol med `579/606` (`95.5%`). Top rejections: embarked army `enter_settlement` (`7`), incompatible movement/stance (`3`), max 3 recruits (`3`), out-of-range `support_cqis` (`2`).
  - Sassanids: **`433/436` valid orders (`99.3%`)** — only 3 rejections total across 44 turns.
  - Non-blocking engine rejections: `18` `rejected by Attila` build/recruit slots and `56` native-AI declined `propose_deal` lines across the full `watch.log`.
- **Campaign outcomes (`state_reader` snapshots):**
  - **WRE (`hybrid`):** `68` regions (T1) → `65` (T15) → `62` (T21) → `53` (T29 & T36) → **`50` (T44)** → **`51` (T45)** → `47` (T51 after 6 native fallback turns). Treasury `8,000 → 26,757` (T45) → `60,759` (T51); trade partners `3 → 10`; wars peaked at `11` (T21) and were managed down to `7–8`. Dramatically outperformed Imperial Council WRE from the Dec 3 run (`68 → 50` already by T15).
  - **Sassanids (`full`):** `10` regions (T1) → `8` (T15–T36 under White Hun pressure) → **`9` (T44–T51)**. Treasury `10,000 → 35,348` (T44) → `81,739` (T51); kept western Roman frontier peaceful and held off White Huns + Himyar.
- **Cleanup verified:** `Attila.exe` closed, disposable `AI_TEST_WRE_HYBRID50.save` deleted, `auto_save.save` (`c59bdd06a8`), `Quick Save.save` (`897cc4f99a`), and `used_mods.txt` (`ee1587c81a`) restored and SHA-256 verified. Per user request, final Turn 50 save copied to `%APPDATA%\The Creative Assembly\Attila\save_games\WRE_HYBRID_50_FINAL.save` for map inspection.

## 4 December 2026 — Flash-Free Native Read-Only Trade Eligibility (`TradeMgr_CanEstablishRoute`)

- **Problem:** `_probe_trade_partners` previously issued ~75 `probe_negotiation` actions per faction turn, each calling `MakeNegotiation` + `NegClose`, which flashed Attila's `diplomacy_dropdown` UI panel and wrote a ~128 KB `result.json`.
- **Reverse-engineering (`empire.retail.dll`):** Disassembled `MakeNegotiation` (`0x007A71D0`) → `Negotiation` ctor (`0x008E2C40`) → `TradeAction` ctor (`0x00BFCAC0`) → `CanTrade` (`0x00C1AB10`) → `TradeMgr_CanEstablishRoute` (`RVA 0x008346D0`, `__thiscall`, prologue `55 8B EC 83 E4 F8`, `TradeMgr` at `World + 0x1C58`). Pure read-only lookup into `TradeManager`'s precomputed route graph in both directions (`fac_a ↔ fac_b`), touching zero UI and requiring no `force_diplomacy` unlock/relock.
- **Implementation:**
  - `state_writer/native/state_writer.cpp`: extended existing pure-C++ `SehQueryAllTreaties` (`query_treaty(faction_key, "all")`) to resolve `TradeMgr` via `fac_a + 0x158 → +0x28 → +0x1C58` and append `"can_trade":[...]` for every non-war, non-trading partner where `TradeMgr_CanEstablishRoute` succeeds in both directions (buffer raised `4096 → 8192 B`). Zero changes to `state_writer/scripting.lua` (preserving its 4,864-line baseline) or `state_writer/write.py`.
  - `ai_agent/faction_ai/run_turn.py`: `_load_and_probe_briefing` now reads `can_trade` directly from the `query_treaty("all")` result already fetched in `prepare_briefing` / base probes (eliminating the separate `_probe_trade_partners` round-trip completely while keeping `_probe_trade_partners` as fallback), with **0 bytes prompt bloat**. Offline suite: **`334` tests OK**.
- **Build & Live Verification (`AI_TEST.save` disposable copy `AI_TEST_CANTRADE_VERIFY.save`, MK 1212 AD):**
  - Rebuilt x86 `state_writer.dll` (`182,784 B`, SHA-256 `f7f35193…0fc06`) and installed via `state_writer/install.py --install`.
  - Live results: `mk_fact_france` **`31/73`** (`2,724 B`, `after_turn=1`), `mk_fact_portugal` **`30/77`** (`2,607 B`), `mk_fact_hungary` **`1/73`** (`mk_fact_halych`, `1,763 B`), `mk_fact_scotland` **`0/80`** (`1,263 B`) — exact match with Dec 2 `probe_negotiation` counts (`31`, `30`, `1`), `4/4` pair parity vs `probe_negotiation`, `dip_dropdown=None` (zero UI flash), receipt size reduced `~128 KB → 1.2–2.7 KB` (`-98%`).
  - Cleanup verified: `Attila.exe` closed, disposable save deleted, `auto_save.save`, `Quick Save.save`, and `used_mods.txt` restored with `sha256_ok=True`.

## 4 December 2026 — Ollama as a fourth provider (local models, offline vs. live)

- **Implementation:** new `ai_agent/ollama_agent/client.py` (stdlib HTTP, no new dependency) wired into `config.AGENTS`, `planner._invoke_agent_text` / `TurnSession` (`ollama_session`), `model_catalog.discover_ollama`, launcher preflight (`Ollama server` + `Ollama model <name>` checks), Settings help, and `build_release.py` hidden imports.
- **Environment:** Ollama `0.35.1`, RTX 5070 12 GB. Installed: `qwen3.5:9b-q4_K_M`, `qwen3.5:2b-q4_K_M`, `gemma4:e4b-it-q4_K_M`, `qwen3-embedding:0.6b`. Discovery listed the 3 chat models and skipped the embedding model.
- **Findings that shaped the client:** Ollama loaded models with `context_length: 4096` by default, while MK1212 turn prompts measured 18.5k–52.4k chars (`mk_fact_ayyubids` 52,440 chars = 17,577 prompt tokens reported by Ollama; client estimate 17,481). `think` accepted `false` and string levels on qwen3.5 (`low` 413 vs `high` 1,388 output tokens on the same prompt); `think` unset made the 2B model think for ~80 s on a trivial question.
- **Live round-trips (outside Attila, real `state_reader/state.json`, no game commands sent):**
  - `planner.TurnSession` + `qwen3.5:9b`, thinking `low`, Ayyubids: step 1 **110.9 s** (17,577 in / 8,802 out tokens, `num_ctx` 32768), valid JSON with `orders`/`memory_update`/`diplomacy_policy`/`thought_summary`, 5 `construct_building` orders; step 2 in the same session **10.5 s** (18,066 in / 940 out).
  - `run_turn` dry run, `qwen3.5:9b`, thinking `none`, Ayyubids: model call **9.5 s** (18,009 in / 366 out); validator kept 2 orders (`set_stance`, `move_army`) and rejected 1 `move_army` for a MUSTER-stance army (expected rule).
  - `gemma4:e4b`: `none` 37.6 s including model swap, `low` 7.0 s; both valid JSON.
- **After code review (same day):** `num_ctx` is now one fixed size per model (mixed sizes made Ollama reload the model between factions/turns/strategic reviews), the token estimate uses 2.5 chars/token for headroom, prompts that cannot fit are refused before sending, `done_reason: length` is an error, prestart loads in the background, preflight matches untagged names to `:latest`, and the speculative-plan wait in `watch_turns` uses `config.provider_timeout()` (Ollama's 300 s minimum). Re-run: `TurnSession` + `qwen3.5:9b`, thinking `none`, Ayyubids: step 1 **19.7 s** including a model swap (17,579 in / 299 out, 1 `attack_settlement`), step 2 **6.1 s** (17,921 in / 543 out, 4 orders); `/api/ps` showed the model loaded at `context_length` 32768 using 6.6 GB VRAM. Offline suite: **371 tests OK**.
- **Context setting + session end:** per-profile **Ollama context** (8K–128K, default 32K → `config.OLLAMA_NUM_CTX`, renamed from `OLLAMA_MAX_CTX`). Models stay loaded through turns and pauses; `SessionWorker._cleanup_session` unloads the session's loaded Ollama models (checked via `/api/ps`, then `keep_alive: 0`). Live: `qwen3.5:2b` with the setting at 16K loaded with `context_length` 16384, and unload removed it from `/api/ps` while `qwen3.5:9b` stayed. Offline suite: **374 tests OK**.
- **Not yet tested:** a live in-game multi-turn watcher run with Ollama factions (needs the disposable-save procedure in `HOW_TO_RUN_LIVE_TESTS.md`).

## 5 December 2026 — Campaign memory slots and same-turn peace reload

- MK 1212 AD disposable saves proved that Attila's saved campaign ID survived an autosave and full process restart. Two French campaigns and an English campaign selected distinct memory slots. Reloads restored the expected memory, chat, logs, and fingerprints. An injected saved-value bridge failure on the turn-2 save selected the expected slot at a 0.98901 fingerprint score.
- With Codex `gpt-6-luna` on low, Scotland completed five turns and a turn-2 replay. All six watcher reports completed without turn errors. Rollback kept the turn-1 memory checkpoint and pruned turns 3 through 5. The initial five turns averaged 8.75 seconds held.
- The rebuilt x86 writer applied France's 6,500-gold peace offer in the correct direction. Toulouse's same-turn acceptance preserved its completed-turn memory. Reloading restored the war, and the next AI turn logged the deal as `NOT in effect`. Slot moves also recovered from an actual Win32 file lock.
- The full offline suite passed 400 tests in 115.606 seconds. Attila was closed, this test series' disposable saves were removed, and `auto_save.save`, `Quick Save.save`, and `used_mods.txt` each restored with `sha256_ok=True`. [Full test report and evidence paths](reports/2026-12-05_campaign_slots_test.md).

## 6 December 2026 — Strategy, speed and token audit (Codex gpt-6-luna low)

- Live on disposable `AI_TEST.save` copies (T1→T6, observer England): native ×2 (End Turns 37–96 s; same turn ±20 s); current 1 faction (held p50 8.5 s, 9.4k input tokens/faction-turn); current 3 factions on repo code stopped after 2/5 End Turns because an AI-vs-AI `pending_battle_active` after France's attack made `watch_turns` stop (bug, `_clear_configured_popups`); with a scratch fix 5/5 (End Turn p50 88 s, held p50 14.6 s, 25.2k input/faction-turn); candidate (SITREP + lean context + skip deal-only follow-ups, isolated copy) 5/5 (End Turn p50 87 s, max 102 s, held p50 11.7 s, 19.8k input/faction-turn, rejected 7 vs 14); current 5 factions 5/5 (End Turn p50 115 s, max 122 s, 98k input per End Turn). Codex usage was captured in-process from `thread/tokenUsage/updated` and `exec --json`; 5-hour quota went 2% → 4%.
- 80 paired offline replays on frozen T24/T25 prompts: a deterministic "pinned defender" situation report raised "Venice keeps its only defender home" from 2/5 to 10/10; other scenarios within noise.
- All protected files restored with `sha256_ok=True`; disposable saves deleted. Full report: [reports/2026-12-06_strategy_speed_token_audit.md](reports/2026-12-06_strategy_speed_token_audit.md).
- Follow-up the same day (repo changes, uncommitted, 414/414 offline OK): city exposure signal (`exposure_1t` / `holds_city`), automatic 1000-gold peace fallback with memory note, skip deal-only follow-ups, and pending AI-vs-AI battle handling in `watch_turns` and `end_turn`. Live `repo-fixed-3f` (AI_TEST, Scotland/France/Portugal, Codex luna low): 5/5 End Turns; 2 automatic fallbacks sent and refused, note seen in the next prompt. Live `england-wales-check` (copy of `Electorate of Trier sol test4.save`, T26→T31): exposure fired for Lyon and cleared once the threat left; Orléans captured on T30. Protected files restored with `sha256_ok=True`; the source save hash was unchanged.

## 6 December 2026 — 50-Turn Dawnless Days Comparison: Native vs. LLM (Gondor + Rohan, `T1 → T51`)

- **Setup:** `AI_LOTR_TEST.save` (observer `rom_fact_rhurim`, `used_mods` from `campaign_data/lotr_smoke/used_mods.lotr.txt`), `campaign_data/live_test/run_live_test.py` in 5-turn blocks (`T1 → T51`, 13 blocks per side). Pre-flight `state_writer/install.py --install --with-state-reader` confirmed all 11 targets up to date. LLM pair used app defaults (`--pre-plan` off, directed movement on, `--max-steps 3`, strategic review every 3 turns) with `--imperial-mode hybrid` only (`100/100` deduplicated turns `hybrid`): Gondor (`rom_fact_gondor`) on `agy / gemini-4-hydrogen-low / low`, Rohan (`rom_fact_rohan`) on `codex / gpt-6.1-terra / low` (injected via scratch `ai_settings_by_faction` wrapper; zero repo code changed).
- **Outcomes (T1 → T10 → T25 → T50, single run per side):**
  - **Gondor:** Native `19 → 18 → 16 → 18` regions (`35,564` gold at T50; `19` at T51) vs. LLM `19 → 19 → 17 → 14` regions (`5,281` gold, `4` mobile armies / `43` units at T50; `15` at T51). Native armies/units were not measured (`run_live_test.py` `_save_snapshot` bug reads `f.get("armies")` instead of `f.get("forces")`).
  - **Rohan:** Native `14 → 14 → 15 → 15` regions (`4,969` gold at T50) vs. LLM `14 → 13 → 12 → 10` regions (`16,266` gold, `2` mobile armies / `28` units at T50).
- **Speed, tokens & accuracy (deduplicated T1–T50):**
  - End Turn: Native mean `27.60s` (`p50 22.55s`) vs. LLM mean `56.64s` (`p50 53.34s`), added latency `+29.04s` mean (`+30.80s` p50). Held time: Gondor mean `16.92s` (`p50 16.79s`), Rohan mean `18.00s` (`p50 17.14s`).
  - Tokens & quota: `0` quota hits, `0` errors, `0` native fallbacks across all 13 LLM blocks. Gondor (`agy`) logged `1,720,688` input (`576,665` cache read = `33.5%`), `124,126` thinking, `176,360` output (`1,897,048` total across `74` tactical calls); Rohan (`codex`) token usage and async strategic reviews were not measured.
  - Accuracy: validator `767/781` (`98.21%` — Gondor `472/481 = 98.13%`, Rohan `295/300 = 98.33%`); engine `state_writer` receipts `773/827` (`93.5%`; `43/54` failures were native-AI declined deals, `11/54` were `9` `recruit_unit` + `2` `construct_building` rejections).
- **Exported saves & teardown:** `COMPARE_lotr_gondor_rohan_native_T25.save`, `COMPARE_lotr_gondor_rohan_native_T50.save`, `COMPARE_lotr_gondor_rohan_llm_T25.save`, `COMPARE_lotr_gondor_rohan_llm_T50.save`. `Attila.exe` closed, disposable saves deleted, `auto_save.save` (`d0ebfd0270`), `Quick Save.save` (`897cc4f99a`), and `used_mods.txt` (`ee1587c81a`) restored with `sha256_ok=True`. Full report: [reports/2026-12-06_lotr_gondor_rohan_native_vs_llm.md](reports/2026-12-06_lotr_gondor_rohan_native_vs_llm.md).
- **Follow-up same day (`lotr_gondor_sonnet_rohan_terra_med`, `T1 → T51`, `hybrid` mode + new `_stage_long_range_attack_settlement` A* staging fix in `executor.py`, 4/4 new unit tests OK):** Gondor (`claude / sonnet / medium`) + Rohan (`codex / gpt-6.1-terra / medium`), 0 errors, 0 quota hits, 0 native fallbacks (1 transient `state_reader` 40 s startup timeout on Block 13 attempt 1 before any turns; succeeded on retry). **Gondor grew `19 → 21 (T25) → 22 (T50/T51)` regions (#1 power, `7` armies / `80` units, 0 settlements lost, captured Morannon T18, Durthang T20, Emyn Arnen T33; Mordor reduced to `9` regions)**; **Rohan held `14` regions through T47 and ended at `13` (T50/T51, #2 power, `3` armies / `60` units at T25, `35` at T50)**. End Turn mean `55.80 s` (`p50 54.31 s`, `+28.20 s` vs Native), held mean `16.99 s` (Gondor) / `17.62 s` (Rohan); validator `660/681` (`96.92%`), engine receipts `633/663` (`95.48%`); tokens not measured (neither CLI reported `usage`). New A* auto-staging fix fired twice on Gondor's Durthang march (T11, T13). Key finding: 8 solo defeats at Minas Morgul (`4×`) and Isengard (`4×`) showed supporters staged on the `7.28–7.62` ring failed to join fortress assaults in Dawnless Days. Exported `COMPARE_lotr_sonnet_terra_med_T25.save` & `COMPARE_lotr_sonnet_terra_med_T50.save`; teardown & SHA-256 restore verified (`sha256_ok=True`).

## 6 December 2026 — MK 1212 AD England Comparison: Native vs. LLM (`agy / gemini-4-hydrogen-medium / medium`, `T9 → T51`)

- **Setup:** `"Kingdom of Sicily 1212 AD .save"` (Turn 9), observer `mk_fact_sicily`, active 13-pack MK 1212 `used_mods.txt`, `run_live_test.py` in 5-turn blocks up to Turn 51 (`--imperial-mode hybrid`, `42/42` dedup turns `hybrid`).
- **Outcomes:** **Native AI England was eliminated on Turn 38** (`T9: 4` → `T12: 3` → `T18: 1` Bordeaux only, hoarding `14k–20.5k` gold → `T36: 0` → `T38: dead`). **LLM England (`hydrogen` medium) survived and rebuilt a 4-region continental empire** (`8` victories, `0` defeats): lost Britain by T28 (after retaking Lincoln T20 & London T22 and crushing a T24 pretender rebellion), then expanded from Bordeaux to conquer **Paris (`turonum`, T33)**, **Rouen (`rotomagus`, T39)**, and **Trier (`augusta_treverorum`, T45)**, ending T50 at **`4` regions, `2` mobile armies (`26` units), `11,169` gold, `1` war (Brabant), `1` ally (Flanders), `7` trade partners (`8` at T51)**.
- **Speed, tokens & accuracy (dedup):** T9–T41 overlap End Turn mean `59.89 s` Native vs. `76.50 s` LLM (`+16.61 s` mean / `+21.24 s` p50); full LLM T9–T50 End Turn mean `86.73 s`, held mean `33.25 s` (`p50 31.85 s`, `70` calls, `16.81 s` avg). Tokens (`agy`, dedup T9–T50, `70` calls): `1,486,433` input (`659,753` cache read = `44.4%`), `336,848` thinking, `388,534` output (`1,874,967` total); `0` errors, `0` quota hits, `0` native fallbacks. Validator `312/317` (`98.42%`); engine receipts `265/340` (`77.9%`; `67/75` failures were declined `propose_deal` offers, `8` were `4` `recruit_unit` + `4` `construct_building`).
- **Exported saves & teardown:** `COMPARE_mk1212_england_native_T25.save`, `COMPARE_mk1212_england_native_T41_ELIMINATED.save`, `COMPARE_mk1212_england_hydrogen_med_T25.save`, `COMPARE_mk1212_england_hydrogen_med_T50.save`. `Attila.exe` closed, disposable saves deleted, `auto_save.save` (`d0ebfd0270`), `Quick Save.save` (`897cc4f99a`), and `used_mods.txt` (`ee1587c81a`) restored with `sha256_ok=True`. Full report: [reports/2026-12-06_mk1212_england_native_vs_hydrogen_med.md](reports/2026-12-06_mk1212_england_native_vs_hydrogen_med.md).
- **Follow-up (7 December 2026, `mk1212_england_terra_med`, `T9 → T51`, `codex / gpt-6.1-terra / medium`, `hybrid` mode):** Best of the three England runs — **ended at `6` regions (`T50/T51`, `2` mobile armies / `35` units, `6,489` gold, `1` war, `9` trade partners / `11` at T51)** vs. Hydrogen med (`4` regions) and Native (`0`, eliminated T38). Sailed William home from Bordeaux to hold Bristol, made peace down to `0` wars by T38, then reconquered London (T41), Colchester (T42), Lincoln (T43), and York (T44) (`5` victories / `0` defeats). Held mean `17.95 s` (`p50 16.22 s`), validator `210/219` (`95.89%`), receipts `187/223` (`83.9%`; `34/36` declined deals), 1 transient `state_reader` timeout on T10 (`0` errors in Blocks 2–11), tokens not measured. Exported `COMPARE_mk1212_england_terra_med_T25.save` & `COMPARE_mk1212_england_terra_med_T50.save`; teardown verified (`sha256_ok=True`).

## 7 December 2026 — Vanilla ATTILA WRE + ERE Comparison: Native (`T1 → T51`) vs. LLM (`T1 → T35`, stopped T36 on Claude 5h quota)

- **Setup:** `AI_VANILLA_AKSUM.save` (Turn 1), observer `att_fact_axum`, `used_mods=empty`, `run_live_test.py` in 5-turn blocks (`--imperial-mode hybrid` only). LLM pair: WRE (`claude / sonnet / medium`) + ERE (`codex / gpt-6-luna / medium`).
- **Quota stop:** On Block 9 (`T33 → T38`), `claude` CLI hit its **5-hour subscription limit on Turn 36** (`resets 2pm Europe/Zagreb`), causing WRE native fallback on T36–T37. Run halted immediately after Block 9 per user rule.
- **Outcomes (clean `T1 → T35` vs. Native `T1 → T51`):**
  - **ERE (`luna` med):** beat Native at every checkpoint — `T10: 37 vs 35`, **`T25: 35 vs 25`**, **`T35: 31 vs 27`** (`7` trade partners vs `3`, `8` victories / `1` defeat). Native ended T50 at `26` (`24` at T51).
  - **WRE (`sonnet` med):** beat Native at `T10` (`61 vs 54`), matched at `T25` (`42 vs 44`), trailed at `T35` (`31 vs 40`, fielding `11` mobile armies / `168` units, `4` victories / `0` defeats; `routed_from_attack_settlement` fired `5` times). Native WRE collapsed to `19` regions by T50 (`18` at T51).
- **Speed, tokens & accuracy (clean T1–T35):** End Turn mean `62.38 s` Native vs. `105.14 s` LLM (`+42.75 s` mean / `+44.69 s` p50); held mean `29.12 s` WRE / `25.90 s` ERE; validator WRE `657/672` (`97.77%`), ERE `338/364` (`92.86%`); receipts WRE `555/607` (`91.4%`), ERE `332/365` (`91.0%`); tokens not measured.
- **Exported saves & teardown:** `COMPARE_vanilla_wre_ere_native_T25.save`, `COMPARE_vanilla_wre_ere_native_T50.save`, `COMPARE_vanilla_wre_sonnet_ere_luna_med_T25.save`, `COMPARE_vanilla_wre_sonnet_ere_luna_med_T35_LAST_CLEAN.save`. `Attila.exe` closed, disposable saves deleted, `auto_save.save` (`d0ebfd0270`), `Quick Save.save` (`897cc4f99a`), and `used_mods.txt` (`ee1587c81a`) restored with `sha256_ok=True`. Full report: [reports/2026-12-07_vanilla_wre_ere_native_vs_sonnet_luna_med.md](reports/2026-12-07_vanilla_wre_ere_native_vs_sonnet_luna_med.md).

## 10 December 2026 — Pre-Release QA Audit, Rebuilt `state_writer.dll` & Live Horde + Multi-Faction Sanity Check

- **Setup:** Disposable copies of `AI_VANILLA_AKSUM.save` (observer `att_fact_axum`, `used_mods=empty`, `run_live_test.py`) after Waves 1–5 pre-release fixes, rebuilt x86 `state_writer.dll` (`194,048 B`, SHA-256 `3f209c6ccd4b9dd7665f540a1fbc72862a1504ab412c759d635512255cc50bd5`), and synced Lua bridge across all 5 campaign folders.
- **Run 1 (`prerelease_beta_check`, `T1 → T4`, Huns `att_fact_hunni` + ERE `att_fact_eastern_roman_empire`, `agy / gemini-4-hydrogen-low / low`):**
  - Completed **3/3 End Turns** (`93.99s`, `62.26s`, `73.50s`; `233.05s` total, `avg_held_s=21.52s`), `6` AI turns logged, `97` valid orders, `1` validator rejection, `0` crashes, `0` errors.
  - **Live LLM-to-LLM diplomacy over rebuilt `Hook_CAI_RespondToNeg`:** On T3, Huns offered 0-gold `peace` to ERE (ERE rejected live via RPC pipe); Huns' automatic 1,000-gold `payments,peace` fallback fired immediately and ERE accepted live, confirming peace on ERE's T3 briefing.
  - **Engine discovery caught live:** Huns' 0-region horde armies skipped `recruit_unit` (`0 queued, 6 skipped` on T1; `0 queued, 3 skipped` on T3) because ATTILA uses `MILITARY_FORCE_ACTIVE_STANCE_TYPE_SETTLE` (not `SET_CAMP`) for horde encampment.
- **Horde `SETTLE` fix & Run 2 (`prerelease_horde_verify`, `T1 → T2`, Huns `att_fact_hunni`, `agy / gemini-4-hydrogen-low / low`):**
  - Added `MILITARY_FORCE_ACTIVE_STANCE_TYPE_SETTLE` mapping in `briefing.py`, `HORDE_CAMP_STANCE_KEY` in `executor.py`, and stationary-stance handling in `state_writer/scripting.lua`, then re-synced Lua (`--lua-only --with-state-reader`).
  - Re-ran 1 live turn (`50.94s` End Turn, `24.26s` held, `8` valid orders, `0` rejected, `0` errors): Huns switched into `SETTLE` and confirmed **`Recruitment results — 3 queued`** (`0` skipped) plus a live victory at Gelonus.
- **Teardown & verification:** Both runs closed `Attila.exe`, deleted disposable saves (`AI_TEST_LIVE_PRERELEASE_BETA_CHECK.save`, `AI_TEST_LIVE_PRERELEASE_HORDE_VERIFY.save`), and restored `auto_save.save` (`14910ca360`), `Quick Save.save` (`897cc4f99a`), and `used_mods.txt` (`e3158989e3`) with `sha256_ok=True`. Offline suite: **44/44** chaos audit tests + **307/307** tests across all 12 affected suites OK; rebuilt frozen release bundle `ATTILA_LLM_AI_v1.0.0.zip` verified via isolated non-ASCII `--worker` smoke test.

## 13 December 2026 - v1.0.1 release check, Vanilla load crash before first turn

- The full Windows Python 3.13.9 offline run passed 519 tests in 125.759 s. Separate frozen worker checks used a temporary non-ASCII path with disposable install fixtures. They verified rejection of an empty directory and an unsupported engine, preservation of a foreign state_writer.dll, and install/removal of the bridge with a compatible engine file. No packaged GUI campaign was played.
- After dry runs, the source runner attempted two five-turn blocks (release101_haiku and release101_retry) using separate disposable copies of AI_VANILLA_AKSUM.save, empty used_mods.txt and intended observer att_fact_axum. Requested att_fact_eastern_roman_empire with claude / haiku / medium. Both launches exited before campaign-ready readback. Zero turns, zero model calls. Neither player context nor model availability was verified in game.
- Windows Application Error reported Attila.exe 1.6.0.0, Empire.Retail.dll, 0xc0000005 at 0x000cfcd0 on both attempts. TWASE logs at 10:44:34 and 10:45:53 show agent_probe, state_reader and state_writer loaded, then CleanupFinal without writer first_tick. Older successful first_tick logs also include agent_probe. No cause established. Stopped on the repeated crash per live-test guide.
- Both disposable saves were removed. Both attempts restored auto_save.save (65da37be58), Quick Save.save (897cc4f99a) and used_mods.txt (e3158989e3) with matching SHA-256. Independent verification also matched the original source save, both launcher Lua scripts and workspace session_id.txt. No DLL rebuild or replacement.
- Hold publication until a clean installation can load a known-good Vanilla save and complete five turns. Compare with the same save without the bridge in a separate clean environment before attributing the crash to any component.

## 13 December 2026 - Steam signed in, Vanilla five-turn retest and 1.0.2 candidate

- Steam signed out on 12 December at 16:52 and signed in on 13 December at 10:59:51 after both load crashes. The same source-runner test launched at 11:01:16, reached campaign-ready at 11:01:43 and completed T1 to T6. Steam availability is the leading explanation, not a proven sole cause.
- Run release101_steam used a disposable AI_VANILLA_AKSUM.save copy, empty used_mods.txt, att_fact_axum observer and att_fact_eastern_roman_empire with claude / haiku / medium. Five completed End Turns took 312.49 s including checkpoints. Five holds released, five memory writes, nine live planning results, 64 valid orders, five validator rejections, zero reported errors. Seven movement outcomes showed changed positions. Peace with the Tanukhids and Huns and trade with the Rugii matched subsequent snapshots. ERE went from 38 to 35 regions.
- Closed ATTILA, removed the disposable save and verified auto_save.save (65da37be58), Quick Save.save (897cc4f99a), used_mods.txt (e3158989e3), source save, both original Lua scripts and session ID file by SHA-256. No exported save.
- After the run, 1.0.2 added Steam checks for direct launch and the runner, clarified fleet and general-ID instructions, fixed action receipt summaries, tightened runner recovery and changed silent uninstall errors to return a failure code. The revised instructions were not retested in game. Windows Python ran 525 offline tests in 125.779 s, all passed. Frozen worker preflight, repeat install and both uninstaller keep settings passed on isolated fixtures. See the local report docs/agents/reports/2026-12-13_steam-release.md.

## 13 December 2026 - v0.1 ZIP fresh-install simulation and five Vanilla turns

- Verified `release/ATTILA_LLM_AI_v0.1.zip` against `SHA256-0.1.txt` and extracted it to a new folder whose path contains a space and `č`. The released exe ran in `--worker` mode with Python hidden from `PATH`. `ATTILA_AI_DATA_DIR` pointed at a new empty folder whose path contains `ž`, standing in for a new player's `%LOCALAPPDATA%`. No launcher window was used.
- Before install, this PC's `winmm.dll`, `state_writer.dll`, `TWASE/` files and every `data/campaigns/*/mods` folder were moved to a backup. The worker `check` then reported TWASE, campaign scripts and writer DLL missing. `install` wrote 16 files, including bundled TWASE, its license and ownership marker, state_writer/state_reader Lua for 5 campaign folders and `state_writer.dll`. The next `check` passed all 9 items. The Lua bridge resolved the non-ASCII data folder through its 8.3 short path.
- The worker `start` launched a disposable copy of `AI_VANILLA_AKSUM.save` and reached `watching` 27 s after the launch request. That 27 s included the app's own save backup. Readback showed `att_fact_axum`, T1, `main_attila`. The worker `stop` released the session with no worker errors.
- An earlier attempt pressed End Turn from a second process while the worker watched. The two processes overwrote each other's `command.json`. The worker's version probe timed out after 15 s and the session went idle. This was a harness artifact, not a player path.
- Played five turns with `run_live_test.py --world vanilla --fresh --factions att_fact_eastern_roman_empire --agent claude --model haiku --thinking medium --used-mods empty`. `ATTILA_AI_DATA_DIR` used the same folder, so the runner used the bridge the release exe had installed. The 97 runtime source files in `ATTILA_LLM_AI_v0.1_source.zip` match the working tree. T1 to T6 completed with 5/5 End Turns in 50.6, 60.8, 61.5, 71.9 and 86.3 s, five AI turns logged, 69 valid orders, 0 validator rejections, 0 errors and 36.6 s average hold. Attila still refused 3 recruitments and 4 constructions on T5. Dumatha was captured on T4.
- The worker `uninstall` removed 11 items and left no `data/campaigns/*/mods` folders. By design it left TWASE in place. The test removed the TWASE license and marker, then restored the original 9 bridge/TWASE items with matching hashes. `auto_save.save` (65da37be58), `Quick Save.save` (897cc4f99a) and `used_mods.txt` (e3158989e3) were restored with matching SHA-256. Disposable saves were removed.
- Not covered: the launcher window, F9 overlay, a separate Windows account or second PC, Codex/Antigravity/Ollama, MK1212 and Dawnless Days with the released exe. Test script and logs are kept outside the repo.

## 14 December 2026 - Construction "native" option, Vanilla five-turn check

- New setting `construction` (`llm` default / `native`; launcher "Construction", `--construction` on `watch_turns`, `run_turn`, `run_live_test.py`). In `native` the prompt view drops `build_options`, `repair_options`, `redevelop_for_military_hint` and Hybrid interior build suggestions (slots stay), the rules omit construct/repair/dismantle, and `validate_orders` refuses city orders without spending a follow-up call. Combines with every imperial mode. 535 offline tests OK.
- Run `native_construction_haiku_low`: disposable `AI_VANILLA_AKSUM.save`, empty `used_mods.txt`, observer `att_fact_axum`, `att_fact_eastern_roman_empire` (38 regions, auto -> hybrid) with `claude / haiku / low`, `--construction native`. T1 to T6, 5/5 End Turns (33.1, 41.7, 51.1, 43.4, 50.2 s), 60 valid orders, 0 rejected, 0 errors, 1 step per turn, held 6.7-25.2 s (avg 15.7). Orders: 50 recruitments, 4 moves, 3 peace offers, 3 deals, no city orders. Prompts in `turn-audit.jsonl` contained no `build_options` or construct example.
- Native AI did the city work: treasury spent before the hold was 2851, 7738, 5814, 8084, 7500 (vs 2851, 1780, 3384, 3760, 2820 in `release101_steam`, LLM construction, haiku medium). Damaged buildings were repaired with no LLM order (Trimontium gold mine 18 -> 51 -> 84 -> 100 %, Scupi city 46 -> 66 -> 86 %). New buildings in hidden calm interior regions were not observed directly. Teardown: `auto_save.save`, `Quick Save.save`, `used_mods.txt` restored `sha256_ok=True`, disposable save removed.
- Follow-up A/B, Sonnet medium, 3 turns per arm from the same save (report `docs/agents/reports/2026-12-14_construction_llm_vs_native_sonnet.md`): native cut the T1 turn data 51,112 -> 38,203 chars and input tokens 32,345 -> 26,145 (-19%); step-1 call 12.9 -> 11.5 s average; 0 errors and 0 rejections in both. Native used 4 calls vs 3 (one `strategy_invalidated` follow-up), so held time was 18.1 vs 15.9 s. Native ended T4 with 25,722 gold vs 12,101 and 235 vs 245 units. Teardown `sha256_ok=True` for both.

## 14 December 2026 — Battle bridge: generated battles and first unit order

Vanilla ATTILA (no `used_mods.txt` argument), TWASE loaded, Attila launched directly into a battle with `Attila.exe game_startup_mode battle script/llm_battle/<xml>`. Loose files in `<game>/data/script/llm_battle/` are loaded. Protected saves and `used_mods.txt` were hashed before each launch and were unchanged afterwards.

- The shipped `script/ad_ad_decimum/ad_battle.xml` loads from the command line. A copy whose `battle_script` was replaced by `battle_bridge/battle_script.lua` ran the bridge in battle: `io` is available, phase events arrive (Startup, PrebattleWeather, PrebattleCinematic, Deployment), and the 1 s `register_repeating_timer` writes `battle_bridge/runtime/battle_state.json` (type, position, bearing, men, ammo and routing for all 29 units).
- Attila's battle Lua has no `math.huge`. Referencing it threw inside the timer callback, the engine discarded the error silently, and no state was written until the encoder stopped using it.
- `end_phase` (`end_current_battle_phase`) ended deployment (phase -> Deployed). `move 1.1.3 -74 -120 1` (`unit_controller:goto_location`) moved Eastern Roman spearmen from z=-249 to z=-170 within ~25 s, and the readback showed `moving=true`. This was one order to one unit; attack, halt, withdraw and the other orders are still untested.
- Generated XMLs (`battle_bridge/battle_builder.py`) crashed with `0xC0000005` before any Lua ran. Bisecting against the shipped XML ruled out encoding, unit width, `unit_capabilities`, unit count, `script_name` and general blocks. The cause was a missing `<victory_condition><kill_or_rout_enemy/></victory_condition><rout_position/>` in each alliance.
- With that block added, `specs/romans_vs_vandals.json` (`att_fact_eastern_roman_empire` with 6 chosen units vs `att_fact_vandali` with 5, map `terrain/battles/ad_decimum/`, `skip_deployment`) loaded straight to Deployed with both commanders alive. The Vandal AI began manoeuvring immediately. Offline: `tests/test_battle_bridge.py` (5 tests) and the full suite (540) pass.
- Part 5 (resumed from the T65 autosave, loads as T64; Mordor T64 replayed by the LLM): T64–T91, 0 model errors. The user set Gundabad's provinces to tax-exempt at T66; observer public order recovered from -98 to -10 by T88. Capture retries recovered T66, T67 and T81. Match: Mordor took Minas Tirith T63, Athradern T65, Firienburg T68, Edrahold T71; Gondor retook Caras i Lyth T72, Minas Tirith T73, Osgiliath T74, Caras Ithilant T79, Cair Andros T82, Pelargir T83; Mordor took Snowburg T74 (lost T79), Randfeld T85, Entwade T89, Snowburg T91. At T91: Gondor 20 regions, Mordor 16.
- Stopped at user request during T91 (runner killed, not the gate): Attila and OBS closed by the tree kill, OBS program scene reset to `Scene` in the scene file, disposable save removed, `auto_save.save`, `Quick Save.save`, `used_mods.txt` restored from `_backups` with sha256 match. Resume from `checkpoints/autosave_after_turn_092.save` (loads as T91).
- LLM behaviour T1–T91 (194 reports): diplomacy mostly wasted. Gondor sent 85 `propose_deal` orders, 3 accepted; the same declined trade offer went to Northern Enedwaith 10 times, Southern Enedwaith 10, Druedain 9, and a Harad NAP 8 times. Mordor 38 deals, 6 accepted (3 NAPs, 3 peace); Harondor trade declined 8 times. Validator rejections were few (Gondor ~14, Mordor ~20): buildings not in `build_options`, recruiting from armies outside owned regions, small treasury shortfalls, MARCH stance inside a settlement. Mordor disbanded an "idle 1-unit shell army" at Thaurband almost every turn from T63 (23 disbands). The LLM raised no army there. Corrected on 15 December: the writer acks show each shell in MUSTER stance at (685, 230), and each disband raised the treasury (T80 7,196 -> 9,511, T88 6,763 -> 7,664), consistent with refunded queued recruits. Native CAI spending is also logged before every hold. So the hybrid native AI most likely raised them, and the conditional "Idle shell army reminder" rule (which called them "unneeded") led the LLM to disband them.

## 15 December 2026 - Shell-army disband rule removed (offline only)

- Removed the conditional "Idle shell army reminder" rule, its `disband_army` schema example and `has_disbandable_shell_army()` from `planner.py` and `imperial.py`. The prompt called any 1-2 unit non-leader army outside a city "unneeded", including armies a model may be building up and armies the native AI just raised with queued recruits. In the Gondor vs Mordor run this produced a native-raise / LLM-disband loop at Thaurband (see the 14 December T1-T91 note).
- The executor still validates `disband_army` with the same guards. Disbands now sort before the other army orders, and a valid disband frees one army-cap slot for a `raise_army` in the same batch (`executor.py`). New test `test_disband_army_frees_army_cap_slot_same_turn`; the prompt test now asserts `disband_army` is never offered.
- Offline: 6 affected tests in `tests/test_faction_ai.py` passed. Full suite not run. Not tested in game: native shell armies will now persist, use army-cap slots and cost upkeep.

## 17 December 2026 — Battle orders, enemy control, battle end and the first LLM-commanded battle

Vanilla ATTILA launched directly into generated battles (`battle_bridge/`, bridge v0.2): `romans_vs_vandals.json` (6 v 5 units) and `quick_skirmish.json` (4 v 1 units) on `terrain/battles/ad_decimum/`. Protected saves and `used_mods.txt` were unchanged after every launch, and each Attila we started was closed. Details: `docs/agents/battle_bridge_technical.md`.

- **Orders, final run of `battle_bridge/live_order_test.py`, every step verified from state readback:**
  - walk 7.7 m vs run 16.1 m in 8 ticks; halt 0 m afterwards
  - rotate 88.9° (needs ~10 s; an earlier 6 s check looked like a failure); `face 90` gave bearing 90.0
  - whole-army `formation column` + move, and a group move of 3 units
  - speed 0.25: 1.38 -> 0.48 m/s; near-pause 0.1: 0.40 m/s and still ticking; resume 3.3 m/s; speed 0 refused
  - archers `attack` + `fire_at_will`: ammo 2240 -> 2160; fire_at_will off: ammo unchanged
  - cavalry `attack`: 284 -> 78 m, 1 kill; `withdraw` moved an engaged unit 61 m
  - `release` (engine call only)
- **Fog of war:** `attack_unit` on targets the attacker's alliance can't see does nothing and raises no error (two runs with targets ~950 m away). State now carries `seen_by` from `is_visible_to_alliance`.
- **Enemy control:** an AI cavalry unit moved 100 m toward a target we set, and the whole AI army (`2.1.*`) marched ~700 m into contact. Released, the Vandal AI walked back to its defensive spot ~900 m west.
- **Speed:** timers run on game time. At speed 0, and also at 0.05, the timer never fires again, so the bridge can't unpause. 0.1 works. The tick interval is re-registered as 1000 × speed ms, with a 100 ms minimum.
- `skirmish` doesn't exist on Attila's `unit_controller`; `withdraw` requires a bool argument.
- **Battle end:**
  1. `VictoryCountdown`, then `end_phase`, then `Complete` after 9–57 s (once it came by itself).
  2. At `Complete` the timer stops and `alliances():count()` is no longer a number. The final men count comes from the last cached snapshot.
  3. The results screen `in_battle_results_popup` is handled inside `PanelOpenedBattle`. `UIComponent` is a callable table in battle.
  4. Clicking `button_dismiss_results` closed Attila cleanly.
  5. Winner by standing men agreed with the results screen: one win (478 v 0 standing), one loss (0 v 381 standing, `faction_flag` state `loser`; it was `default` after the win).
  6. The `"Battle Results"` command event never fired.
- **LLM loop** (`ai_agent/battle_ai/run_battle.py`, Claude Code `haiku`, low thinking, player side, think speed 0.1, 10 s between rounds):
  - **Run 1:** 23 rounds, median reply 1.4 s, 71/72 orders accepted (`skirmish` failed). The army advanced north, but the enemy defended at x≈-850 out of sight and was never found; the run was stopped.
  - Added last-seen enemy positions, fog-of-war filtering of the prompt, and a scouting hint.
  - **Run 2:** 50 rounds, median 1.3 s (max 2.0 s), 122/122 orders accepted, 0 rejected, 0 model errors, ~7.2k output tokens. Cavalry scouted west and found the army in round 10, the line turned west and engaged. Undecided at the round limit: 343 v 338 men.
- Offline: full suite 547 tests OK (`tests/test_battle_bridge.py`, `tests/test_battle_ai.py` included). Recording `faction_flag` in `_battle_end` was added after the last live run and has not run live yet.

## 18 December 2026 — Full battle control check, campaign battles, LLM vs LLM

Vanilla generated battles plus shipped battles (`battle_bridge/shipped.py`): Londinium siege benchmark and Cartagena naval. Campaign: disposable copy of `AI_ARMY_IN_OPEN.save` with the MK1212 mod list (`used_mods.txt` backed up and restored). Protected files were unchanged or restored after every run, and every Attila we started was stopped. Status table: `docs/agents/battle_bridge_technical.md` section 9.

- **Confirmed by readback** (`live_control_test.py`, `control_suite.json`):
  - Deployment placement with `teleport` for own, allied and enemy units (1.6–5.2 m off target), then `end_phase`.
  - Allied Western Roman army (1.2) beside the player's ERE army loads and moves on orders.
  - Walk→run mid-move: 2.5 -> 5.3 m/s.
  - `attack_location`: archers 2240 -> 2089 arrows, ballistae 2400 -> 2391 (only when in range; a target ~440 m away was ignored).
  - Melee mode: archers charged to 8 m instead of standing off at ~150 m.
  - Abilities by effect: defensive testudo 1.29 -> 0.0 m/s, diamond 1.64 -> 0.97 m/s. `current_special_ability` stays "none", and `can_perform` stays true.
  - Ammo: `change_shot_type small_arm_flaming` accepted, invalid/unsupported types rejected by the engine. There is no readback of the active type.
- **Not confirmed:**
  - General abilities (war cry): accepted, no readback exists.
  - Fire arrows (`arrow_flaming`): not performable by `att_rom_sagittarii`, even with it in `unit_capabilities`.
- **Reinforcements:** 8 XML layouts of `reinforcement_army` / `approach_angle` (flag inside the army, container, alliance-level) all crashed Attila on load (0xC0000005). The builder now refuses them. `get_reinforcement_units` / `deploy_reinforcement` are wired but untested.
- **Siege:**
  - The map has 30,517 buildings, mostly props. Fortifications are `western_fort_small_wall_*` and `tower_western`, and the bridge now indexes them once.
  - Defender unit moved 34 m on command.
  - An onager moved into range on command and destroyed a wall section (health 0.02 -> 0.0, 4 stones).
  - **Rams, ladders and towers: not confirmed.** Crews walk to the equipment, but no vehicle moved under our orders in 4 attempts (`occupy_vehicle`, then `attack_building`/`climb`/`move`). The first "pass" was the Saxon AI moving them.
  - A battle-Lua index using 4-argument `string.find` / `string.lower` / a closure per item broke the Lua state (later phase names came back as functions). The plain-call version works.
- **Naval:** ships are plain units (`att_shp_*`, 10 v 11). Movement works (69 m). Attack is not confirmed: 60 s at 28 m with no kills or losses.
- **Campaign battle** (`live_campaign_test.py`, `campaign_hook.lua`):
  1. The hook's `add_custom_battlefield` returned ok on load.
  2. England's John (46) attacked Scotland's William (38) 7.8 map units away. The pre-battle popup has two `button_attack`; the right one is `button_set_attack/button_attack`, clicked after a ~2 s delay (earlier clicks are ignored).
  3. The battle loaded with the bridge (9 v 9 MK1212 units). It waited on "wait / start deployment" in `PrebattleWeather` until two `end_phase` calls reached `Deployed`.
  4. A unit moved 32 m. England lost (0 v 1982 standing; campaign `pending_battle`: `decisive_defeat` / `decisive_victory`).
  5. `button_dismiss_results` returned to the campaign map and `state_reader` answered again.
  - Turn-1 saves (Aksum, Gundabad) had no enemy army within reach (157–203 map units), and Attila's campaign API has no `teleport_to`.
- **LLM vs LLM** (`run_versus.py`, `versus_ally_vs_enemy.json`, Claude haiku low on both sides, no speed changes, 8 s interval):
  - Model A (allied WRE army 1.2): 28 rounds, median 1.1 s, 91/91 orders accepted.
  - Model B (Vandals 2.1): 30 rounds, median 1.5 s, 59/59 accepted.
  - 0 rejected, 0 model errors. Focus fire and withdrawal of routing units were visible in the notes.
  - Undecided at the round limit: 351 v 348 men. The player general (1.1.1) stayed out of the fight with 160/160 men, but at (-416, -542), not the requested corner (-800, -800); the engine probably clamped the XML position.
- Test-harness slips, fixed:
  - Two runs overlapped once (the second refused to start).
  - The campaign test left Attila running once, when the launcher raised before returning the pid. It now falls back to the image name, since the test verified no Attila was running before launch.
- **Independent code review** (`/code-review high`): 7 findings, all real.
  - Cleanup (stop Attila, restore protected files) is skipped in `run_battle --launch` when the bridge never gets ready, and in `live_campaign_test.py` when the hook install fails.
  - `release` frees only the exact selector's controller, so a unit stays under script control through a group controller.
  - `run_loop` never leaves deployment or the pre-battle screen (the "wait / start deployment" stall).
  - A stale `results_click.txt` survives `reset_runtime`.
  - The siege building index is never rebuilt if it was built before the map loaded.
  - Two `run_versus` threads append to `command.txt` without a lock.
  - All 7 fixed. The offline suite (555) passes. Live check on `control_suite.json`: `start_battle()` Deployment -> Deployed, `release 1.1.4` freed 2 controllers, the bridge kept ticking, and the building index scanned once.

## 18 December 2026 (later) — Simplified battle code, native-AI control, remaining controls

The battle code was rewritten smaller with no loss of function. The in-battle Lua went from 730 to ~490 lines (table-driven orders; dead paths removed). Launch/teardown is shared (`launch_battle.start/stop/launched`). Four test scripts became `battle_bridge/live_tests.py` with suites. `shipped.py` was folded into `packs.py`, which also validates spec keys against the game db. Total battle code went from ~3,560 to ~2,700 lines with more features. Offline: all battle tests pass. Every run: protected files unchanged or restored, Attila stopped.

- **Native AI control (`ai_free`):**
  - Baseline: the AI moved the ally 71 m and the enemy 362 m in 40 s; the player army 0 m.
  - After `halt` on both AI armies: ≤1 m in 60 s.
  - `release`: 305 m in 40 s, so the AI is back.
  - Holding half the enemy army: held half ≤2.1 m, free half 132 m.
- **orders:**
  - Walk 7.8 / run 16.3 m; halt 0 m; rotate 89°; `place`-based face 0.6° off; speeds 0.25 and 0.1 work, 0 refused; release frees 2 shared controllers.
  - Exact formations (`client.form`, per-unit `place`): line, column and wedge with every unit within 12.7 m.
  - Engine `change_group_formation`: no shape change in 2 runs ("column" wider than "single_line").
- **controls / morale:**
  - Deployment placement of own, ally and enemy units (≤5.3 m).
  - Testudo 1.24 -> 0 m/s, diamond 1.63 -> 0.62 m/s.
  - `morale rout` routs a unit; `fearless` ends the rout in 1 s; `default` does not.
  - Ammo types validated; archers' and ballistae's ground attacks; run toggle 2.4 -> 5.4 m/s; melee charge to 9.3 m.
  - Rally has no effect on a script-forced rout. In a natural rout in combat (`rally` suite), `com_rally` next to the unit was followed by recovery after 20 s: plausible, not proven.
- **combat:** archers 2240 -> 2126 ammo; fire hold kept ammo at 2117; cavalry 24 kills; withdraw 16 m; fought to the end, winner 1 (322 v 0 standing), flag `default`, results dismissed.
- **siege** (Londinium, walls at full health):
  - 89 fortification pieces indexed; a defender moved 65 m; an onager took a wall section from 1.0 to 0.8.
  - The ram moved ~10 m when crewed, but then neither ram, ladder nor tower advanced under `attack_building` / `climb` / `move`. This also happened with only the non-crew units held.
  - Next: `record.py --siege-attacker` with a human playing.
- **naval** (Cartagena, enemy fleet left to its AI): ship moved 69.5 m. The fleet attacked from 305 m: ammo 1986 -> 822, 34 kills, enemy men 956 -> 909.
- **options:**
  - Catalaunian Plains; Adrianople at night, Winter, snow, 600 s (598.8 s remaining); MK1212 units via the mod list.
  - Our builder's naval, siege and you-attack siege specs now load. A campaign-map battle needs a `<weather>` block: shipped Cartagena minus its weather crashed, and the builder now always writes one.
  - A land battle on the Londinium tile loads; an arbitrary tile or one without its `tile_upgrade` crashes.
- **campaign** (MK1212 `AI_ARMY_IN_OPEN.save`):
  - Donald's army appeared as 8 reinforcement units of Scotland's army; `reinforce` brought them on (18 -> 26 units).
  - Fight click, start past the loading screen, unit moved 33 m.
  - Fought to the end: winner 2 (0 v 1625 standing), flag `loser`, consistent.
  - Back on the map (`decisive_defeat`).
- **Recording:** the bridge now logs engine command events and unit selections; "Entity Hit" (~30/s) is filtered out. `record.py --siege-attacker` (shipped siege with sides swapped) loads and records.

## 18 December 2026 (evening) — Hand-played siege recording (`record.py --siege-attacker`)

- The user played the shipped Londinium benchmark siege as the Saxons, and `runtime/recording.jsonl` was analysed.
- The benchmark's own setup gives the Saxons a single `battering_ram_heavy` and no ladders or towers. Roman Rom_06/07/10 start outside the walls, in the ram's path.
  - The recorder had not added the ladder and tower. Fixed: `--siege-attacker` now uses `live_tests.siege_xml()` (adds a ladder and a tower) and then `swap_sides`.
- Ram sequence:
  - Crew (Sax_11) attaches at t=35, which logs 3× `Group Destroyed` and no named order.
  - `Attack Building western_fort_small_wall_gateway_a` at t=43.
  - Ram moves at t=48. It pauses at t=51–82, then moves steadily at ~1.4 m/s until the battle ended at t=117, still ~150 m from the gate.
  - The scripted test's `occupy_vehicle` + `attack_building` is the same order pair. Its 180 s "FAIL" (9.8 m) is probably the slow ram plus defenders on the path, not a wrong command. Not yet re-verified.
- Battle end: VictoryCountdown at t=100. The whole garrison routed together at t=103 after Rom_06 broke (t=98), Rom_10 having already broken at t=54. Winner: Saxons.

## 18 December 2026 (night) — Siege engines probed live (custom siege `specs/siege_saxons_attack.json`)

- Side order:
  - The engine makes the first alliance the settlement owner, whatever `battlefield_owner` says. With the Saxons first, they owned Londinium (reported by the user).
  - Spec renamed and reordered: Romans first, defending; Saxons second, attacking. `record.py --siege-attacker` and `packs.swap_sides` removed.
- Engines start crewed (as the user pointed out): the engine lines the 4 engines up and parks one unit behind each one (ram 2.1.6, ladders 2.1.7 / 2.1.8, tower 2.1.4). `occupy_vehicle` on an already-crewed engine does nothing, and a teleported crew snaps back.
- Ladder: `climb <crew> <wall> 0` (walk) moved the ladder 197 m, to 26 m from the wall. Climbing onto the wall itself was not seen before the run ended.
- Ram:
  - `move <crew> x z 0` drives the ram at ~1.4 m/s, all the way to ~20 m from the gate (centre to gate). PASS.
  - `attack_building` with the ram does nothing, at 220 m or at the gate, walking or running, plain or queued. `occupy_vehicle` followed by `attack_building` does nothing either.
  - `interact_with_deployable` wants a battle_vector, and `select_deployable_object` wants an ability-name string. Both are for deployables, not the ram.
  - Control case: crew released to the native AI with the ram at the gate → no hit in 70 s.
  - So no ram hit has been seen in any battle so far (the hand-played benchmark ram never reached the gate either).
- Gate damage was misattributed twice. The cause was the halted onager: `halt` does not stop missile fire, so use `fire_at_will 0` as well.
- New probing verbs:
  - `methods <unit|uc|vehicle|equipment|building|battle>` lists the engine methods.
  - `try <sel> <uc method> [b:i|v:i|n:x|t|f]` calls any unit_controller method.
  - The vehicle object only has `position`. The engine method lists are in `runtime/ram_probe.log`.

## 18 December 2026 (night) — Hand-played campaign siege recorded (`record.py --campaign`)

- Setup:
  - Disposable copy of `WRE_HYBRID_50_FINAL.save`, played as Aksum, turn 54. Without `--mods` the recorder now writes an empty used_mods.txt; it first inherited the user's Dawnless Days list, and the vanilla save crashed.
  - War on the Eastern Roman Empire forced via state_writer `force_declare_war`; verified `at_war_with` = ERE + Lazica.
  - The user besieged Alexandria (major city), built equipment and fought the assault by hand. Protected files restored.
- Bridge in the campaign battle: 34 units, 6 vehicles, 60 forts.
  - Crews start ON their engines: units 7–12 sit 0 m from vehicles 1–6. In the custom siege the crews sat 13–24 m behind.
- Ram: the user gave crew unit 11 (Afar swordsmen, on vehicle 2) **one** `Attack Building eastern_fort_small_wall_gateway_a` at walking pace (bool1 false), from ~200 m.
  - The ram drove ~195 m at ~1.5 m/s and stopped 8 m from the gate (centre to centre).
  - Then it hit: gate 10 health fell 1.0 → 0 in 0.08 steps every ~3.5 s (t=165–208).
- Ladders: crews 10, 8 and 9 each got `Attack Building eastern_fort_small_wall_straight`; the human used Attack Building, not climb. Ladders 3, 5 and 4 advanced to the wall (z≈-311 / -301). Men on the walls are not visible as `garrisoned`.
- So the human's orders are the same `attack_building` call the script sends. In the custom Londinium siege, the same call never moved the ram, and a moved ram stopped 20 m short. Next: send the scripted orders in a real campaign siege (needs a save with equipment built and the army besieging).

## 18 December 2026 (late night) — Script-driven campaign siege (`live_tests.py campaign_siege`, Aksum siege.save)

- Save: made by the user with the army besieging Alexandria, equipment built and the pre-battle popup open, so the battle starts as the save loads.
  - First run: the suite waited for the campaign map. `campaign_session` now notices `_loaded` and yields `camp=None`.
- Weather screen:
  - Campaign battles open on `waiting_panel` (`button_battle_start` / `button_wait`).
  - `end_phase` advanced the phase to Deployed, but the screen stayed up and nothing moved; a late `ui_click button_battle_start` then hung on `black_fade`.
  - `client.start_battle` now clicks `button_battle_start` while `waiting_panel` is shown. Second run: `[PrebattleWeather:waiting_panel, Deployment]` → Deployed, and the user confirmed the screen was fine.
- Hook: `campaign_fight.txt` takes several button paths; the first whose whole path is visible is clicked (`button_set_siege/button_attack` for sieges).
- Ram by script:
  - `attack_building <gate> 0` to the crews logs the same engine event as the human's click ("Attack Building", eastern_fort_small_wall_gateway_a at 310,-305, bool1 false), but no engine moved in 100+ s.
  - Crews were 14–24 m behind their engines once Deployed.
  - `attack_building` + `release` right after: no movement.
  - `move <crew> x z 0` moved vehicles 1 and 2 at ~1.5 m/s (confirmed by the user).
  - `attack_building` sent at ~45 m: the engine stopped at 33.6 m, gate stayed at 0.94 for 50 s (0.94 came from something else before).
  - Stopped by the user: enemy reinforcements arrived by ship. Attila was killed and the suite's cleanup done by hand (hook removed, copy deleted, used_mods.txt restored).
- Open: the scripted ram never hits a gate. Handed over to another agent (technical doc §5a).

## 18 December 2026 — Alexandria script breach and wall ascent (one vanilla campaign launch)

- Disposable copy of Aksum siege.save, speed 1. Direct client IPC with augmented position telemetry. Complete tick samples 1–319 in local ignored battle_bridge/runtime/alex_probe_18.jsonl. Weather → Deployment via bridge, fire_at_will 0 on all nine ammunition-bearing attackers at tick 25, end_phase 26. No attacker artillery. Gate 10 already at 0.94 on tick 1. Vehicles 1..6 exactly overlapped slots 12..7 before deployment. After deployment nearby infantry can be closer than the actual crew.
- Raw try results (check detail even when outer ok=true): attack_building piece 0 rejected on gate 10 (crew 11, tick 29) and straight wall 2267 (10, 30). Piece 2 rejected on wall 2267 (10, 38), also for climb_building on 2275 (9, 40). Error: building piece index out of range.
- Tick 37: try 1.1.11 attack_building b:10 n:2 f. One order. Vehicle 2 moved from (345.636,-506.813) to (310,-312.827). Tick 39: crew 12 gate piece 1 gave identical Attack Building event, bool1 false, same position (310,-305), vehicle 1 stayed parked. Explicit take_control tick 134 then piece 2 tick 135 drove vehicle 1 from z=-507.5 to -501.2 by tick 140. Halted 141, stayed ~194 m away.
- Vehicle 2 remained 7.827 m from the gate anchor for every damage sample. Tick:health 193:0.92, 197:0.84, 200:0.76, 204:0.68, 208:0.60, 212:0.52, 215:0.44, 219:0.36, 223:0.28, 226:0.20, 230:0.12, 234:0.04, 237:0.00. Ammo per living attacker unchanged through breach. Tick 238 move 1.1.5 310 -251 1. Fresh unit centre (307.4,-311.4) at 306 → (309.6,-302.4) at 309 → (310.3,-288.7) at 315, officer (310.4,-283.6) inside, beyond gate centre z=-292.761.
- Climb at walk (8→2268 tick 31, 9→2275 tick 46) left vehicles parked. Attack Building walk piece 1 drove all four: 10→2267 (raw tick 45), 7→2276 (47), 8→2268 (120), 9→2275 (121). Officers 7, 8, 9 matched defending parapet y=9.142 at (400.0,-295.6) tick 200, (260.9,-305.2) tick 265, (360.0,-295.2) tick 280. Crew 10 centre y=10.94 ticks 175–185, 10 kills by 290, officer unavailable so no separate officer confirmation. Crew 7 later routed. Attacker roster shrank at 313 and indices shifted. Do not follow old IDs blindly. User independently confirmed visible success.
- Stopped only launched PID 17104. Five temporary hooks and disposable copy removed. Original save hash unchanged, auto_save.save and Quick Save.save unchanged, used_mods.txt restored and all three rechecked. No further launch.
- Offline follow-up: optional [piece] on attack_building after [run] (default 1), officer/ordered/y and building anchor. Replayed recorded states through the updated campaign checker with sends mocked and gate anchor from tick 37 event. Verified true. Lua mock covered piece forwarding. The revised suites were not relaunched. Londinium enemy-side crew matching and separate tower use remain unverified.

## 18 December 2026 — Enemy Saxons breach Ravenna in a new custom battle

- Single vanilla launch from battle_bridge/specs/ravenna_enemy_assault.json via build_battle_xml and lb.launched. Used Ravenna terrain coordinates and upgrades from the installed map definition. New armies, deployment, full-health walls, no artillery, no benchmark or shipped mission script. Local alliance 1 = three Roman defenders. Enemy alliance 2 = Saxon general, three Hearth Guard and reserve spears. Attacker ammo zero throughout. 428 local samples (ticks 2–430, runtime/ravenna_enemy_18.jsonl).
- The AI rearranged the equipment at spawn. Tick 10 enemy crews had native destinations. Halt 2.1.* tick 11, fire_at_will 0 tick 12. All three stopped by tick 16. Direct client orders on these same enemy units then changed their targets. Speed 2 tick 49, 4 tick 195. No teleport, release or invulnerability.
- Ram vehicle 1, crew 2.1.4. Full-health roman_fort_gateway_e 1757 at (-464,-412). Walking attack_building pieces 2, 3, 4 at ticks 20, 33, 39 acknowledged but ram still at (-610.9,-590.5) on tick 44. Piece 5 at 45 changed destination to (-469.5,-417.5) and drove it in. At 6.33 m from anchor: tick:health 292:0.86, 296:0.72, 299:0.58, 303:0.44, 307:0.30, 311:0.16, 314:0.02, 318:0.00. Other two gates intact. Move 2.1.5 -415 -365 1 tick 320. Reserve centre (-473.0,-422.3) tick 398 → (-463.628,-412.911) tick 403 → (-423.3,-372.9) tick 418 at ground y=10.498.
- Heavy 15 m tower vehicle 3, crew 2.1.3. Walk attack_building 1761 piece 1 tick 22. Officer started high on deck (y=27.6), then officer and formation reached parapet y=25.142. Formation moved from (-427.6,-443.9) tick 285 to (-423.0,-447.8) tick 298 while tower stationary (-437.1,-450.9).
- 15 m ladder vehicle 2, crew 2.1.2. Walk attack_building 1751 piece 1 tick 21 stalled at (-607.1,-508.7) ticks 90–120. Switching to 1753 tick 126 advanced briefly. Move via (-555,-505) tick 162, reissue attack_building 1753 piece 1 tick 232. Ladder docked (-508.4,-376.4). Officer readback disappeared during ascent. Formation centre went from y=10.5 to 28.0 during climb, then travelled along parapet y=25.142 from (-498.5,-372.0) tick 364 to (-492.2,-376.6) tick 375. Both wall sections remained intact.
- Closed only launched PID 26160. auto_save.save, Quick Save.save and used_mods.txt unchanged on both checks. No campaign save used. Offline: new ravenna suite skips failed probes and uses the waypoint directly. Its checks passed on the recorded states with sends mocked. This simplified sequence has not been relaunched. No LLM involved.

## 18 December 2026 — Battle bridge optimization and siege follow-up (offline)

- Design only: a future breach_gate action delegates piece selection to Python. Try verified gate-asset hints then bounded candidates one at a time. Check fresh destination and vehicle progress, stop on a response, recover from path obstructions, and only learn from attributable damage. Confirm zero health and passage separately. See technical §5a. No automatic probe or extra LLM action enabled.
- Reduced repeat JSON decoding, Lua method-call allocations and command tokenization. Shared visibility and gate-hit logic. Invalid action/formation containers and oversized coordinates are rejected without losing later orders.
- Offline comparison against pre-edit files: 319 Alexandria + 428 Ravenna samples, both alliances. All 1,494 first-round prompt, last-seen memory and eight-action validation comparisons matched. Both siege checkers passed replay with sends mocked. Supplied Alexandria's missing gate anchor from the earlier command event.
- Local synthetic timings, medians of five batches: latest record in 5,000 events 17.058 → 2.367 ms, missing ID 18.730 → 2.829 ms (10 lookups/batch). Lua mock tick with 1,000 previously handled commands 5.165 → 3.811 ms (20 ticks/batch). Subsequent new command executed once. These numbers measure offline workloads, not game FPS.
- Synced generated battle Lua/XML via --no-launch. No game launched. Protected files rechecked unchanged.

## 18 December 2026 — Five battle-control gaps: siege automation, abilities, ammo (vanilla, live)

Fresh custom battles via battle_builder (no benchmark), one Attila at a time, every run stopped by its own PID and protected files `unchanged` each time (6 launches: Londinium survey, auto_siege Ravenna, auto_siege Londinium, ability_lab, ammo_session; all checked). No LLM calls, no clicks or screenshots; the user watched two checks.

- **Siege automation** (`battle_bridge/siege.py`, `live_tests.py auto_siege*`). Offline first: replay of `alex_probe_18.jsonl` (gate anchor (310,-305) supplied) and `ravenna_enemy_18.jsonl` reproduced every recorded result: wrong pieces leave the crew's ordered destination unchanged, the right one moves it to 7.7–9.3 m of the anchor on the next tick.
  - Ravenna (regression): binding ram 2.1.4 / ladder 2.1.2 / tower 2.1.3, 0 rejected. Gate index was 1800 this launch (1757 before). Hint 5 accepted first try; 8 hits at 6.33 m, all attributable; health 0; reserve 2.1.5 crossed at tick 521; tower formation on the parapet (y 25.142) at tick 414. Ladder failed: stalled 80.3 m short after 2 sidestep recoveries.
  - Londinium tile, new spec `londinium_enemy_assault.json` (unseen; the engine moved the Saxons regardless of XML positions between launches): same binding; gate `western_fort_small_wall_gateway_a` #11: pieces 1, 2 no change, 3 accepted, 8 attributable hits, breached at tick 217, learned 3; reserve crossed at tick 304; ladder officer at y 28 (≈8 m over ground) moving along wall 30490. Tower docked 13.6 m from wall 30487, crew left the deck to the ground: failed (time limit).
  - Negative controls via the same desk on both maps: ladder crew -> gate, non-crew infantry -> gate, ram crew -> wall: all refused.
  - Afterwards (offline only): recovery 1 = waypoint 35 m in front of the target, wall retarget after 2 recoveries, docked-engine re-issue. Not re-run live.
- **Abilities** (`ability_lab.json`, twin unit as concurrent control): defensive testudo 1.24 -> 0 m/s; diamond ×0.24; wedge ×0.19; rapid_advance ×1.29 (the user also saw it). Palatina testudo / shield wall ×1.13–1.14 (no slowdown). Abilities a unit lacks (form_testudo on equites, form_diamond / rapid_advance on legionaries) and a bogus key raise an engine error, speed ×0.92–1.05. quick_reload trial invalid (the ballista unit barely fired). precision_shot ×0.75 fire rate (1 trial). frenzy not measured.
- **General abilities:** com_rally / com_war_cry available on the general only; att_gen_* 0. `perform_special_ability` with a unit or position argument: "expecting one argument". Availability stays 1 after use (no cooldown readback). Rally/war cry effect trials (`rally_lab`) written, not run: the user ended the ability work after the visual checks. Still unproven.
- **Ammo:** acceptance matched the installed data in 11/11 cases (bow: default/flaming/heavy/whistling ok; poison, artillery_flammable, bogus rejected; legionary flaming, equites whistling, general flaming rejected; ballistarii heavy ok). No active-type getter. Flaming arrows confirmed visually by the user on both lanes (swapped). Default vs whistling on armoured jewelled nobles facing away: 13 kills / 391 shots vs 0 / 234 (one trial). An earlier farmer-target run was invalid (40-man targets, first volleys never fired). A unit that had fired ~2,240 arrows later refused whistling it had accepted.
- Lua: controller cache rebuilt when an army's unit count changes (stale controllers released with the army), `ability_state`, typed `try` args (s/u/p). Offline: 599 tests pass (`python -m unittest discover -s tests`).

## 18 December 2026 (later) — This branch on Dawnless Days and MK1212 (live)

User request: confirm the branch's battle features with both mods. Mod lists: `campaign_data/iberia_smoke/used_mods.mk1212.txt` and a repo copy of the user's Dawnless Days `used_mods.txt` (`battle_bridge/specs/mods/dawnless_days.txt`; the user's file is untouched, Attila gets `llm_battle_mods.txt`). 9 launches, each stopped by our PID or self-exited; protected files `unchanged` every time.

- `mod_check_mk1212` (England vs Scotland, MK units): 5/5. Orders own 11.7 m / enemy 24.6 m, halt 0 m. `form_wedge` (mounted serjeants) ×0.49 vs twin; on archers rejected. Longbow shot types = data 7/7. First volleys 0 shots: archers stood 290–300 m away (engine moved them off their XML spots); from 60 m heavy 384 shots/18 kills, flaming 256/2.
- `mod_check_dd`: first spec crashed on load (0xC0000005). Bisected in 4 launches: vanilla units under DD load; DD units under vanilla factions load; factions `gondor`/`mordor` crash. Real keys `rom_fact_gondor` / `rom_fact_mordor` (validate_spec matched the bare names as other column values). Then 5/5: orders 8.0 / 17.3 m; `form_testudo_defensive` (citadel guard) 0 m/s vs twin; shot types = data 5/5 (default, flaming); archers fired default and flaming from 60 m.
- `unit_data` fix: mod land units lack vanilla's `key_long/key_short` row pattern, so main-unit keys from all packs now count as land-unit keys (vanilla missile units found 371 -> 581, MK1212 2,539, DD 794).
- `auto_siege_mk1212` (Ravenna spec, vanilla Saxons with the MK list): verified. Binding by geometry; ram hint 5 first try, 1 stall recovery (front waypoint), 22 attributable hits, breach; reserve crossed; ladder on wall after 1 docked re-issue; tower on wall; 3 negatives refused.
- `auto_siege_dd`: first run refused to start: the ram crew was bound (officer) but its width is not 9.0 under DD, so no role. Changed: use the battle's equipment-list role when geometry is silent and nothing contradicts it (`role_source`). Rerun verified: hint 5 first try, 26 attributable hits, breach, crossing, ladder and tower on wall (2 re-issues each), negatives refused.

## 15 December 2026 - Player2 provider (API calls and short in-game runs)

- New provider `player2` (`ai_agent/player2_agent/client.py`), wired into `config.AGENTS`, `planner.TurnSession` (`player2_session`), `model_catalog`, launcher preflight and a `vanilla-player2` starter profile. Game Client ID `01a27ad6-...` from the Player2 Developer Dashboard is in `config.PLAYER2_GAME_CLIENT_ID`.
- Player2 app 0.10.97 running on this PC, port 4315 from `api.port`. Real calls with the game key: `/health` 200; `/joules` 180 -> 179 after the first tiny JSON-schema chat (125 in / 88 out tokens, 3.9 s, model `gpt-oss-120b`, the account default). Later `json_object` chat (70/62 tokens, 3.0 s) and a CLI `--prompt` call left the balance at 179. Treat the default model as probably free; the first 1-Joule drop is unexplained.
- `/catalog/models?kind=llm` lists 65 models; 19 are non-patron (Gemini 3.x Flash, DeepSeek V3.2/V4 Flash, Gemma 4, GPT 5.4 nano, Claude Haiku 5.5, ...). Suggestions (`player2-suggested-model`) need Player2 to register the `campaign-planning` feature: not requested yet.
- Offline: `tests/test_player2_agent.py` (13 tests, fake Player2 server). Not tested: a real turn prompt (5k-18k tokens) on Player2, in-game turns, Joule cost per turn, heartbeat during a campaign.
- Fixed stale assertion in `tests/test_prewarm_and_prompt_cache.py` (expected `disband_army` in the prompt; that rule was removed today). Full suite before the fix: 554 run, 1 failure (that test).
- Live run `player2_vanilla_5t` (`run_live_test.py --world vanilla --fresh --turns 5 --agent player2`, 4 LLM factions, observer `att_fact_axum`, default timeout 180 s, model = Player2 app default `gpt-oss-120b`): STOPPED during End Turn 1. Visigoths and Sassanids both failed with `Player2 timed out after 180s`, so their turns fell back to native AI; Attila was closed by the tester to stop the block (rule: stop after repeated LLM failures). Eastern Rome's call was in flight and not logged. Teardown: `auto_save.save`, `Quick Save.save`, `used_mods.txt` restored `sha256_ok=True`, disposable save removed.
- Replay of the real Visigoth T1 prompt (14,730 + 16,668 chars) straight to Player2 with no timeout: OK in 113.4 s, 9,055 input / 1,325 output tokens, valid JSON with 5 orders. The default model is slow on full turn prompts, not broken. The 180 s timeout probably also covered app queueing (two factions in a row timed out, while the replay alone took 113 s).
- Joules: 179 -> 174 over the run plus replay (about 1-2 Joules per full-size call), so the default model is cheap but not free. 180 Joules at that rate is very roughly 90-180 calls; not measured over a full day or a refill.
- Raised LLM time limits for every provider: `config.TIMEOUT_S` 60 -> 300 s (the launcher uses it), `STRATEGIC_TIMEOUT_S` 90 -> 300 s, `run_live_test.py --timeout` default 180 -> `config.TIMEOUT_S`. Full suite 554 tests OK.
- Live run `player2_vanilla_5t_t300` (same setup, 300 s timeout, Player2 default `gpt-oss-120b`): 5/5 End Turns completed (402, 257, 441, 263, 450 s; 30.3 min wall). 20 AI turns logged: 14 planned by Player2, 6 errors (native AI fallback), 112 valid orders, 19 rejected, average hold 92.3 s. No timeouts. All 6 errors were HTTP 500: Sassanids T2, Eastern Rome T2, Visigoths T3, Western Rome T3/T4/T5. Western Rome has the largest prompt (14.7k system + 67-68k user chars); it failed three turns in a row. Whether size makes the busy error more likely is not established. Teardown: protected files restored `sha256_ok=True`, disposable save removed.
- Cause of the 500s from the Player2 app log (`%APPDATA%/game.player2.client/logs`): `LLM proxy gRPC transient error: The AI service is temporarily busy` three times in ~6 s, then `HTTP 500`. After the run the client retries HTTP 429/500/502/503 within the call's deadline (`PLAYER2_RETRY_DELAYS_S` = 10, 30, 60 s); 2 new offline tests. Not yet tested live.
- Joules over the run: 174 -> 141 (33 Joules for 14 successful faction turns, ~2.4 each). The default model is not free at this prompt size. Daily refill amount not measured.
- Player2 model suggestions: `player2-suggested-model` for `gemini_3_8_flash` / `gpt_5_4_nano`, with and without `player2-resource: campaign-planning`, still answered from `gpt-oss-120b` (feature not registered). `/ai_profiles` is empty.
- Model swap in the Player2 app (reported by the API as `deepseek-flash`), replaying the T1 step-1 prompts from `player2_vanilla_5t_t300` outside the game: Visigoths 186.0 s (9,428 in / 10,176 out, 3 orders, 13 Joules), Sassanids 110.6 s (17,544 / 19,383, 12 orders, 7 J), Western Rome 66.3 s (27,310 / 11,921, 16 orders, 8 J). Same prompts on `gpt-oss-120b` in the live run: 33 s / 115 s / 62 s with 5 / 13 / 11 orders proposed, ~2.4 J per faction turn. DeepSeek produced long hidden reasoning (10-19k output tokens) and cost ~3-5x more per call. Orders were not checked by the validator or the game.


- Live run `player2_deepseek_visigoths` (Visigoths only, Player2 model `deepseek-flash`; user turned off its extended thinking in the app as the run started, 300 s timeout, new busy-retry client): T1 2 valid / 0 rejected (both armies attacked; readback: Scupi captured, battle won), T2 4 valid / 0 rejected (propose_deal, 2 attack_settlement, construct_building). T3 and T4 failed: Player2 log shows the upstream returned `504 Gateway Timeout` after 184 s, then the client retried once and timed out with ~106 s left. Stopped after two failures in a row (tester closed Attila). Teardown `sha256_ok=True`, disposable save removed.
- Joules 112 -> 48 in this run: ~7 for T1, ~13 for T2, and ~45 during the two failed turns. Failed and timed-out calls were still charged. Thinking-off did not visibly lower the per-turn cost (token counts not available). After the run: the client retries only failures that came back within `PLAYER2_RETRY_MAX_FAILED_S` (30 s); new test.
- Diagnosis of the DeepSeek T3/T4 failures (Player2 app log): every failed attempt ended at ~60 s with `504 Gateway Timeout` and an HTML body (`invalid compression flag: 60` = `<`). The app retried 3 times (~184 s), then returned HTTP 500. T1/T2 also hit one 504 each before succeeding. Our prompts were 31-38k chars (~9-11k tokens) and grew only slightly per turn; no 4xx, content-policy or quota error appeared. Cause: a ~60 s gateway limit on Player2's cloud side for non-streamed requests, hit by slow DeepSeek generations (each failed attempt was apparently still billed).
- Fix confirmed: `stream: true` returns `text/event-stream`. Resending the exact failed T3 prompt streamed: OK in 63.3 s, never more than 1.1 s between lines, 4 valid-looking orders, 5 Joules. The client now always streams (`_stream_chat`, end-to-end deadline, plain-JSON replies still accepted). 17 offline tests OK; a small real streamed call OK. Not yet re-run in game.
- Independent review of the Player2 work (subagent, no edits). Fixed: retry wait bounded by the deadline (`PLAYER2_RETRY_MIN_ATTEMPT_S` 120 s must remain after the wait, long Retry-After no longer overshoots); a stream without `[DONE]`/`finish_reason` is an error; `stop_heartbeat()` called by the launcher worker when the LLM session ends; JSON-repair asks pass the caller's timeout for ollama/player2; docs/launcher no longer call Player2 "free" (measured costs, busy fallback, 35 s diplomacy limit); README lists the in-game tests. Kept on purpose: `TIMEOUT_S` 300 s for every provider (user request). Full suite 561 tests OK.
- Live check `player2_stream_check` (Visigoths only, Player2 `deepseek-flash` with thinking off in the app, streaming client): 3/3 End Turns (81.9, 109.9, 238.3 s), 0 errors, 15 valid orders, 0 rejected. Readback: Scupi captured T1, Serdica T2, Viminacium T3 (battles won); 1 construction T2, 2 constructions + 2 repairs started T3. Model calls 56.9, 77.8, 178.4 (+19.6, 6.6 follow-ups) s. No 504 in the Player2 log during the run (the last one was 20:17Z, before streaming). Both `propose_deal` orders were refused by Attila (writer failure). Joules 38 -> 11 (27 for 5 calls). Teardown `sha256_ok=True`, disposable save removed.

## 2026-12-22: follow-up steps keep the engine's build lists (offline only)

- **Problem:** after Step 1 the briefing was rebuilt without `buildable_by_slot`, so `build_options` fell back to guesses. The model was sent illegal buildings, and `validate_orders` refused legal ones it remembered from Step 1. In Gondor vs Mordor T1-T135, all 70 "not in build_options" rejections fell in turns that ran three steps, and Attila later accepted the same building in the same slot in 33 of them.
- **Changed:** `run_turn.py` passes `buildable_by_slot` and `unbuilt_locked_slots` to both follow-up rebuilds (live refresh and offline retry) through `_followup_buildables`. Regions with a slot dismantled this turn are left out, so they still use the old fallback. A region captured this turn has no engine list and also still uses it.
- **Offline (Linux, Python 3.13):** new `test_followup_steps_keep_engine_verified_buildings` covers both paths and fails on the old code. The suite ran 405 tests with the same 23 failures as before the change, all from missing `tkinter`, `battle_bridge`, the built DLL, the agy CLI or Windows paths. `test_opt_in_turn_planning` and `test_native_construction` passed (36) with `tkinter` stubbed.
- **Not tested:** the full suite on Windows, and a live turn in the game.

## 2026-12-22: field attacks tell a retreat from a target not reached (offline only)

- **Problem:** in Gondor vs Mordor T1-T135, 21 of 34 `attack_army` orders ended as `battle_result: unconfirmed` with nothing else, so the model could not tell a retreat from an attack that fell short. `memory.py` could also count a successful march as `stalled_attempts`. No target was attacked twice in one turn in any of the 34 cases.
- **Game rule used:** an attacked field army can retreat once per turn, without a battle or losses. The next attack on it in the same turn forces a battle. The Rohan Sonnet run shows it at T50: Alfsdan slipped away from Garulf in Step 1, then Theodred attacked him in Step 2 and won.
- **Changed:** `combat.py` reports `battle_result: "target_retreated"` with `target_position`. If the target did not retreat, it reports `attacker_moved` and `distance_to_target`. `memory.py` counts `attempts_without_battle` per attacker and target and restarts it after a battle. After a retreat it adds `own_armies_nearby` (distance, movement left, `in_support_range` at the new position) and the target's fresh `assault_odds`, for the current turn only. In the older audited runs the first attacker had movement left in only 3 of 60 cases with data, so a second attack usually needs another army. `planner.py` states these facts and leaves the decision to the model.
- **Support for field attacks:** same mechanism as for cities: named supporters must stand within 6 tiles of the target (some maps use 7.62 for cities). The validator accepts the same supporter again after a retreat, for a second attacker or for its own attack. Only 4 of 34 field attacks in this run named supporters. The 6-tile join range has been measured on cities, not on a battle between field armies.
- **Offline (Linux):** three new tests fail on the old code and pass now. The 21 attacks were replayed with the next turn's snapshot as the "after" state. That snapshot also contains the enemy's own turn, so the replay checks the fields, not how often targets really retreated.
- **Not tested:** the full suite on Windows, a live turn, and whether the model now makes the second attack, and whether the supporters join it.

## 2026-12-22: attacks wait for a stance reset to take effect (offline only)

- **Problem:** `set_stance DEFAULT` and the attack went out in one command, but Attila applies a stance 1-2 ticks later. The receipts show the attacker still in its old stance when the attack ran, and the writer still returned `ok: true`. Across Gondor vs Mordor and the four audited runs this happened 9 times (6 from MUSTER, 2 from MARCH, 1 from SET_CAMP) with no battle. Eight armies did not move. Turgon (MARCH, T90) marched 19.5 tiles but did not attack.
- **Changed:** `executor.py` sends those attacks as a separate command after the reset. It inspects the stance every 0.15 s, at most 4 times, and attacks as soon as DEFAULT shows. Attacks without a stance reset are not delayed.
- **MUSTER:** it can still show after the reset although the army is free. In the audited runs 11 of 12 plain moves from that state worked. The attack is therefore sent after the pause even without confirmation. If the army stays where it was, `combat_updates` adds `attacker_stance` and the follow-up prompt says that the attack did not start.
- **Offline (Linux):** new tests cover the order of commands, the bounded pause, undelayed ordinary attacks and the new field.
- **Not tested:** the full suite on Windows and a live attack from MUSTER, MARCH or SET_CAMP. MUSTER is the least certain: WRE T17 repeated the reset and attack in Step 2, again in one command, and the army still did not move.

## 2026-12-22: unorderable levies and zero upkeep left out of the prompt (offline only)

- **Problem:** `levy_pool` from the Script Extender was copied into every prompt. In Dawnless Days it always held six mercenary ships, about 1,700 characters. The validator accepts only units from an army's `recruit_options`, and those ships were never there in the four audited runs, so the model could not order them. The list also switched on the rule about instant levies. In the audited Vanilla and MK1212 runs the pool was empty.
- **Changed:** `briefing.py` keeps the pool only for marking matching `recruit_options` as `instant`. The rule now appears only when an army has such an option. Build options list `upkeep_cost` only when it is not 0, and the prompt says that an omitted value means 0. `from_building` stays.
- **Offline (Linux):** prompts rebuilt from 45 snapshots per faction are 1,974 characters shorter for Gondor and 1,855 for Mordor on average, with the same set of `building_key` values.
- **Open question for a live check:** the audited runs never offered a mercenary to any army, and all 78 fleet-in-port turns had an empty recruitment list. It is not known whether the game offered none or the bridge misses them.
- **Not tested:** the full suite on Windows and a live turn.

## 2026-12-22: quiet cities in Hybrid mode (offline only)

- **Problem:** Hybrid sent full details for every city that borders any other faction, even an ally, and gave no location at all for the interior cities it hid.
- **Changed:** `imperial.py` folds a city when it has no unrest (public order above -20), damage, siege, rebels or poor sanitation, no war enemy, rebels, unfriendly or unknown neighbour, and no `exposure_1t` or `neutral_threat_1t`. Folded cities appear in `interior_summary.quiet_cities` with key, name and coordinates only. Their best upgrades still compete for `top_interior_upgrades`, and native AI keeps building there. Interior cities with `exposure_1t` now get full detail. Cities over the detail cap go to `other_border_cities`. Council and Full mode are unchanged.
- **Offline (Linux):** prompts rebuilt from all 135 Gondor vs Mordor snapshots are 5.1% shorter for Gondor on average and 16.0% in T120-T135. Mordor saves 2.9% on average and nothing from T120. Of 69 cities lost between consecutive snapshots, one was quiet the turn before (Cair Andros, Gondor T6 to T7), and the old code hid that city too.
- **Native building:** in the same run, 98 completed buildings in cities hidden from the model had no matching LLM order.
- **Not tested:** the full suite on Windows, a live turn, and MK1212 or Vanilla prompts with this change.

## 2026-12-22: independent review of the changes above (offline only)

- A fresh Opus agent reviewed all of the 2026-12-22 changes against the original code. It found no critical bug. Five smaller findings were reproduced here and fixed, each with a test that fails without the fix:
  1. A quiet city could hide `neutral_threat_1t` (a large army of a faction we are not at war with).
  2. After a retreat, the first attacker could be refused in Step 3 as "already committed", although the prompt says it may attack again.
  3. `own_armies_nearby` listed land armies for a target at sea and left out fleets.
  4. It showed armies in MUSTER or MARCH as unable to move without saying that `set_stance DEFAULT` can free them.
  5. `target_position` was saved to memory, where it is stale the next turn.
- **Also changed:** the retreat explanation appears only after a retreat, the quiet-city text says "enemy land army", and the over-the-cap list has an accurate name and a test.
- **Not changed:** target losses without a readable battle result. The reviewer showed it only on made-up data.

## 2026-12-22: launcher Simple mode and Refresh (offline only)

- **Why:** the Play tab asked new players for a profile, a save, a scan, a faction list and the choice between Play and Attach before anything happened.
- **Changed:** the web launcher starts in Simple mode, and the choice of mode is remembered. `simple_mode.py` offers the AI app, 1, 3 or 5 rivals (or a hand-picked list), a behaviour, and one button that shows the next needed step: find Attila, set up the bridge, start or attach. It uses an ordinary profile called `simple`. Advanced keeps its screen and gains Refresh and the mode switch.
- **Rivals:** `start` and `attach` can carry `rivals`. The worker then chooses them from the loaded campaign (`profiles.automatic_roster`): living hand-picked factions, else the rivals this campaign had before, else the nearest ones. It reports them as `rivals_chosen`, stored per campaign and player in `simple_mode.json`.
- **Refresh:** re-reads saves, active mods, the running game, bridge checks and AI apps. In Simple mode it also scans an open campaign. In Advanced it does not, because a scan removes dead factions from the roster.
- **Offline (Linux):** the page was clicked through in Chrome with a fake worker through every state (no game, no AI app, setup needed, closed, open, campaign read, running, stopped, mode switches). Seven new tests cover the logic. Launcher tests ran with a stubbed `tkinter`.
- **Not tested:** the real window (WebView2), the real worker with Attila, launching a save and joining an open campaign in Simple mode. The classic Tk launcher (`app.py`) has no Simple mode.

## 2026-12-22: launcher Simple mode, newest mid-size model and exact factions (offline only)

- `model_catalog.newest_medium()` picks the AI for Simple mode: newest version of the provider's mid-size family that the account lists, on `medium` thinking. With the current `model_cache.json`: agy `gemini-4-neon-medium`, codex `gpt-6.1-terra`, claude `sonnet`. The CLIs report no size, so the family order (`MEDIUM_FAMILIES`) is kept by hand and was checked against vendor and press pages in December 2026; version numbers are read from the names.
- Ollama: middle installed model by parameter count, thinking `none` (earlier measurement: `qwen3.5:9b` step 1 took 110.9 s on `low`, a turn call 9.5 s on `none`).
- "I choose…" now reads the open campaign by itself when needed. With Attila closed it lists the last campaign that was read and says so; picks missing from the save are skipped.
- Checked offline: unit tests with a simulated catalog and worker, and a Chrome click-through. Not checked: Windows/WebView2, a live campaign, turn times with `gemini-4-neon-medium`.

## 2026-12-22: independent review of the launcher changes (offline only)

- A fresh Opus agent reviewed all 2026-12-22 changes, with the focus on the launcher. It found nothing new in the AI code and seven launcher findings, none of high severity. All seven were confirmed in the code and fixed:
  1. Simple mode kept the first automatically chosen save forever. It now uses the newest save unless the player picks one, and re-reads saves when Attila closes.
  2. Hand-picked factions were remembered for the campaign and came back when the player chose 1, 3 or 5 nearest rivals.
  3. A scan started in Simple mode could remove factions from an Advanced profile if the player switched modes meanwhile, and the faction list could open in Advanced.
  4. The folder chosen with "Find Attila" was not saved until the next choice or Start.
  5. The campaign scan at launcher start was skipped when the first check was already running.
  6. "I choose…" asked to load the campaign while a check or scan was still running. It now waits and then opens.
  7. The profile of Simple mode is now called `simple-mode`, so it cannot overwrite a player's own profile called `simple`.
- **Offline (Linux):** four new tests fail on the code before these fixes and pass now. Findings 3 and 6 were also clicked through in Chrome with a fake worker.
- **Not tested:** the real window, the real worker and a live campaign.

## 2026-12-23: Windows integration & offline verification of 2026-12-22 handoff on main (offline only)

- **Merged:** 27 files from `ATTILA_LLM_AI_2026-12-22.zip` onto `main` (`f8ba44d`, backup branch `backup/main-before-2026-12-22`). 21 files matched `HANDOFF/original/` (modulo CRLF/LF), 1 new file (`campaign_data/launcher/simple_mode.py`), 4 files cleanly 3-way merged via `git merge-file` (`.gitignore`, `ai_agent/faction_ai/memory.py`, `ai_agent/faction_ai/planner.py`, `tests/test_faction_ai.py`) without pulling in battle-branch changes, and `docs/agents/experiment-log.md` appended with only the 2026-12-22 handoff entries.
- **Windows offline suite (`python -m unittest discover -s tests -v`):**
  - Baseline on `main` before merge: 536 tests (534 OK, 1 pre-existing failure `test_system_prompt_is_byte_identical_across_changing_turns`, 1 pre-existing error `test_real_game_root_dry_run_if_installed` due to battle-branch `state_writer.dll` in game root).
  - After merge: 563 tests (561 OK, exact same 1 pre-existing failure and 1 pre-existing error; all 27 new tests pass, 0 regressions).
- **Windows launcher & dry-run checks (no game launch, no AI calls):**
  - `node --check campaign_data/launcher/web/app.js` passed (exit 0).
  - `model_catalog.newest_medium()` against real `campaign_data/launcher/model_cache.json`: `agy -> ('gemini-4-neon-medium', 'medium')`, `codex -> ('gpt-6.1-terra', 'medium')`, `claude -> ('sonnet', 'medium')`, `ollama -> (None, 'none')`.
  - Real `WorkerClient` subprocess (`worker.py`) + `WebLauncherController(ui_mode='simple')`: completed `check`, returned preflight checks, populated Simple rows/primary action, and switched Simple <-> Advanced cleanly while preserving the Advanced profile (`vanilla-agy`).
  - `run_live_test.py --dry-run` passed for `--world mk1212`, `--world vanilla`, and `--world lotr`.
- **Independent review:** caught one leaked battle-branch entry (`gold-only diplomacy deals fixed`) in `docs/agents/experiment-log.md`, which was removed; zero real code bugs found.
- **Pulled `origin/main` (Player2 PR #1, `faef149`) and wired Player2 into Simple mode & build:**
  - `model_catalog.newest_medium()` returns `(None, None)` for `player2` (uses the model picked in the Player2 app, no thinking parameter).
  - `simple_mode.py` adds `player2` to `AI_NAMES`, `CHECK_HELP`, `NO_AI_HELP`, not-ready hint, and `ai_note`; `build_release.py` adds `campaign_data.launcher.simple_mode` to `HIDDEN_IMPORTS` (`.venv_build` verified with PyInstaller 6.22.3 + `pywebview`).
  - Integrated offline suite: **585 tests, 584 OK, 0 failures** (only the same 1 environment error `test_real_game_root_dry_run_if_installed` from battle-branch DLL in game root).
- **Live check `verify_20261223_haiku`** (`run_live_test.py --world vanilla --fresh --turns 2 --factions att_fact_eastern_roman_empire --agent claude --model haiku --thinking low --imperial-mode hybrid`):
  - 2/2 End Turns completed (`41.36 s`, `52.68 s`; total wall `96.24 s`, avg held `22.5 s`), **18 valid orders, 0 rejected, 0 errors** (recruitment, construction, repair, movement).
  - Verified in `turn-audit.jsonl`: `quiet_cities` active on both T1 and T2 (Alexandria, Berenice, Oxyrhynchus, ... folded to `{key, name, x, y}`), `levy_pool` omitted, `upkeep_cost: 0` omitted.
  - Teardown: `auto_save.save`, `Quick Save.save`, `used_mods.txt` restored with `sha256_ok=True`, disposable save removed.
- **Not tested live:** interactive WebView2 GUI click-through at 960x720, Step-2/3 follow-up buildables (both turns finished in 1 step), `target_retreated` field-army chase, `stance_reset_before_attack_wait`, and a full `build_release.py` exe build run.

## 2026-12-23: late turn preparation is no longer dropped (offline only)

- **Problem (100-turn WRE/ERE run):** on 9 of 34 late ERE turns (T84, 88-91, 94, 98-100) the watcher continued without the `prepared` payload, so the model got estimated build options, no busy slots and no incoming offers. Attila then refused 46 of 57 constructions and all 15 repairs. On the other late ERE turns it refused 24 of 194 constructions.
- **Cause:** when the native turn takes longer than 2.15 s, `wait_for_faction_about_to_end_turn` probes the game. Lua answers that probe inside the same turn event, just before it runs the prep command. The watcher saw the right phase, found no prep result yet and went on without it.
- **Fix:** after such a probe the watcher waits up to 2 s for the prep result (checked every 40 ms). A failed preparation ends the wait at once. If nothing arrives, the turn continues as before and the log says so. Turns whose preparation is already there are not delayed. No Lua or DLL change.
- **Offline (Linux):** the new test fails on the old code and passes now. With real files and a preparation written 0.5 s after the probe, the old code loses it and the new code keeps it.
- **Not tested:** a live campaign. On those 9 turns the game was busy for another 0.5-0.8 s, so 2 s should be enough.

## 2026-12-23: one failed AI call no longer costs the turn or stops the launcher (offline only)

- **Problem:** any error from the AI app or the state reader threw away the whole turn, including the memory of orders already sent. In the launcher it also stopped the session. During a usage limit every turn failed again with the armies locked.
- **Retry:** a failed model call is repeated once, after 3 s, in a fresh session with the full context. Orders are never sent twice. An unanswered state request is repeated (see the next entry). If a later step still fails, the turn ends with what was already done and the memory is saved. A second failure after a court talk uses the plan made before it.
- **Usage limit:** `ai_agent/usage_limits.py` recognises the limit messages of Claude Code, Codex and Antigravity and reads the reset time. There is no retry. All factions on that AI app (or that model family, for a model-only limit) go to Attila's own AI: their holds are cancelled, so their armies move. At the reset time plus one minute the watcher takes them back from their next full turn, and the model's memory says which turns it did not play. Without a readable time the pause is 30 min. After two ordinary failures it is 5 min.
- **Scope:** `watch_turns(native_ai_fallback=True)` / `--native-ai-fallback`. The launcher uses it. Test and video runners do not, so they still stop on a failed turn.
- **Known limit:** in the turn that discovers the limit, that faction is already held and stands still.
- **Offline (Linux):** 17 tests in `tests/test_ai_unavailable.py` and one launcher test, with a fake AI app and a fake game. The rest of the suite gives the same results as before.
- **Not tested:** a real usage limit, a live campaign and the Windows window. To check live: after `clear_pending` the paused factions really move, and the AI takes over again after the reset.

## 2026-12-23: a state answer is no longer missed for 15 s (offline only)

- **Problem:** the three loops that wait for `state.json` (`run_turn.refresh_live_state`, `launch_continue.read_campaign_state`, `state_reader/read.py`) marked the file as seen before opening it. If Windows had it locked at that moment, the answer was never read and the wait ran to its limit. In the WRE/ERE run one read on T100 took 15.01 s and the next request was answered in 0.1 s. The other 602 reads took at most 0.22 s. The logs cannot prove that this was the cause.
- **Fix:** the file counts as seen only after a successful read. `refresh_live_state` also sends a new request every 3 s and accepts the answer to any of them. The limit stays 15 s. No Lua change.
- **Offline (Linux):** with a fake game and a file that is locked once, all three loops failed before and now read the answer on the next look (20-30 ms later). A lost request is repeated.
- **Not tested:** real Windows file locks and a live campaign.

## 2026-12-23: strategic plans are kept and the model is told what changed (offline only)

- **Problem (WRE/ERE run):** of 109 background strategy reviews, 32 were thrown away on arrival: 18 with "We already hold X", 13 because a named army was gone and 1 because a city had changed owner. The 18 came from army tasks such as "attack Vithericus north of Aquileia", which name our own city. The same check also retired stored plans every turn, and each retired plan started a new review at once: 59 of the 109 reviews.
- **Change:** no plan is rejected or retired any more. `strategic_plan.changed_since_plan` lists plain facts that differ from when the plan was made: ownership of the regions it names, required war or peace, and armies that no longer exist. The Strategist sees the same list. Attack tasks near our own city are no longer removed from the prompt. The model's own `current_goal` and `plan_notes` are dropped only when the Strategist asks for it.
- **Reviews:** they still run every 3 turns and after a lost or captured city, a new war, the end of all wars or the loss of an army of 6+ units (at most every 2 turns). A changed fact alone starts neither a review nor a follow-up step. By the turn snapshots this would have been about 59 reviews instead of 109.
- **Offline (Linux):** the saved plans of the run were replayed through the new code: none is lost. Two tests cover the list and the attack near our own city.
- **Not tested:** a live campaign, and whether the model plays better with a plan that is up to 3 turns old plus the list.

## 2026-12-23: letters between courts are written with complete data (offline only)

- **Problem (WRE/ERE run):** 23 letters in 18 turns said that trade had lapsed although it stood, one court denied owning Dyrrhachium, and courts wrote that a destroyed army "no longer answers".
- **Causes:** a mid-turn state request asked for full data only for the acting faction and the player, so the court that answers had no trade list. Calm cities of large realms were sent only as a count. The answering court's memory is from its own turn, so an army lost since then was missing without a reason.
- **Fix:** every state request now names all AI courts of the session. `calm_interior_regions` lists the city names. A lost army is written to `milestones` with its last battle, for example "Lost Sextus Gurges's 20-unit army near Aquileia; last battle: decisive defeat against Ybor (Alamans)"; the answering court gets the same line. The battle comes from the game's own events.
- **Size:** the city names add about 375 bytes to a reply prompt of about 25,400 bytes (at most 562).
- **Offline (Linux):** replayed on the run's snapshots. The new line names the last battle for 46 of 56 lost armies; the other 10 have no battle event. One new test.
- **Left alone:** letters that announce an order which is refused afterwards, and memory after a repeated turn.
- **Not tested:** a live campaign.

## 2026-12-23: entering an own city always uses the game's own order (offline only)

- **Problem (WRE/ERE run):** `join_garrison` was sent only within 6 tiles of the city. From farther away the army got the city's coordinates. It cannot stand on that tile, so it stopped beside the city, often on the far side: WRE sent army 847 to Salona on every turn from T13 to T25 and it jumped between (369, 415) and (381, 408). Seven such cases cost 32 army turns.
- **Evidence for the order:** near the city it worked as a second attempt in 88 of 90 cases and as the first order in 65 of 73.
- **Change:** `enter_settlement`, and a `move_army` aimed at an own city's tile, send `join_garrison` from any distance. Coordinates are sent only if the army did not move at all. An army that is on its way gets no second order that turn.
- **Trade-off:** the game now chooses the route, so our detours around enemy zones of control are not used for this order.
- **Offline (Linux):** one test covers the order from about 170 tiles, the fallback and an army on its way.
- **Not tested, needs a live game:** whether Attila accepts `join_garrison` from 8, 15 and 40+ tiles, and whether an army that needs several turns keeps marching. If it does not, the fallback keeps the old behaviour and `retry_method: settlement_coordinates` shows in the movement log.

## 2026-12-23: the same-turn army lock is removed (offline only)

- **Problem (WRE/ERE run):** an army that had moved or attacked in an earlier step was refused every further move, city entry, hold or attack that turn unless a new enemy, a battle or a stuck move had been seen. 39 orders were refused this way. In 30 of the 32 cases with a movement reading the army had 25-100% of its movement left. 18 of the 39 wanted to enter an own city.
- **Change:** `locked_committed_orders` and its exceptions are gone. The game's movement points and the existing `can_move` check are the limit. The follow-up prompt still lists `committed_orders` and says that an army with movement left can take a new order. An identical `move_army` to the same tile in the same turn is still refused.
- **Trade-off:** the lock was added because a model sometimes took back its first move. That can happen again, and so can moving a supporter away. Watch both in the next run.
- **Offline (Linux):** the test that expected the refusal now expects the second move to pass.
- **Not tested:** a live campaign.

## 2026-12-23: far city attacks stay attacks, and the one-turn radius is 37 tiles (offline only)

- **Why armies died in the open (WRE/ERE run):** 32 field armies of 10+ units were destroyed in the open by an enemy attack. 22 of them stood there after an order that did not complete: 13 attacks without a battle, 7 that did not get into an own city and 2 city attacks that our code had turned into a walk. In some of the 13 the target may have retreated.
- **Far attacks:** `attack_settlement` from more than 30 tiles (or a path over 35) was replaced by a `move_army` to a tile near the city. That happened 47 times and the game refused the tile 10 times, for example Abundatius against Verona on T72. He then stopped between the cities and was destroyed, and Mediolanum fell. `_stage_long_range_attack_settlement` is removed: the attack goes to the game from any distance, as entering an own city already does. In the same run 12 attacks from more than 30 tiles had gone out unchanged. 3 armies did not move, and one took its city from 44 tiles.
- **Radius:** `THREAT_1TURN_RADIUS` 30 -> 37 tiles, a full turn on open ground. 82% of 354 attacks on the two empires came from within it, 68% from within 30. Replayed on the snapshots, the warning on our own armies covers 27 of the 74 that were attacked instead of 20, and is shown for 168 of 1,807 army turns instead of 96. 42 tiles would add one more hit and 46 more warnings. Prompt size does not change (+33 bytes).
- **Offline (Linux):** `tests/test_long_range_attack_staging.py` now checks that the attack order is kept at 20 and 60 tiles.
- **Not tested, needs a live game:** what the engine does with an attack that needs more than one turn.

## 2026-12-23: own cities show their real garrison (offline only)

- **Problem:** the game's `garrison_unit_count` is the size of a field army standing in the city. The briefing passed it on, so Mediolanum showed 20 on T72 although 6 units stay when the army leaves. In the WRE/ERE run 399 of 732 own cities with an army inside showed the army's size.
- **Change:** `our_faction.regions[].garrison_unit_count` is the static garrison from the unit lists when the two numbers differ. Foreign cities are unchanged: there the higher number is the safer estimate, and armies inside are listed separately.
- **Offline (Linux):** replayed on the snapshots, 1 of the 732 still equals the army's size (Alexandria, T1). One new test.

## 2026-12-23: independent review of the day's changes (offline only)

- A fresh Opus agent that did not write the code reviewed everything changed since the 2026-12-22 package. It found four problems, none of high severity. All were confirmed and fixed:
  1. `changed_since_plan` called an army lost when only its general had changed (the army keeps `force_cqi` and gets a new `cqi`). It now says who leads it, and its task stays in the prompt.
  2. During a usage-limit pause a second faction that the game was already holding was dropped from the watch list. It is now kept and released normally. Whether this could have frozen the game is not known.
  3. `committed_orders` kept an army's first move after it got a second one. The latest order is listed now.
  4. The texts "5-hour limit reached" and "out of extra usage" were not recognised as usage limits.
- **Offline (Linux):** new tests for 1, 2 and 4 fail on the reviewed code and pass now.
- **Open checks for a live game** are listed in `PROVJERE_WINDOWS.md`. The owner decides when each one is done.

## 2026-12-23: Windows live verification of 2026-12-22 & 2026-12-23 fixes on main

- **B1 (`join_garrison` from afar, Vanilla ERE T1 disposable `AI_VANILLA_AKSUM.save`):** verified live — `Vindonius` at `24.8` tiles -> `att_reg_asia_cyzicus` (`moved=24.8`, `dist_after=0.0`, `in_settlement=True`); `Anicius Probinus` at `41.1` tiles -> `att_reg_aegyptus_oxyrhynchus` (`moved=41.1`, `dist_after=0.0`, `in_settlement=True`).
- **B2 (`attack` on city >30 tiles, Vanilla ERE T1):** verified live — `Flavius Abundatius` at `72.7` tiles -> `att_reg_osroene_nisibis` (`moved=50.6`, `dist_after=23.3`, `ack_ok=True`).
- **D4 (`set_stance DEFAULT` + attack via `executor.submit_batches`, Vanilla ERE T1):** verified live for all three stances — `MARCH` (`0.266 s`, `moved=45.3`), `SET_CAMP` (`0.250 s`, `moved=54.6`), `MUSTER` (`0.266 s`, `moved=32.0`), all ended in `DEFAULT` and marched toward their targets.
- **B6 (own-city static garrison & 37-tile radius, Vanilla ERE T1):** verified live — 37 own cities updated from raw `0` to static garrison (`3`), `THREAT_1TURN_RADIUS=37.0`.
- **D1 (follow-up buildables, 4-turn `claude / haiku / low` on ERE):** verified live — 3 of 4 turns ran 2 steps with `build_or_repair_retry`, 55 valid orders, 0 `not in build_options` rejections, 0 errors.
- **B4 (usage-limit pause & resume, 0-LLM `watch_turns(native_ai_fallback=True)` on ERE+WRE):** verified live — injected `ModelUnavailableError` ("5-hour limit") on ERE T1 -> emitted `ai_unavailable` for both factions, cancelled WRE's T1 hold (`clear_pending`), 3/3 End Turns completed with zero freeze, emitted `ai_available` after pause expiry and resumed both ERE and WRE on T2 and T3.
- **A2 (`raise_army` + `recruit_units` fixed in `executor.py` and verified live):** `submit_batches` now strips inline `recruit_units` from immediate `raise_army` calls (avoiding Lua's same-tick recruit before `MUSTER` applies), sends `set_stance MUSTER` for the returned `character_cqi`, waits for `MUSTER` via `_submit_recruitment_after_muster`, dispatches `recruit_unit`, and populates `return_value.recruited`. Verified live on Vanilla ERE T1 (`submit_batches` completed in `0.484 s`: `raise_army` `ok=True`, `2/2` `att_rom_cohors` queued `ok=True`); new unit test `test_raise_army_recruit_units_waits_for_muster_before_recruiting` passes.
- **A1 (multiple `cm.attack()` calls in one batch dropped earlier attacks — fixed in `executor.py` and verified live):** reproduced on disposable `video/wre_opus_ere_sonnet_100t/checkpoints/autosave_after_turn_066.save` (WRE T65, 3 attacks: `879`, `1613 -> Pompaelo`, `1593`): sending all 3 in one batch left `1613` unmoved at `(140,367)` (`mp=0`, Pompaelo unchanged) while `1593` moved; splitting to 1 `attack` per immediate batch (`ATTACK_BATCH_GAP_S = 0.35`, bundle-excluded) in `executor.py` executed all 3 in `0.813 s`, with `1613` marching `18.4` tiles to `(131,383)` and capturing Pompaelo and `1593` marching to `(193,523)`. New unit test `test_multiple_attacks_are_split_into_separate_immediate_batches` passes.
- **C1 (ruins & rebel-held cities — live-verified engine order + implemented):** live 0-LLM probes on disposable `autosave_after_turn_066.save` (WRE T65) confirmed `attack_settlement` captures rebel-held `att_reg_lugdunensis_lugdunum` (`gar=20`) and resettles empty ruin `att_reg_pannonia_sopianae` (`gar=0`, `33.1` tiles, `MoveOrderMgr::AttackGarrison`, army `str 100 -> 50%`, `in_settle=True`, no popup). `briefing.py` now adds unlisted nearby `rebels` regions to `notable_factions` (with `is_ruin: true` when `garrison_unit_count == 0`), `planner.py` adds a 1-line factual ruin note when present; unit test passes.
- **C2 (`rebels` pseudo-faction exported safely in `state_reader/scripting.lua` — live-verified on T55 & T60):** Attila's `world:faction_list()` omits `"rebels"` and calling diplomacy/attitude/CAI methods on it crashes with `0xc0000005`. `state_reader/scripting.lua` now locates `"rebels"` via `region:owning_faction()` outside `active_ifaces` and exports only its safe `regions`, `characters`, and `forces` (no diplomacy queries); `briefing.py` marks empty rebel ruins with `is_ruin: true` and sets `relation: "at_war"` in the main loop too. Verified live (0-LLM) on disposable `autosave_after_turn_056.save` (T55) and `autosave_after_turn_061.save` (T60): exported 33–34 rebel regions and real rebel armies (`cqi=1879` 4u raiding Eboracum, `cqi=1805` 13u besieging Augusta Treverorum, `cqi=1906` 16u in Lugdunum, `cqi=1321` 13u in Carthago Nova), automatically firing `rebel_army_present: true`, `threatened: true`, and `raiding_home_soil: true` with zero crashes; unit test `test_exported_rebels_faction_flags_rebel_army_present_and_marks_ruins` passes.
- **C3 (cheaper court talks & leaner prompt memory — implemented offline):** same-session `build_court_followup_prompt` omits `draft_orders` and accepts `{"keep_draft": true}` (fresh-session retry still includes the draft); `memory_for_prompt()` omits `locked_slots`, trims routine build/recruit echo lines + `0x...` pointers from `last_order_results.succeeded`, and strips routine receipt boilerplate from older `recent_history` entries (keeping the latest turn verbatim); unit tests pass.
- **Teardown:** every run restored `auto_save.save`, `Quick Save.save`, and `used_mods.txt` with `sha256_ok=True` and removed the disposable save.

## 19 December 2026 — Battle order formats with a real model (offline, no game)

`python -m ai_agent.battle_ai.prompt_bench --reps 7` (Claude Code CLI `haiku`, `--effort low`, stateless `claude -p`, fixed system prompt). Three situations: mid-fight and opening (test fixtures, versus spec units), Ravenna (real `battle_state.json`, defenders). Same ASCII picture per format (`battle_prompt.py`); `cells` and `draw` add column/row numbers. 21 calls per format, 0 CLI errors. Times are the CLI's `duration_api_ms`. Replies: ignored `battle_bridge/runtime/prompt_bench*.jsonl`. No game was launched; nothing was executed.

| Format | Fully valid | Median / max s | Median output tokens | Notes |
|---|---|---|---|---|
| `dirs` (`A move NE 100`) | 19/21 | 2.9 / 6.9 | 328 | bad lines: `D shooting`, `A,B,C hold position` |
| `cells` (`A to 12,05 run`) | 18/21 | 3.5 / 5.3 | 431 | bad: `D,E wait`, `ammo hold`, `to 05,08 walk` |
| `draw` (model redraws the map) | 13/21 | 9.6 / 16.5 | 2164 | grid shape kept 21/21, enemies never moved; Ravenna 7/7 moved nothing, 2 added prose |

- Without `--effort` (default): `dirs` 4.2 s, `cells` 4.8 s median (12 calls each), slower than low.
- Most output tokens are thinking: the visible orders are ~60 tokens.
- Several replies ordered the same unit twice (`A,B attack d` then `A,B,C form line ...`): the executor needs a rule (last order per unit wins).
- Order quality was not scored automatically. Samples: cells put the cavalry on exact flank cells in the opening; dirs used short relative steps (`move N 40`).

## 19 December 2026 — Simple ASCII loop, live: cells vs directions (vanilla, haiku low)

`python -m ai_agent.battle_ai.run_ascii --format cells|dirs --launch battle_bridge/specs/ascii_field.json` (new spec: Catalaunian Plains, ERE 8 units vs Vandals 8, skip deployment). Every ~3 s: whole battlefield as ASCII (`battle_prompt.py`) -> one stateless `claude -p` call (haiku, `--effort low`) -> order lines (`line_orders.py`, last order per unit wins) -> `client.send_many`. The model commands alliance 1; the Vandals are the native AI. Battle speed 1 throughout. Two launches, each stopped by its own run, protected files `unchanged` both times. Logs: ignored `battle_bridge/runtime/ascii_cells.jsonl`, `ascii_dirs.jsonl`.

| | cells (`A to 12,05`) | dirs (`A move NE 100`) |
|---|---|---|
| Rounds / median model time | 119 / 2.9 s (max 6.3) | 128 / 3.3 s (max 7.5) |
| Order lines accepted / rejected / refused by game | 487 / 18 / 0 | 605 / 2 / 8 (last round, army routing) |
| First enemy seen / first losses | tick 216 / 346 | tick 84 / 229 |
| Standing at tick ~479 | 977 v 1007 | 956 v 887 |
| End | time limit 480 s (fight under way; kills 28 v 217 against us) | our army routed at ~556 s (kills 213 v 681 against us), results screen closed Attila |

- **Control works.** Units moved, attacked and formed on every reply; the parser rejected invented verbs (`walk`, `hold position`).
- **Formations: chosen, never held.** The model used `form` 102 / 99 times (line, archers_back, archers_front), but re-issued them almost every round. Each re-placement moved a unit's target a median 40 m (cells) / 39 m (dirs). A placement survived 12–25 s only 2 times (cells) and 0 times (dirs), so placement accuracy could not be measured live. Many replies contradicted themselves (`all form archers_back N` then single moves, or `all halt` last).
- **Tactics seen:** cavalry scouting early (both), the two enemy cavalry units destroyed (dirs), several units focused on one target (both). **Mistakes:** engaged units ordered to walk away (rout cascade in dirs), infantry chasing a fleeing 20-man cavalry unit while the berserkers (237 kills) went unanswered, archers kept moving (moving units don't shoot): our sagittarii made 28 kills in dirs against ~180 by the enemy archers.
- One battle per format: the difference between formats is smaller than the behaviour problems both share.

## 19 December 2026 (later) — ASCII loop with order memory: haiku low vs Sonnet 5.5 low (live)

Same spec (`ascii_field.json`, native-AI Vandals). New: fixed 20 m numbered map centred on our army (40×24 cells), each own unit shows its current order, a `PLAN:` line kept between calls, one order per unit per reply (first counts), repeats of the current order not re-sent, orders to routing units refused, `walk`/`hold` accepted; formations removed from the prompt. Logs: ignored `runtime/ascii_haiku_v2.jsonl`, `ascii_sonnet55.jsonl`. Protected files `unchanged` after both.

- **haiku low** (`--model haiku`): 267 rounds to the 900 s limit, median ~2.5 s. Built its own line unit by unit, then held it: plan "hold line, let the enemy close into range" from ~370 s on. The native AI also held ~530 m north. **No contact, 0 losses either side.** Repeats were caught (many rounds `sent 0, unchanged 8`).
- **Sonnet 5.5 low** (`--model claude-sonnet-5-5`): ~1.2 s per reply (87 output tokens on the offline check vs haiku 439). Same plan ("let the enemy come to us"); stopped by hand at 613 s, 0 losses. The user watching saw units walking back and forth: per unit the model alternated `to <cell>` and `halt` every 3–9 s (546 commands, 293 move / 253 halt, 6.8 per unit per minute). Halt stops a unit short of its cell, the next prompt shows it not in place, the model sends it again. The repeat filter treats halt and move as different orders.
- The prompt never states the goal (win by killing or routing the enemy); both models chose to wait, and so did the native AI.
- With the map centred on our army, an enemy ~530 m away is off the map (listed only).
- Stopping the run by hand skipped its cleanup; Attila had already exited with the stopped process tree; protected files verified `unchanged` by hand.

## 19 December 2026 (evening) — ASCII loop, haiku low as attacker (live)

`python -m ai_agent.battle_ai.run_ascii --model haiku --role attacker --label haiku_v3 --launch battle_bridge/specs/ascii_field.json --max-battle-s 900`. Changes since the standoff runs: no halt for the model, goal line `GOAL: kill or rout the enemy army. You attack.`, map cells 20/40/80/160 m so both armies fit, map stays put until a unit leaves it. One launch; Attila closed via the results screen; protected files `unchanged`. Log: ignored `runtime/ascii_haiku_v3.jsonl`.

- 83 rounds, median model time 4.1 s (max 7.5). 309 order lines accepted, 17 rejected, 0 refused by the game. 2.2 commands per unit per minute (13–14 in the first two runs).
- The army advanced at once (enemy seen at 22 s, first losses at 89 s); archers were set on the enemy archers, the cavalry went round the east flank at them.
- **Lost at 396 s:** we broke with 246 of 1200 men (0 standing); the Vandals kept 442 of 1040. Kills: ours 354, theirs ~800. Biggest drop 1127 -> 800 men between 140 s and 171 s. The enemy raiders (208 kills) and berserkers (265) did most of it; our sagittarii ended with 9 and 3 men (5 kills together), our cavalry was destroyed.
- Rejected lines were mixed syntax: `A to 20,09 move`, `H run to 19,10`, `B to 17,04 attack f`, `A,B,C,D,E hold`, and `</br>`.

## 19 December 2026 (night) — haiku low attacker with game facts, "fighting" and "coming" (live)

Same spec and command as the evening run (`--label haiku_v4`). New in the prompt: five GAME FACTS lines; per unit `fighting b,c` (centres within 40 m) and `coming: g 60m` (enemy moving >= 2 m/s within 30° of that unit, <= 200 m; only the unit it heads for). The user ended the battle by hand at ~804 s; protected files `unchanged`, Attila closed. Log: ignored `runtime/ascii_haiku_v4.jsonl`.

- 128 rounds, median model time 4.2 s (max 11.4). 478 order lines accepted, 18 rejected, 0 refused. 1.6 commands per unit per minute.
- **Clear win on the field:** 753 of 1200 men standing vs 75 of 1040. Our units killed 814, lost ~450 (enemy kills 168 plus routed and fled men). Our archers ended with 85 and 66 men and 90 kills (5 kills, both units wiped, in the evening run). Our cavalry was lost.
- Plans named flank attacks ("D and E hit archers e from the flank", "melee circles west to hit f's flank") and focused one target at a time.
- **Why it did not end:** the enemy warlord (49 men) and one spear unit (26 men) were not routing. They stood ~1000 m south-east, out of sight, last seen 310 s earlier. The model kept the whole army on a routing archer unit with 3 men. No unit went to look for the two hidden ones, and the cavalry that could have scouted was dead. The user could not find them either and ended the battle.
- One reject was `E move NE 0` (distance 0).

## 19 December 2026 (late night) — haiku low attacker on very hard, all non-hiding enemies shown (live)

Same spec and command (`--label haiku_v5`). Changes: game prefs `battle_difficulty -2` (very hard; not checked from game readback that command-line battles use it); enemies are shown unless the game reports them `is_hidden` and unseen; "Scout to find them" removed. The user ended the battle at 404 s (bad play; the win came from stronger Roman units). Protected files `unchanged`, Attila closed. Log: ignored `runtime/ascii_haiku_v5.jsonl`.

- 72 rounds, median model time 4.3 s. 12 lines rejected, 0 refused by the game. **But attacks on out-of-sight enemies did nothing** (as on 17 Dec): the bridge accepted `A attack f` at 2 s, yet A stood idle 606 m away until it got a `to` order at 63 s. The whole army lost ~60 s.
- **Ended by the user at 404 s**; the game reported `winner` alliance 1 (the UI `results_flag` read `loser`). Standing 428 of 1200 vs 345 of 1040; men left 440 vs 474. Every enemy unit routed except both archer units (155 and 157 men, never engaged) and the moorish cavalry (33).
- Opening: infantry ordered straight at the enemy at 2 s. Cavalry swung wide east alone ("cavalry hits the enemy's east flank"), attacked archers e at 76 s, was caught by raiders g and moorish cavalry h at 105 s and routed at 137 s with 35 of 80. Our sagittarii routed with 9 and 3 men.
- 7 of 12 rejects were `H run to 24,04` (the prompt syntax is `H to 24,04 run`).
- **Why archers and cavalry went in:** both were given `attack e`, an enemy archer unit ~600 m away behind the enemy infantry. The game walks the unit toward the target until in range, so our archers walked 480 m into the enemy spears (still 2240 arrows at 142 s, nothing shot) and were caught at 148-175 s; the cavalry rode to the enemy rear and met both enemy cavalry units. The prompt does not say what `attack` does with a far target or what a missile unit's range is.


## 19 December 2026 (late night) — engine group formations probe (live, no LLM)

`ascii_field.json`, our 8 units as one controller (`1.1.*`). For each key: `formation <key>`, 2 s, one group `move` 150 m east/west (run), read positions after 70 s. Probe script in the session scratchpad; log ignored `runtime/formation_probe.log`. Protected files `unchanged`, Attila closed.

- All replies `ok`. Shapes after the move, as depth x width around the centre: `single_line` 169 x 126, `column` 101 x 141, `triple_line_missile` 107 x 151, `wedge` 81 x 143, `mis_heavy_centre` 87 x 153, `skirmish` 71 x 149. From `column` on, the unit layout is the same (mirrored with the move direction): the key changes nothing. A single group `goto_location` collapses the army into a clump; our per-unit `move` offsets are what keeps a shape.
- `is_moving` stayed true for some unit after 70 s in every step.
- `missile_range` live: sagittarii 150, legio comitatenses 80 (javelins), equites promoti 80, palatina guards and spears 0.

## 19 December 2026 (late night) — mirror battle, haiku low, persona prompt (live, stopped at 44 s)

`ascii_mirror.json` (same 8 ERE units v WRE, native AI enemy), `--role attacker --persona --label mirror_persona`, very hard prefs, `form` back in the prompt. The battle ended at 44 s with 1200 v 1200 standing (results popup; `winner` 1, flag `loser`), apparently closed in game by the user. Protected files `unchanged`. Log: ignored `runtime/ascii_mirror_persona.jsonl`.

- 11 rounds, median 3.0 s. No enemy was seen in 44 s.
- The model marched the army **south, away from the enemy** (the enemy deployed north; nothing in the prompt says where it is), and sent the cavalry alone to scout south/south-east.
- `form` used 6 times, but re-issued with new cells and facings (S, then E) every few rounds; units never settled.
- Rejects: `H run to 30,18`, `F,G move N 0`, `F,G attack`. The last round's 8 commands timed out as the game closed.
- The user stopped it because formation orders were sent again every round. Two causes in our code: (1) a repeated `form` was never counted as unchanged (`same_order` matched only `move`), so the identical `form line 20,13 S` at 20 s was sent again; (2) facing S mirrored the line, so the west unit was sent to the east end and units crossed each other; after 18 s they had moved ~20 m, and the model kept adjusting cell and facing. Fixed offline: same position and facing = unchanged; slots are given by each unit's current side (no crossing).

## 19 December 2026 (night) — mirror battle, haiku low, persona, formations that wait (live)

`ascii_mirror.json`, `--role attacker --persona --label mirror_persona2`, very hard prefs. New since the stopped run: every move runs; `form` units run and take no new orders until all are within 25 m of their place (max 60 s); "Enemy army deployed about N m DIR of your army" while no enemy is visible. Stopped at the 480 s limit; protected files `unchanged`, Attila closed. Log: ignored `runtime/ascii_mirror_persona2.jsonl`.

- **Lost on the field:** 356 of 1200 standing vs 538 of 1200 at the stop. Our A, C, D routing; their c, f, h routing. Their guards (157 of 160) were cutting into our archers at the end.
- 101 rounds, median 4.0 s (max 7.2), median 694 output tokens. 136 commands sent in 480 s.
- **Passive for 250 s:** the deployment line worked (the army faced and moved north), but the plans were "hold the line and let the enemy come to us" despite "GOAL ... You attack"; the native AI defender stayed idle ~400 m away. First melee at 256 s.
- **Formations:** 30 `form` lines; 38 order lines refused with "still forming". The model kept placing new lines at new rows (05, 11, 17, 14, 12), so the army spent most of the first 200 s forming. A unit ran ~3 m/s while forming (124 m in 41 s). At 206 s attacks on enemy archers 180 m away were refused because the units were still forming.
- 20 rejects were prose sentences ("No new orders this tick. ...", one 600-character reasoning paragraph); `X hold`/`stay` lines too.
- Bug found: `all form ...` with every unit forming gave an empty reason `()`; fixed offline.

## 20 December 2026 — mirror battle, haiku low, plain prompt (live)

Same spec, no persona (`--label mirror_plain`). Also new since the persona run: generals marked `(GENERAL)` from the battle XML (both sides), fact "Losing the general lowers the morale of the whole army", and "if nothing should change, reply with the PLAN line only". So it is not a clean persona-only comparison. Stopped at the 480 s limit, battle undecided; protected files `unchanged`, Attila closed. Log: ignored `runtime/ascii_mirror_plain.jsonl`.

- **Ahead at the stop:** 630 of 1200 standing vs 362 of 1200 (persona run: 356 v 538 behind). Enemy archers f and cavalry h gone, archers g routing; our spears B routing. Standing 1166 v 1120 at 250 s, 1117 v 706 at 300 s, 679 v 395 at 450 s.
- Still passive early: "hold ... let the enemy close" from ~90 s to 108 s; first melee at 228 s (persona 256 s). It advanced on its own at 111 s and 153 s, then charged the enemy archers with melee (185 s) and later put D and E on the enemy general.
- 107 rounds, median 3.7 s, median 491 output tokens (persona 694). 95 commands sent. 68 replies were the PLAN line only; 0 prose rejects (persona 20). 5 `form` lines (persona 30), 8 "still forming" rejects (persona 38).
- Rejects left: `X hold position`, `F,G move to 23,15`, `C,D,E,A,F,G,H all`, `</br>` x2.
- Cavalry: plan "cavalry swings wide to hit the archers' flank", but the order was `H attack f` on archers ~315 m away behind the enemy line. The attack took the straight path: H hit spears c at 228 s and from 239 s showed "fighting" with 5–7 enemy units at once (a,b,c,d,e,f,h), 80 -> 50 men by 325 s. ("fighting" lists every enemy centre within 40 m, so it overstates real contacts in a crowd.)
- Archers: `attack f` from 186 m: they walked into range and shot (2240 -> 1744 arrows by 298 s), then turned on the incoming cavalry h when it showed `coming: h` and helped rout it.
- Melee: all five melee units were sent at the enemy archers f and g at 185 s, through the enemy line.
- After the stop at 480 s the default `--max-battle-s` was removed (no limit; the game ends at 1800 s).

## 20 December 2026 — mirror battle, Sonnet 5.5 low, plain prompt (live, stopped at 224 s)

`--model claude-sonnet-5-5 --thinking low --label mirror_sonnet`, no time limit. New: fact "Move and attack orders go in a straight line, through anything in between"; goal "You are the attacker in this battle, the enemy is the defender". Stopped at the user's request (TaskStop on the runner); Attila was already gone with the process tree; `llm_battle_mods.txt` removed, protected files `unchanged`.

- 74 rounds, median 1.4 s, median 52 output tokens. 16 commands in total, all in the first round (`form line` + cavalry to the flank).
- From 5 s on every reply was the PLAN line only: "Hold the line at row 15 and let the enemy come to us ... No changes this turn", repeated word for word from ~150 s. The enemy (native defender) stood ~300 m north. 1200 v 1200 at 224 s.
- The `YOUR PLAN` line echoed back each prompt seems to lock the plan in; the goal line alone did not move it.

## 20 December 2026 — mirror battle, Sonnet 5.5 low, "nothing happens until you attack" until first clash (live)

`--label mirror_sonnet2`. New: attacker goal adds "The defender stays where it is and waits for you: nothing happens until you attack." until any own unit is within 40 m of a visible enemy (then dropped). Attila closed at 325 s (by the user); protected files `unchanged`. Log: ignored `runtime/ascii_mirror_sonnet2.jsonl`.

- 94 rounds, median 1.7 s, median 71 output tokens; 135 commands; 50 PLAN-only replies; 1 prose reject; 3 `form` lines.
- The line worked for the advance: formed, advanced from ~50 s, attack orders at 116 s (melee at the enemy archers g and f, cavalry wide east). The native defender came forward when we closed in; first melee 178 s.
- **Lost badly:** 279 v 970 standing at 325 s. 1199 v 1180 at 178 s; 974 v 1148 at 196 s; D routed at 196 s (159 -> 58 men in 18 s).
- In contact it re-targeted melee units every few seconds: A was ordered g (116 s), a (173 s), c (178 s), b (182 s); C, D, E also switched (f -> c/d/e). Meanwhile enemy cavalry h and the enemy general a joined on C, D and E (D "fighting a,b,c,d,e,h"). Our cavalry H sat idle on the east side 24,08 from 129 s to 182 s and only went for h at 196 s. The enemy general (palatina guards) kept 159 of 160 men.
- Very hard gives the native AI side stat/morale bonuses, so the mirror armies are not equal in this setting (not measured).

## 20 December 2026 — mirror battle, Sonnet low orders + Sonnet medium background planner (live)

`--model claude-sonnet-5-5 --thinking low --planner-model claude-sonnet-5-5 --planner-thinking medium --label mirror_planner`. Planner: starts once every enemy unit is in sight, then every 40 s of battle time and once after the first clash; writes PLAN + per-unit tasks in words, shown as `GENERAL'S PLAN`; the order model replies order lines only. Fact added: "A unit in melee fights whatever is next to it. Changing its attack target makes it turn and walk away from that fight." Battle decided at 474 s; protected files `unchanged`, Attila closed. Log: ignored `runtime/ascii_mirror_planner.jsonl` (planner calls as `kind: planner`).

- **Lost at 474 s** (`winner` 2): 0 standing (441 men left, all routing) vs 496 standing.
- 131 order rounds, median 2.2 s, 118 output tokens; 137 commands. 11 planner calls, 2.6–8.6 s each, 0 errors.
- Plans were concrete and mostly sensible: "move the line up together, charge only when everyone is at row 13, so no unit arrives alone"; at 176 s "C is pinned by b and c, so A and B hit b in the flank"; later focus on the weakest enemy unit and keep the cavalry out after it was down to 17 men. The opening target was still the enemy archers.
- **Ahead for most of the fight:** 1142 v 986 at 210 s, 1011 v 797 at 270 s, 729 v 624 at 390 s, 452 v 444 at 418 s.
- **Collapse 418–452 s:** the enemy general a and fresh legion d (plans kept saying "do not chase a") hit our tired D and E; D routed at 409 s, E at 418 s. The 412 s plan then told our general A to "attack h ... move south, away from a ... hold at 12,13". A, in melee with a, d, e, was ordered to walk out (`A to 12,13` at 429 s and 438 s), lost 79 -> 41 men and routed at 449 s; the whole army broke within 6 s (standing 408 -> 31).
- F, G and H were part of the opening `form line` of all 8 units and stayed locked "still forming" from 47 s to 89 s (18 refused lines) while the infantry finished.

## 20 December 2026 — mirror battle, planner gives orders + review fixes: first win on very hard (live)

Same command as `mirror_planner` (`--label mirror_planner2`). Changes since: map ignores routing units and plan cells are re-pointed if the map moves; rows show `at 19,10` and `(-24 men, +3 kills in 20s)` for own and enemy units; current order shows `(since Ns)`; `A,B face E`; formation lock per unit; planner replans on any new rout; the planner replies PLAN + order lines that are sent at once, shown to the 3 s model as `GENERAL'S PLAN ... Orders given: ...`; with a plan the 3 s model is told the orders are given and to change one only where the situation changed. Battle decided at 468 s; protected files `unchanged`, Attila closed. Log: ignored `runtime/ascii_mirror_planner2.jsonl`.

- **Won** (`winner` 1, `results_flag` `default`): 481 standing (512 men) vs 0 standing (205 men). First LLM win in the very hard mirror battle.
- Standing: 1109 v 1042 at 210 s; 800 v 987 at 240 s (our spears B routed at 241 s); 898 v 878 at 270 s; 745 v 538 at 330 s; 490 v 389 at 420 s; 481 v 116 at 450 s.
- Our general survived (72 of 160, fighting to the end); the enemy general a was down to 57 and their army broke around 440–460 s.
- 21 planner calls (2.8–8.0 s), 39 commands from the planner; the 3 s model sent 73 commands (previous battle 137) and answered `wait` 100 of 135 rounds; median 1.9 s, 91 output tokens.
- Plans: at the clash (201 s) "retargeting each unit onto the enemy it is already fighting, to stop them turning their backs"; cavalry H intercepted the enemy cavalry h (routed ~260 s), then hunted the enemy archers in the north, then charged legion e in the rear (408–439 s; H +38 kills in 20 s at the end); melee and archers focused the enemy general a from 326 s.
- Still: attack target changes per unit 7–12 over the battle (mostly planner refocusing); opening again aimed the infantry at the enemy archers (165 s plan kept it); 4 prose lines rejected.
- One battle only: not yet evidence of a reliable win.

## 20 Dec 2026 - mirror_planner3 (very hard, sonnet low officer + sonnet medium planner) - INVALID
- New since planner2: defender "nearby units charge what comes close" fact; "fighting e 12m, b 19m" list.
- Stood ~70 s in formation at row 13 (planner at 125 s deferred the attack to its next plan).
- 170 s planner again sent infantry at the enemy archers (they stood in front of their infantry).
- Cavalry H routed ~241 s (2 men left).
- Claude usage limit hit at 257 s: no LLM orders after that. Battle ended 350 s, 912 v 885 standing,
  bridge winner 1 but results flag "loser". Not a valid result. Protected files unchanged.

## 20 Dec 2026 - mirror_planner4 (same setup as planner3) - WON
- Winner 1 at 468 s: 595 v 0 standing (results flag default). Protected files unchanged. No usage-limit errors.
- Standing: 1023 v 1079 at 213 s, 864 v 983 at 242 s, 884 v 838 at 268 s, 702 v 667 at 350 s, 625 v 317 at 437 s.
- 21 planner calls; officer 120 rounds, 64 "wait", 102 commands.
- 138 s: officer (not planner) sent all infantry + cav at enemy archers f,g right after the line reached row 12
  (same as planner2 at 140 s; planner3 did it from the planner at 170 s).
- Cavalry lost again: officer sent H at spears c (175, 195 s); routed ~226 s. Enemy cav h also killed.
- From 208 s A,B (general + spears) on enemy general a: a routed ~276 s, again ~362 s. Our general survived (43 men).
- Spears B 274 kills; archers F,G 63 + 51 kills, never touched.
- 111 attack target switches (80 officer, 31 planner); only 4 pulled a unit off an enemy within 20 m (planner2: 6).
- planner3 (invalid run) showed officer and planner reversing each other within seconds (209, 216/226, 236/241 s).

## 20 Dec 2026 - mirror_planner5 (same setup as planner4 + order progress / "in the way") - WON
- New since planner4: attack orders show `(since 9s, d was 32m away, now 68m)`; move/attack orders show
  `| in the way: e 80m ahead` (visible enemy within 25 m of the order's straight line, not in melee).
- Winner 1 at 393 s: 826 men (796 standing) v 0 standing. Best result so far (planner4: 595 v 0 at 468 s).
  Protected files unchanged. No usage-limit errors. 14 planner calls; officer 86 rounds, 59 "wait".
- 177 s: officer again opened by sending all infantry + cav H at the enemy archers f,g (same as planner2/4).
- 192-198 s: "in the way: c/b ..." appeared on every attacking unit as the enemy spears screened the archers.
  198 s officer switched A,B to spears c and H off archers g onto enemy cavalry h; 208 s planner:
  "infantry is now fighting the enemy spears b and c, which screen the archers".
- Cavalry survived for the first time in a planner run (54/80 at the end): H beat enemy cav h, then sat on the
  enemy general a from 237 s (a 6 men routing at the end).
- Archers F,G untouched (160/160). Enemy archers f the only enemy unit not routing at the end.
- Noise: "in the way" also shows on our archers' attack orders (they shoot over, so it does not matter for them).

## 20 Dec 2026 - difficulty check: 3 legio duels, very hard (-2) v easy (1) prefs (live, no LLM)
- `python battle_bridge/live_tests.py difficulty` (spec `difficulty_duel.json`): 3 pairs of legio comitatenses
  (ERE a1 v WRE a2), 300 m apart, both sides script-ordered to charge their partner at the same moment.
  One valid run per setting (first -2 attempt crashed on shifting unit ids; fixed to XML names). User
  fast-forwarded parts of both runs (times are wall seconds). Prefs restored to -2; protected files unchanged.
- Very hard: our unit broke first in 2 of 3 (at break 47 v 67, 47 v 85; the third: enemy broke 47 v 68).
- Easy: the enemy broke first in 3 of 3, twice while it still had MORE men (70 v 59, 95 v 73).
- Losses at 80 s were similar under both settings (ours 56/79/60 v 50/69/50; enemy 33/33/44 v 27/32/33),
  and favoured a2 both times (side or faction, not difficulty).
- Conclusion: command-line battles do use `battle_difficulty`; the visible effect is morale (who breaks first),
  not kill rate. Small sample (3 duels each).

## 20 Dec 2026 - army_handicap readback + field_defend1 (LLM defends v native AI attacking, Vandals) - WON
- Bridge snapshot now records `handicap = army:army_handicap()` per army (method found in empire.retail.dll;
  Dawnless Days scripts use it, 1 easy .. -2 very hard). Command-line XML battle `ascii_field_defend.json`
  with prefs `battle_difficulty -2`: **handicap 0.0 for both armies** (local alliance 1). So command-line battles
  seem to run at normal regardless of prefs; the earlier 3-duel easy/very hard difference was probably chance.
  Not yet re-checked at prefs 1 (would confirm the value never moves). `_kv_morale` difficulty_modifier_* rows
  are all 0.0 in data.pack; `battle_difficulty_modifiers` has only a placeholder row (subagent, read-only).
- `ascii_field_defend.json` = ascii_field (8 ERE v 8 Vandals) + `"timeout_winner": 0`: the native AI attacked
  (centre z 217 -> -29 by 113 s). `--role defender`, Sonnet low officer + Sonnet medium planner, `--label field_defend1`.
- Winner 1 at 459 s: 648 v 0 standing (enemy 384 men left, archers e,f untouched). Protected files unchanged.
  114 officer rounds (70 wait), 13 planner calls, no errors. Officer in_tokens median 3,646 (planner5: ~5,000;
  cropped map). Officer every 12 s until the nearest enemy was < 250 m (98 s), then every 3 s.
- AI came down the west side and hit our left flank ~160 s; officer/planner turned the line NW onto spears b,c.
  Our cav H + legio killed Moorish cav h (routed ~238 s); raiders g routed on our spears.
- 292-431 s: almost every melee unit kept on the enemy general a (cavalry, 80 men) for ~140 s ("surrounded and
  nearly dead" in 6 plans; a went 80 -> 43). Meanwhile enemy archers e,f (range 200 m v our 150 m) shot freely
  all battle and finished 159/160, 157/160; our archers F ended 59/160, G out of ammo. Planner turned on them
  only at 431 s. Cav H survived with 23/80.

## 2026-12-24: small speed and logging changes (offline and CLI checks only, no live game)

- **Claude prompt cache 5 min** (`CLAUDE_CODE_PROMPT_CACHE_TTL=5m`): one real Sonnet call wrote all 20,612 cached tokens at the 5-minute rate. The effect on the subscription limit is not measured.
- **`find_land_path`** returns at once when start and goal are on separate landmasses. 14 WRE/ERE briefings from the 100-turn run are identical with and without it; the slow ERE ones fell from about 280-370 ms to 18-44 ms. An independent review found 0 mismatches in 155,532 random queries.
- **Logging:** exact model and CLI version (`ai_build`), token usage of court replies and strategist reviews, `cache_5m_tokens`, and one `end_turn_finished` audit line per round (`seconds` is up to `margin_s` too long). `codex exec` calls report no usage.
- **Memory:** turn notes from all steps of a turn are kept; before, the last step's note replaced the earlier ones.
- **Tried and dropped:** a shorter reply format for steps 2 and 3. 10 replays per model of saved step-2 prompts: Opus low 11.4 -> 11.5 s, Sonnet medium 14.7 -> 13.5 s. No clear gain, so the old text stays.
- **Open:** a live campaign run with these changes. `test_either_court_can_negotiate_past_planning_limit_before_orders` fails about half the time on the old code too: letters sent at almost the same moment can sort in the wrong order (`diplomatic_chat.py`).

## 2026-12-24: the biggest factions nearby are the AI rivals, and destroyed ones are replaced (live)

- **Changed:** profiles have `auto_rivals` (default 3, 0 = own list). Simple and Advanced both use it by default. The size is 10 points per region plus one per field unit, among bordering factions and the 8 nearest. A destroyed rival is replaced on the player's next turn. Rivals are stored per campaign. Design: `architecture.md`, "Automatic rivals".
- **How it was tested:** `campaign_data/live_test/auto_rivals_harness.py` drove the real web launcher controller and `SessionWorker` in Attila with Claude `haiku`, thinking `low`, on disposable saves. The WebView window itself was not opened; the page was rendered in headless Edge.
- **Simple, 3 rivals, all destroyed** (MK 1212, Sicily, turn 20): the test started with three besieged one-region factions (HRE, Saxony, Lesser Poland) instead of the automatic pick, to get real destructions quickly. Attila destroyed all three during turn 20. On turn 21 the Hafsids, Epirus and Serbia took over, and each played a turn. Pause and Resume kept them.
- **Simple, 2 of 3 destroyed** (same save): the Hafsids stayed, Epirus and Serbia replaced HRE and Saxony, all three played turn 21. Stop and start again kept the same three.
- **Advanced, 2 rivals, automatic pick** (vanilla, Aksum, turn 1): Eastern Roman Empire (38 regions) and Sassanids (10 regions) were chosen and played. Stop and start again kept them.
- All 14 AI faction turns ended with status `ok`. Some single orders failed (`raise_army` in a besieged city, `propose_deal`).
- `auto_save.save`, `Quick Save.save` and `used_mods.txt` were restored with matching SHA-256 after every run.
- **Not tested:** long campaigns, other AI apps, the classic Tk window. The installed `state_writer.dll` on the test PC is a newer local build that the launcher reports as outdated, so the harness skipped that one version check.
- **Independent review** by a fresh agent: six findings, all confirmed in the code and fixed, each except the AI Memory window in the Tk app covered by a test or an offline repro:
  1. Loading another campaign while the AI was running replaced the first campaign's stored rivals. The AI now stops with a message and stores nothing.
  2. "AI Memory…" listed the hidden own list. It now lists the factions the AI plays, or played last. "Assign to Faction" is hidden while the rivals are automatic.
  3. Resume after loading another playthrough of the same faction kept the wrong rivals.
  4. A pinned player faction clashed with the hidden own list and blocked the start.
  5. An AI app set for one faction in the hidden list was used without being checked. Automatic rivals now all use the profile's main AI.
  6. A new playthrough first attached after turn 1 got the rivals of an older one.
- **Live again after the fixes** (Sicily, turns 20 and 21, `haiku`): `auto_rivals_after_review` made the normal automatic pick (Hafsids, Serbia, Epirus) with nobody destroyed; `auto_rivals_after_review2` repeated the 2-of-3 replacement. Results are in each run's `events.jsonl`. The fixes for loading another campaign or playthrough were tested offline only.

## 25 December 2026 — Planning ahead in shadow mode (`pa_shadow1`)

- **Live:** vanilla save copy, turns 95-99, WRE `claude-opus-5-6` low, ERE `claude-sonnet-5-6` medium. 5/5 End Turns completed, 222-257 s; protected files restored with matching checksums. Drafts were only logged, so no speed-up was measured.
- **Result:** drafting from the End Turn click works without Lua changes. Review inside the hold took 24.0 s (median) against 52.7 s for a fresh plan, but reviewed drafts scored about one point of ten lower in a small blind test.
- **Not tested:** mode `next`, court letters as mail, strategist on medium, unit tests. Details and next command: `docs/agents/reports/faster-end-turns.md`.

## 25 December 2026 — Drafting the next faction, shadow and live (`pa_shadow2`, `pa_next1`)

- **Setup:** vanilla save copy, turns 95-99, WRE and ERE `claude-sonnet-5-6` low, `COURT_REPLIES="mail"`, strategist medium. Protected files restored with matching checksums after every block.
- **`pa_shadow2` (drafts only logged):** 5/5 End Turns, mean 169.8 s. Review of a draft took 8.0 s (median) against 43.0 s for a fresh plan. Blind scores over 5 turns: fresh 6.4, reviewed draft 6.1.
- **`pa_next1` (`PLAN_AHEAD="next"`):** 6 completed End Turns, mean 138.0 s (121-158 s). WRE hold 34.2 s against 62.9 s.
- **Crash:** one Attila crash at the start of the player's turn 99 (`0xc0000005`, `Empire.Retail.dll+0x90df62`), cause unknown. The replay from checkpoint `turn_097` passed that point and finished the block.
- **Not tested:** more than two factions, other AI apps, mods, long campaigns. `tests/test_plan_ahead.py` was written but not run.
- **Correction:** `COURT_REPLIES` was removed again at the user's request; LLM courts talk live as before. `pa_next1` ran with mail letters, so `next` with live letters is not measured (estimate about 150 s). In `pa_shadow1` ERE waited 34.6 s per End Turn for its logged draft, so the fair starting point is about 200 s, not 234.5 s.

## 25 December 2026 — Two-part turn (`pa_split1`, `PLAN_AHEAD="economy"`)

- **Design:** from the End Turn click each LLM faction plans buildings and diplomacy with 75 % of its gold and talks to other courts. At its turn Python drops impossible orders, sends the rest, and the same session plans only armies and wars. Code: `two_part_turn.py`.
- **Live:** same save, turns and models as `pa_shadow2`. 5/5 End Turns, mean 147.2 s (134-160 s) against 169.8 s. Average hold 49.8 s against 64.1 s. Protected files restored with matching checksums.
- **Tokens per faction turn:** output 7.6k against 7.8k, new input 80k against 56k, cached input 136k against 68k.
- **Skipped:** 25 of 115 part 1 orders (17 buildings no longer or never possible, 7 without gold, 1 repair). Why offered building slots disappeared before the turn is not known.
- **Offline, 5 WRE turns, blind Sonnet judge:** two-part 6.2, normal plan 6.2, reviewed draft 6.4.
- **Not tested live:** answers to peace and deal offers in part 2, and buildings that wait for leftover gold. Both were added while the block was running, and it used the earlier code. `tests/test_two_part_turn.py` (8 tests) passes.

## 25 December 2026 — Early drafts, only armies can change (`pa_early1`, `PLAN_AHEAD="early"`)

- **Design (user's):** the first LLM faction drafts its whole turn during the player's turn, the others while the LLM faction before them plays. At its turn buildings and diplomacy are sent as drafted, impossible ones are skipped, and the model can only correct army orders. Offers that arrive with the turn go into the next draft. Letters stay live and are answered in the background.
- **Live:** same save, turns and models as `pa_shadow2`, 60 s simulated player time before End Turns 2-5. 5/5 End Turns, mean 117.7 s (115-123 s) against 169.8 s. Average hold 35.5 s against 64.1 s (WRE 24.2 s, ERE 46.7 s). Protected files restored with matching checksums. The player time is not part of these numbers.
- **First round of a session:** the playing order is not known yet, so the first faction plans normally (59.3 s hold).
- **Tokens per faction turn, drafts included:** output 9.0k against 7.8k, new input 60k against 56k, cached input 106k against 68k.
- **Drafted buildings and deals:** 68 sent, 9 skipped. 15 drafted army orders were impossible at the turn; of the other 138 the check kept 116.
- **Strategist low against medium (`replay_strategist.py`, 4 recorded prompts, Sonnet, blind):** score 6.5 against 6.5, 23 s against 30 s, 3.6k against 4.6k output tokens. `high`, the current default, was not compared.
- **Not measured:** blind score of these plans, more than two LLM factions, short player turns, changes the player makes after the draft.
- **Correction:** `PLAN_AHEAD="economy"` part 2 no longer answers offers; they go into the next part 1. Not run live since.

## 25 December 2026 — Why the first faction's army check is slow, and the order factions play in

- **Recorded checks (`pa_early1`, rounds 2-5):** ERE 18.6 s and 2,577 output tokens (77 % thinking), WRE 3.1 s and 341. Time follows output, not list length. A changed enemy army stood within one march of 2-10 of ERE's 9-13 ordered armies, for WRE of 0-1 of 11.
- **Shorter change list (`change_filter.py`, `PLAN_AHEAD_SHORT_CHANGES`):** keeps changes near own armies and cities, to targets the plans name, and big armies coming closer. 4 ERE checks replayed offline, Sonnet low, one try each: full list 26.5 s / 3,680 tokens, short list 27.6 s / 3,885. No saving, so it is off. Not used live. Plan quality was not scored.
- **Play order (`turn_order1`, native, 2 End Turns, no LLM calls, `tick_probe`):** 35 factions, the same order in both rounds. Seven full rounds recorded on 2 December in MK1212 also kept their order. Before ERE (16th) come the Sassanids (14th) and Huns (15th), its main enemies; the Huns start 2-3 s and the Sassanids 6-7 s before ERE. WRE is 17th. Protected files restored with matching checksums.
- **Meaning:** a draft or check that starts well before ERE's turn cannot see its main enemies' moves. The check can start at ERE's turn start instead of after Attila's own start phase (4.5 s on average in `pa_early1`). Not built.

## 25 December 2026 — Earlier army check, live (`pa_start1`, `pa_start2`, `EARLY_ARMY_CHECK`)

- **Design:** mode `early`. The army check starts when the faction's turn starts, in the background, instead of after Attila's own start phase. Python compares the map again before sending and asks once more only when something important changed.
- **Live:** same save, turns and models as `pa_early1`. Both blocks 5/5 End Turns, protected files restored with matching checksums, no check failed.

| | `pa_early1` (without) | `pa_start1` | `pa_start2` (after fixes) |
|---|---|---|---|
| End Turn, mean | 117.7 s | 122.8 s | 127.5 s (99.7-160.1) |
| ERE hold, rounds 2-5 | 43.6 s | 30.2 s | 37.1 s |
| WRE hold, rounds 2-5 | 25.4 s | 48.3 s | 39.5 s |
| WRE waits for its draft, rounds 2-5 | 4.7 s | 17.4 s | 13.3 s |
| Extra question after the check | - | 9 of 9 | 4 of 9 |
| Cities at T100, ERE / WRE (start 40 / 31) | 39 / 33 | 47 / 33 | 42 / 33 |
| Letters in 9 drafts | 4 | 6 | 5 |

- **Result:** ERE's hold got shorter, the End Turn did not. WRE's draft starts with ERE's turn and takes 34-55 s, so WRE waits for it when ERE is quicker. No sign of worse play, but one block each proves little.
- **Faults found in `pa_start1`, fixed before `pa_start2`:** the treasury at turn start differed from the later one by -12,400 to +14,900, so ERE was twice told that affordable recruits were impossible (the extra question restored them); own movement points and grown garrisons caused needless extra questions (`urgent_changes`). Why the treasury differs is not known.
- **27 drafts compared with their checks (all three blocks):** 22 drafts held impossible army orders, 49 in total: 16 land-only orders (`enter_settlement`, `rally_with`, `stage_near_settlement`) for armies at sea, 7 attacks whose support was not close yet, 4 recruits over 20 units, 3 bad tiles for which Python names a good one, 3 armies in MUSTER, 16 other. 30 of 94 orders written in checks repeated a drafted order. 18 checks rewrote `memory_update` (636 characters, 76 % the same text).
- **WRE checks:** 1.7 s / 144 tokens for 2 drafts without impossible orders, 7.3 s / 912 tokens for 13 with. ERE: 16.0 s for 3 without, 19.1 s for 9 with.
- **Follow-up calls:** 34, 7.0 s on average; 25 gave movement or attack orders.
- **Unit tests:** not run.

## 25 December 2026 — Three planners at the same time, offline (`replay_helpers.py`)

- **Setup:** two recorded drafts of `pa_start2` (turn 98), Sonnet 5.6 low, one try each, no game. Every planner got the full recorded prompt plus its share: buildings/diplomacy/memory, army group 1, army group 2 (split by position). Gold was divided in advance.

| | One planner (recorded live) | Three planners: economy / armies 1 / armies 2 | Slowest of the three |
|---|---|---|---|
| ERE | 37.5 s, 5,785 output tokens | 23.0 / 11.4 / 24.0 s, 8,144 tokens | 24.0 s |
| WRE | 35.9 s, 5,361 output tokens | 17.0 / 11.8 / 26.1 s, 8,027 tokens | 26.1 s |

- **Plans:** the main attacks were the same (Emesa; Heidrek and Auorix), no army got orders from two planners. Not scored, not validated and not played live.
- **Cost:** new input about 3.2-3.4 times as much, because parallel calls cannot reuse each other's briefing.
- **Found in the setup:** the simple split put one army near Constantinople in the Syrian group, and `declare_war` was assigned to nobody.
- **Shorter order format (computed, 27 drafts):** grouped recruits, short building rows and no `hold` orders cut the written plan from 3,547 to 2,626 characters.

## 25 December 2026 — Small agents correct the draft, one per front (`FRONT_AGENTS`, `pa_fronts1`)

- **Design (user's):** the draft stays one plan with the whole briefing. At the faction's turn Python groups armies into fronts and asks a small agent only where something changed (at most 4, all at once). An agent sees its front, the ruler's plan and its drafted orders, 4,000-15,500 characters. Code: `front_checks.py`, `run_turn.check_fronts`.
- **Offline (`replay_fronts.py`, 5 recorded turns of `pa_start2`, Sonnet low, one try each):** 9.5 s on average against 19.0 s for the recorded single check; the three ERE turns 9.9 s against 24.5 s. Plans not scored.
- **Live (`pa_fronts1`):** same save, turns and models as `pa_early1`. 5/5 End Turns: 134.3, 101.0, 120.6, 101.8, 108.9 s, mean 113.3 s against 117.7 (`pa_early1`), 122.8 and 127.5 s (`pa_start1`, `pa_start2`). Protected files restored with matching checksums, no agent failed.
- **ERE hold, rounds 2-5:** 24.8 s against 43.6, 30.2 and 37.1 s. In the three ERE checks done by agents the turn waited 0.0-0.7 s for them; they finished during Attila's own start phase.
- **WRE hold, rounds 2-5:** 42.5 s, of which 22.4 s waiting for its own draft (`draft_wait`). This is now the largest avoidable part.
- **Agents used in 4 of 9 checks** (one of them needed no agent at all). In the other 5 a letter had arrived and the single check ran. (Handing letters to the agents was built afterwards and withdrawn the same day: the ruler would have seen them too late.)
- **Outcome at T100:** ERE 40 cities, WRE 33 (start 40 / 31), 5 letters, 13 attack orders (`pa_early1` 15, `pa_start2` 19).
- **General replaced:** ERE's army 2770 became 3041 (same `force_cqi`, place and units). It is reported as one army lost and one gained; the agent gave the new general the old order.
- **Also changed:** the refusal of land-only movement goals at sea now says that `move_army` works there and where the target is. Unit tests were not run.

## 25 December 2026 — Front agents also answer the follow-up call (`FRONT_FOLLOWUPS`), offline only

- **Design (user's):** when something happens after the first orders, the agent of that front decides what to do next, not the drafting session. Python cuts the after-orders report into one part per front (`front_checks.split_followup`, `run_turn.front_followup`). If an agent fails, the drafting session answers as before. Only in turns whose early check was done by front agents.
- **Found while testing:** asking only the front of the trigger lost orders. In 16 of 35 recorded follow-ups the single LLM had also ordered armies of other fronts, mostly ones that could still move. Fronts with a land army that can still move are therefore asked too: 2 of 35 left, 1-6 agents per follow-up.
- **Offline (`replay_followups.py`, Sonnet low, one try each, 5 recorded turns):** 5.6 s on average against 9.1 s recorded for the single LLM. Per turn: 2.2 / 11.1, 11.0 / 6.5, 5.3 / 8.6, 4.5 / 7.9, 4.8 / 11.6 s. The third and fourth were measured before the "can still move" rule and not repeated.
- **Answers:** four of five close to the single LLM's. Difference: on ERE turn 97 the single LLM moved Scaevola toward Caesarius, the agent kept him holding as the plan said. Plans not scored.
- **Live code path** checked with stand-in sessions only. Not run in the game, unit tests not run.

## 25 December 2026 — Independent code review of the branch

- One separate reviewer, 14 findings: 13 confirmed in the code, 1 only possible (partial answers after a letter; the prompt now asks for all orders). All 14 were addressed. None had happened in the recorded runs of the day. List: [`faster-end-turns.md`](faster-end-turns.md).
- Checked with the reviewer's reproduction scripts and stand-in sessions; recorded turns still split the same way (`--dry`). Closing a small agent takes 0.02 s. No live run and no unit tests after the fixes.

## 26 December 2026 — Shorter turn prompt (`COMPACT_PROMPT_TEXT`)

The same briefing in fewer characters, and `"count": N` on `recruit_unit`. Offline and with real model calls on recorded turns (`gpt-6.1-terra`, low); the live block is below. The numbers in this first list are from before the three later changes.

- **Nothing lost:** 609 of 609 recorded briefings are identical after shortening and reading back, apart from `force_cqi` (no order accepts it) and defaults named in the prompt. With the switch off, every prompt builder gives the same bytes as the old code (4 briefings).
- **Size of recorded prompts (characters):** whole prompt 9-20 % smaller, briefing part 27-34 % smaller. Formatting takes 1-2 ms.
- **Tokens, West Rome turn 97:** input 26,654 to 24,093 (-10 %), output about 976 to 882 (-10 %, 8 plans each). Answer time did not change measurably (24.8 s and 24.8 s in the run with mixed order).
- **Reading questions:** old prompt 94 of 97 right, new 97 of 97 (the 3 misses: strength 100 % was not reported).
- **One defect found and fixed:** 1 of 6 plans put another city's upgrade into Caesarea. `top_interior_upgrades` therefore keeps its long form. After that, 0 refused orders in 8 new and 8 old plans by an offline check of ids and offered options.
- **Plans can differ:** in this turn the old prompt attacked Hildebald (7 units, odds 6.65x, escaped twice before) in 3 of 22 plans, the new one in 19 of 22 (8 of 8 in one more try, made before the later changes). Each part of the new format did it alone. So did changes without any meaning in the old prompt: two unrelated rules swapped (5 of 6), spaces in the JSON (3 of 6). The choice is a close call that any edit of the text can tip; which plan is better was not judged.
- **Three later changes, same day:** results of orders without engine details (`queued=false ret=nil item=0x...`), battles and declined deals in memory as `name=value|...`, own faction left out of the war list of a faction marked `at_war`. West Rome turn 97 is now 23,841 input tokens (26,654 before the whole task, -10.6 %); one large follow-up 4,633 to 3,301 against the uncompacted text. On 619 recorded memories and 4,147 order results only the engine details, `TYPE_` prefixes and two shortened phrases are gone; 609 of 609 briefings still read back the same.
- **Considered and left out:** shorter own cities and armies, merged map rows, city keys only once for the strategist. 1-4 % each, with a risk of misreading.
- **Unit tests:** 655; the failures are the known ones (`lupa` missing, real game root) and the F9 window test, which also fails on the last commit without these changes.

### Live block `compact_terra1` (final version of the short prompt)

Vanilla, West and East Rome from `autosave_after_turn_096.save`, `gpt-6.1-terra` low, `--plan-ahead early`, 60 s player turn.

- **5 of 5 End Turns**, no crash. Protected files restored with matching checksums.
- **Orders:** 282 valid, 3 refused (attack without war, no free tile near a city, land move into the sea). No invented unit, building, city or army.
- **State, turn 95 to 100:** West 31 to 33 cities, 510 to 540 units; East 40 to 39 cities, 500 to 530 units. East's treasury grew from 112,703 to 217,599, so much of its gold stayed unused.
- **End Turn times:** 205, 140, 459, 163, 190 s. The 459 s contain one Codex call of a front agent (3,564 characters) without an answer until the 300 s limit; the drafting session then took over as designed. The same text answered in 3.6, 3.6 and 4.8 s when repeated. Cause unknown.
- **Not shown by this block:** whether play is as good as with the old prompt. There is no block with this model and the old text; `pa_fronts1` used Sonnet.

### Independent review of the short prompt, and what it changed

A separate agent compared old and new code, 625 recorded briefings and the live block, and made its own model calls. No lost facts, no serious bug, no weakened test. Findings and fixes, all made after `compact_terra1`:

- **Real side effect, fixed:** interior city upgrades (`top_interior_upgrades`) were ordered less often. No rule ever explained that list; in the old text it looked like `build_options`, in the new text it does not. Repeated on East Rome, turns 96 and 99, `gpt-6.1-terra` low, 16 plans each: 1.4 per plan with the old text, 0.5 with the new (0 of 8 plans on turn 96 used it, old 4 of 8), 3.0 with one explaining sentence in the legend. The shipped text gave 3.2 (10 plans). No invalid building; recruits and attacks per plan stayed similar.
- **Names, fixed:** lists of changes use the long field names; the note about them now also covers `rel`, `role_summary` and `tier_summary` and is in the late check too. The legend links `besieged(...)` to `siege` and explains `slots` when Attila builds.
- **East Rome's growing treasury** (113,000 to 218,000 in `compact_terra1`): net income 54,000-60,000 a turn, the model spent 18,000-33,000 although it saw the options. It also spent little with the old text (about 36,000).
- **Correction to the list above:** some of the plan comparisons also asked for a shorter `thought_summary`, which the shipped code does not, so the output saving may be a little smaller. "Nothing lost" was about facts; the missing explanation above was a loss in use.

## 26 December 2026: marches cut short by attacks, and orders that run after a move or attack

Task 3 of the user's list ("combining small orders into bigger ones"). Goal: fewer follow-up calls without a longer prompt.

- **What follow-up calls contain (391 recorded calls; 110 from nine recent vanilla runs):** the most common order was the same destination again. Of the 110 calls, 11 held only such repeats or recruits for an already full army, 14 more only recruits or a resting stance after a move or attack. After an attack the same army rarely got another order; a retreated enemy was attacked again by the same army about once in 44 cases, so automatic pursuit was not built.
- **Cause of the half marches (live probes, turn 95 save, no model):** an `attack` in the same packet halts every army that marches in that tick. Four armies, same start and orders: 37.5 / 23.0 / 18.2 / 24.2 tiles (all at their goal) without an attack, 18.1 / 15.6 / 15.8 / 17.0 with one, full distance again when the attack follows in its own packet 0.6 s later. In the nine recent runs 50 % of marches (171 of 344) stopped short with an attack in the packet, 19 % (39 of 208) without. Several marches in one packet are fine.
- **Fix:** `build_state_writer_batches` puts every attack after the marches in its own packet; `submit_batches` does not bundle the two.
- **Repeating a march order is not a fix:** a new order after arrival can give free movement (18 + 31 tiles, limit about 42; 24 + 29, limit about 32). The same order to the same goal stood still when the army was really out of movement (3 of 3). Model-issued onward moves can still gain such movement, as before.
- **Orders after a move or attack:** `recruit_unit`, `MUSTER`, `SET_CAMP`, `AMBUSH` and `RAIDING` for an army that also moves or attacks are sent after the state was read back and checked against it (`split_later_orders`, audit event `later_orders`). They go back to the model when the target retreated, the attack did not start or the army did not get there. A follow-up call after a battle is skipped only if every attack clearly succeeded and its army already carried out its next order. No new order type; one sentence replaces two bans in the prompt.
- **Follow-up facts:** an army with recruits in the queue shows `recruits_queued`; a full one no longer lists `recruit_options`. Before, the model ordered three more units for a new army and all were refused (12 armies in the nine runs).
- **Live block `combined1`** (vanilla, WRE and ERE, `gpt-6.1-terra` low, `early`, turns 95-98; the user stopped it before the fifth End Turn): 202.7, 467.0, 195.9, 138.7 s. The second one contains a 300 s Codex hang. 208 valid and 4 refused orders, no errors. 12 later orders accepted, 2 held back (army full). In the round with an attack on turn 96, two western armies walked 29 and 33 tiles and entered their cities. Protected files restored with matching checksums.
- **Changed after that block:** later orders are held back when the army did not enter its city; the `raise_army` line in the prompt; the two Codex fixes below.
- **Codex hang:** in `compact_terra1` and `combined1` one front agent gave no answer for 300 s; the cause inside Codex is unknown. In `combined1` the replacement call then failed at once, because it tried to resume a conversation that existed only in the stopped process ("no rollout found"). Now the replacement starts a new conversation (checked with one real call: answer after 4.2 s) and a front agent may take at most 60 s (`FRONT_AGENT_TIMEOUT_S`; recorded answers took 2-18 s). The error text names the last event received.
- **Game slower on 26 December:** the first End Turn from the same save took 40-42 s until East Rome's hold, 20-24 s on 25 December. A GPU miner (`kryptex_SRBMiner-MULTI`) has run since 25 December 22:39, after `pa_fronts1`. With the miner off, `combined2` took 23 s again. Do not compare End Turn times of the two days.
- **Live block `combined2`** (same save, miner off, `claude-sonnet-5-6` low, `early`, 2 End Turns): 125.6 and 110.5 s, mean 118 s. The first two of `pa_fronts1` (same model and settings, before the prompt and order changes) took 134.3 and 101.0 s, also 118 s: **no measurable time gain**. 98 valid and 3 refused orders, no errors, files restored with matching checksums.
  - 5 later orders, all carried out. New armies were ordered with three recruits at once, and no follow-up call was needed for a new army (2 such calls in the first two End Turns of `combined1`).
  - Two of the three refused orders repeated an unfinished march; the rule against repeats worked as intended.
  - All three checks of a draft had a new letter, so the front agents were skipped each time.
  - The hold-back of orders when a city was not entered did not come up. It is covered by a unit test only.
- **Short marches next to attacks, checked:** three western armies stopped early on turn 95 of `combined2` (21, 25 and 15 tiles). A probe with the same orders and no attack ended on exactly the same tiles, and a later attack changed nothing. So this was the limit of their movement there, not the packet problem.
- **Unit tests** after the last change: later orders, AI clients, plan ahead, two-part turn, prompt format, faction AI: 247 OK. The whole suite was not run.

## 26 December 2026: are the fixed pauses needed? (measurement only, no code changed)

- **Method:** recorded orders replayed on disposable saves without a model (`settle_probe1`, `settle_probe2`: vanilla turn 95, both Romes; `settle_probe4`: MK 1212, England). Positions were read about every 30 ms. The full state was read as soon as the armies were quiet and again at the end of the window (1.5-5 s after the order). Miner idle.
- **Result:** 26 order packets (8 marches, 7 stances, 11 attacks). The last position or stance change was seen at most 0.33 s after sending. The early and late full state were identical in all 26. In `settle_probe2` and `settle_probe4` battle events were compared too: none arrived late. Control: the state before the orders did differ from the late one.
- **Trap:** an attacker still stood at its old place at 0.05-0.06 s and moved at 0.11-0.17 s. "Two equal reads" alone is therefore not proof that the game is done.
- **Recordings:** 408 of 408 armies that got no new order stood at the same place in the next step, so today's pauses were never too short.
- **Siege pause (3.5 s):** the follow-up was skipped with "not besieging" in all 42 recorded cases (vanilla, MK 1212, LotR). No LLM army was besieging in any of 749 recorded snapshots.
- **One-second polling is not the problem:** see the poll-timing probe of 2 December (about every 2 ms during holds). A position read takes about 30 ms.
- **Estimate from six recorded runs:** 4.3-5.5 s per End Turn, if the full pause is kept whenever an ordered army did not move.
- **Not measured:** a siege that really starts, an assault on a walled city, a slow or busy computer. `settle_probe3` (LotR) stopped before any order: state_reader did not answer within 20 s after loading, cause unknown. In `settle_probe4` the save was one turn earlier than the orders and the army did not reach London.
- Protected files were restored with matching checksums after every run.

## 26 December 2026: fixed pauses replaced by a check (`settle.py`)

- **Built:** after orders the code reads the ordered armies until each has left its old place (or shows its new stance), nothing changed for 0.2 s and no battle is pending. Otherwise the old pause (0.85 / 2 / 3.5 s) runs in full: army did not move, order refused, march in several legs, war or peace order, assault from a siege, attack that may involve the player, failed read. The siege pause ends early only when every attacker stands inside a city or is gone. The Muster check before recruiting reads every 0.1 s instead of 0.35 s. Switch: `SETTLE_CHECKS` in `config.py`.
- **Check in the game, no model** (`settle_verify1`, `settle_verify2`; recorded orders of `combined2` and `pa_early1`): 5 of 6 waits ended early. After each the full state was read, the rest of the old pause was waited and the state read again: no difference, no late event. All 19 recruits accepted.
- **Live block `settle_live1`** (settings and save of `combined2`: Sonnet 5.6 low, `early`, 2 End Turns): 103 valid, 4 refused orders, no errors, files restored. Pauses were about 4.0 s shorter per End Turn (settle 1.5, siege 1.6, Muster 0.9). End Turns took 137.0 and 104.3 s, mean 120.6 s (`combined2`: 118.1 s): the gain is smaller than the variation of the model calls, so it does not show in the total.
- **Older bug found and fixed:** a new army with recruits added an extra receipt in the middle of the list, so a later attack in the same step was matched with the wrong packet. The battle result (East Rome, turn 95: a win) was missing for the model in `combined2` and `settle_live1`. The extra receipts now come last (`submit_batches`).
- **Unit tests:** 359 in 14 related files; only the known F9 window test fails. The whole suite was not run.
- **Still not seen in the game:** a siege that really starts, an assault on a walled city. Both keep the full pause.
- **After the last code change** (`settle_verify3`, no model, orders of `combined2`): all 5 attacks matched with their receipts, 2 of 3 waits ended early, again without any difference. Files restored.

## 26 December 2026: fewer command file reads on character events

- **Before:** `state_writer/scripting.lua` opened two files (`tick_debug.flag`, `command.json`) on every character turn event: 2,822 events in 2 vanilla End Turns (recording of 25 December).
- **Skipping these events completely would do harm:** in all four older recordings some commands were picked up on a character event, and the other events can pause for seconds.
- **Built:** a character event reads the file only if it was not read in the last 10 ms (`polled_just_now`). Faction events and the timer read as before. `os.clock()` follows real time in Attila (982.1 s against 982.1 s in a recording).
- **Game, no model:** `luapoll_verify` (vanilla, recorded orders of `combined2`, 1 End Turn, recorder on): 13 reads on character events, 52 command pickups, all 5 attacks matched with their receipts. `luapoll_mk` (MK 1212, 1 End Turn, 71.0 s): completed.
- **End Turn time, no model, same save, 3 End Turns each:** old 24.2, 42.2, 48.7 s; new 36.1, 42.2, 26.8 s. The spread is larger than the difference, so no time gain is shown. This is a cleanup.
- **`is_completed_on_disk` was left alone:** skipping its decode crashed Attila while loading (2 December).
- **Install:** at first the change was patched into the five installed Lua copies, because the game held a newer bridge than this branch and `install.py` refused to run. See the next entry.
- **Unit tests:** `test_state_writer`: 60 of 61 pass; the other one is the installer check that refused this unknown DLL. Protected files restored with matching checksums after every run.

## 26 December 2026: bridge of the battle stash copied to this branch

- **Why:** the game held a `state_writer.dll` and a Lua change that existed only in the git stash of `feature/llm-plays-battles`. The installer therefore refused to run from this branch.
- **Copied from the stash (which was kept):** `state_writer/` only. Gold-only deals work (`state_writer.cpp` and the DLL, SHA-256 `6c3a6762...`), and `reveal_shroud` also calls `make_region_visible_in_shroud`. Both were tested live on 19 and 22 December; those notes are still in the stash.
- **Not copied:** the rest of the stash, including the part of `memory.py` and `watch_turns.py` that tells the recipient that the gold was really paid.
- **Check:** before installing, the DLL in the game was the same file as in the repo, and the Lua differed only in the folder path. `install.py --install --with-state-reader` runs again. `test_state_writer`: 61 of 61 pass. No new game run: the game files are the ones used in the runs above.

## 26 December 2026: drafts start in time, answers to letters are read at once (mode `early`)

- **Why:** East Rome's turns with a ready draft lasted 27.1 s on average (6 turns of `pa_fronts1`, `combined2`, `settle_live1`). In 3 of them the draft had written a letter, the answer came 31-47 s before the turn, but it was read only at the turn: 12.5-13.4 s of waiting. These turns took 31.8 s, the others 22.4 s. West Rome waited 20-30 s for its own draft.
- **Letters:** the drafting session reads the answers as soon as they arrive and corrects the draft, buildings and deals included (`run_turn._read_answers`). Further letters are sent and answered the same way. At the turn start only letters it has not read count as new. If the AI app fails, the old way is used.
- **Start of the draft:** `draft_timing.py` learns how long a draft takes and how much time the turns before it leave. A faction drafts while the LLM faction before it plays only if that was long enough in the last rounds; otherwise at the End Turn click. The first faction still drafts during the player's turn. In "early" Lua therefore takes a second snapshot at the player's turn end.
- **Live block `start_live1`** (settings and save of `settle_live1`: vanilla, Sonnet 5.6 low, 60 s player turn, 3 End Turns): **131.3, 81.7, 81.0 s**. The first round has no order of play yet. Same rounds before: second round 101.0, 110.5, 104.2 s; mean of rounds 2-5 108.1 s in `pa_fronts1` and 167.3 s in normal play (`pa_shadow2`).
- **Turns in rounds 2-3:** East 15.6 and 24.9 s, West 24.3 and 16.1 s. West waited 4.2 and 0 s for its draft. Front agents did all four checks. One draft of these rounds had a letter; its answer was read in 4.1 s during the player's turn.
- **Orders per turn (rounds 2-3):** East 28.5 valid, 3.0 refused; West 25.0 valid, 0 refused. Similar to earlier blocks (East 26-32 valid, 0-3.8 refused). One drafted attack of the East was refused because the army had no movement left. Files restored with matching checksums.
- **Unit tests:** 374 in 14 files pass, 9 new ones in `test_draft_timing.py`. The whole suite was not run.
- **Not proven:** plan quality was not blind-scored; one block, two rounds that count; three or more LLM factions, other maps and models, and very short player turns were not played.

## 26 December 2026: general multi-faction draft timing, fewer Step 2 follow-ups, and overlapped economy dispatch (`draft_timing_4fac_terra`)

- **Draft timing (`draft_timing.py`, `watch_turns.py`):** unified `PLAYER_START`, `CLICK` (`FactionTurnEnd`), and earlier LLM factions into one timeline (`DraftTiming.start_for`). Any faction whose measured `CLICK -> turn` gap is shorter than `max(recent_draft_s) + 3.0 s` is promoted to `PLAYER_START`; later factions start on the latest earlier trigger that leaves enough time. Earlier factions' `draft_wait_s` is subtracted so Round 1 waits do not inflate gaps; Round 1 drafts all watched factions at `CLICK` before play order is known; `PLAN_AHEAD_FACTIONS = 2` cap removed for `early`; single-faction `early` arms both `FactionTurnStart` and `FactionTurnEnd`; all-Ollama setups serialize `spec_pool` (`max_workers=1`).
- **Fewer Step 2 follow-ups (`run_turn.py`, `front_checks.py`, `planner.py`):** `movement_restored` no longer fires for armies that already acted in the same step (and no longer wakes unrelated fronts); `new_visible` ignores enemies beyond `max(THREAT_1TURN_RADIUS + 8, 45)` tiles; quiet holding fronts with no other trigger are not woken for `movement_left` alone; unfixable 0-MP `DEFAULT` rejections do not trigger Step 2.
- **Overlapped dispatch & shorter waits (`run_turn.py`, `settle.py`, `executor.py`):** in `early` mode, drafted city orders (`construct_building`, `repair_building`, `dismantle_building`) dispatch while `early_check` is still running; final steps with no follow-up skip `_prepare_offline_retry_briefing`; consecutive attack gaps poll via `settle.attack_started()` instead of always sleeping 0.35 s.
- **Unit tests:** 55/55 in `test_draft_timing`, `test_settle`, `test_later_orders`, `test_plan_ahead`, `test_two_part_turn` plus 174/174 in `test_faction_ai`.
- **Live block `draft_timing_4fac_terra`:** vanilla `AI_VANILLA_AKSUM.save`, turns 1-4, **4 LLM factions** (`att_fact_franci`, `att_fact_sassanid_empire`, `att_fact_eastern_roman_empire`, `att_fact_western_roman_empire`), `codex / gpt-6.1-terra / low`, `--plan-ahead early`, 45 s player turn.
  - **3 of 3 End Turns:** **82.50, 70.66, 94.94 s** (4 LLM factions; avg hold **13.3 s**/faction; 171 valid orders, 7 rejected, 0 errors; protected files restored with `sha256_ok=True`).
  - **Learned schedule (Rounds 2-3):** `Franks` and `Sassanids` automatically promoted to `PLAYER_START`; `ERE` started on `Franks`'s turn; `WRE` started on `Sassanids`'s turn.
  - **`draft_wait`:** `8.00 s` on Round 1 `Franks`, **`0.00 s` on all other 11 of 12 faction turns** (including 8/8 in Rounds 2-3).
  - **Steps & overlap:** 9 of 12 turns finished in `steps=1` (only Sassanids ran Step 2 for `stuck_move`); `early_economy_dispatch` overlapped 2.28-3.41 s of city dispatch with `early_check` on 9 of 12 turns.
  - **Not proven:** blind plan quality score, MK 1212 AD / LotR live blocks, or >4 factions.

## 26 December 2026: shorter pause after war and peace, early buildings measured, a crash that can be repeated

- **War and peace between AI factions** no longer force the full 2 s pause; the game is asked whether the armies are done (`settle.expected_changes`). The full pause stays when the player is the target, is human-targeted, unknown, or at war, allied or in a vassal bond with the target (`settle.player_has_ties`).
- **Checked in the game** by replaying recorded orders without a model: a turn with `declare_war` was done after 0.53-0.55 s, turns with `offer_peace` after 0.91-0.94 s. The full state then and after 2.3 s was identical, with no late event, and no window opened in the up to 5 s that were watched. The last replay (`real_peace3`) used the shipped rule with the real relation data. No war or peace came up in the live blocks with a model.
- **Drafted buildings sent before the army check ends: not built.** 7-12 buildings alone take 0.03-0.4 s. Over all recorded runs a packet took more than 0.7 s in 53 % of 328 packets with marches only, in 22 % of 249 with buildings and marches and in 20 % of 135 with buildings only. The gain would be small, and gold and receipts would become riskier.
- **Slow first packet:** about 1 s in 5 of 8 step-1 turns of `start_live1` and `settle_live1`, 0.05-0.13 s in all 4 of `ping_live1`, where two empty commands were sent first. Four turns do not prove that the empty commands help. Cause unknown.
- **Crash that can be repeated (open, older than this change):** `0xc0000005` at `Empire.Retail.dll+0x90df62`, the address of 25 December. Replaying the step 1 orders of `settle_live1` turn 96 from its checkpoint `turn_096.save` crashed in 4 of 4 runs, during the AI turns after both holds; one of them had no `declare_war`, and in two buildings and armies went out in one packet as in normal play. The same turn with no orders, or only with `declare_war`, passed once each. The original live block passed this turn with these orders plus its follow-ups. Replay script (local, gitignored): `campaign_data/live_test/runs/crash_90df62/replay.py`, orders chosen with the variable `KEEP`.
- **Independent review** of all uncommitted code: no bug that breaks normal play. Two small gaps were fixed: a dropped draft (loaded save, draft too late) kept sending letters, and vassal ties to the player were missing after the first step of a turn. One missed speed-up is left for the draft-start task, see `faster-end-turns.md`.
- **Live after the fixes:** `review_live1`, 1 End Turn, Sonnet 5.6 low, 141.6 s (first round, East had no draft yet), West's draft read its answer in 3.4 s, no errors. `ping_live1` before them: 145.7 and 100.7 s. The two fixed situations themselves were not played.
- **Tests:** `test_settle` passed (13) before the review. A wider run without the Lua tests had one failure, `test_overlay_setwindowpos_handles_64bit_hwnd_topmost_and_notopmost`, in overlay code that was not changed; not looked into. After the review fixes no unit tests were run, at the user's request, so the new `test_a_dropped_draft_sends_no_letters` has never been run.
- **Own mistake:** one replay (`real_peace`) never became ready, probably because unit tests ran at the same time. Do not run tests while the game is open. Another replay was stopped halfway; its files were restored by hand and compared byte for byte.

## 26 December 2026: final check before merging pull request 2 (`final_vanilla`, `final_mk1212`, `final_lotr`)

- **Setup:** two LLM factions per world, 10 campaign turns each. Turns 1-5 in normal play, then the save was reloaded (turn 5 or 6 is played again) for the rest. Vanilla and MK 1212 played the second half with `--plan-ahead early` and a 45 s player turn; Dawnless Days stayed in normal play. The fixes of the code review were in the working tree.
- **Crash found and fixed:** in `early` mode a building repair that was sent early ended the whole faction turn (`'tuple' object has no attribute 'get'`, cost sum in `run_turn.py`). Western Rome lost turns 6 and 10. After the fix turns 5-10 were replayed: repairs went out early on turns 6 and 10, no errors.
- **Also fixed:** later recruits that were refused did not trigger a second look when the attack before them was only queued. Seen working in the replay (turn 5).

| World | Faction, model | First half: orders, mean hold | Second half: orders, mean hold | Cities |
|---|---|---|---|---|
| Vanilla | Visigoths, `gemini-helium-low` | 29 valid, 4 refused, 9.3 s | 30 valid, 0 refused, 4.6 s | 0 to 6 |
| Vanilla | Western Rome, `gpt-6-luna` low | 64 valid, 8 refused, 14.4 s | 81 valid, 7 refused, 7.5 s | 68 to 64 |
| MK 1212 | Nicaea, `gemini-helium-low` | 38 valid, 0 refused, 9.5 s | 38 valid, 0 refused, 4.9 s | 4, at most 7, then 5 |
| MK 1212 | France, `gpt-6-luna` low | 36 valid, 3 refused, 12.9 s | 25 valid, 0 refused, 6.0 s | 4 to 4 |
| Dawnless Days | Gondor, Ollama `qwen3.5:9b`, then Player2 | 7 valid, 9 refused, 24.1 s | 54 valid, 12 refused, 106.5 s | 19 to 18 |
| Dawnless Days | Rohan, Ollama `qwen3.5:9b`, then Player2 | 16 valid, 12 refused, 22.6 s | 38 valid, 4 refused, 76.9 s | 14 to 14 |

- **End Turns:** vanilla 5 of 5 (37-62 s) and 6 of 6 in the replay (37-43 s); MK 1212 11 of 11 (46-92 s); Dawnless Days with Ollama 6 of 6 (39-101 s), with Player2 5 of 5 (160-248 s). Protected files restored with matching checksums after every block.
- **Player2** used 117 Joules (815 to 698) for 10 faction turns. Single calls took up to 128 s.
- **Play quality (read by hand, not blind-scored):** Helium was the best: it took and held cities, avoided stronger armies and calmed unrest, but Nicaea fell to two Georgian armies. Luna low was cautious and spent too little; France parked two armies next to a 20-unit army at shown odds of 0.5-0.58 and lost both. Player2 gave full, sensible turns (built, recruited, raised armies) but was slow. `qwen3.5:9b` named the right dangers and then sent few or impossible orders: Gondor built nothing in 6 turns and went from 9,000 to 31,185 gold. No faction repeated the same failing order without end.
- **Open, start of the game:** the first launch of Dawnless Days failed. The start snapshot was written, but the first `state_reader` request got no answer in 20 s. The next launch worked. That code is not changed by the pull request; cause unknown.
- **Open, no movement at the turn start:** in 7 of 46 listed armies of `final_lotr` (none in vanilla and MK 1212). Older than this branch: 36 of 813 in the two Dawnless Days runs of 6 December. Cause unknown.
- **Not tested:** Age of Justinian 555 (needs a start save), Haiku (Luna and Helium did not run out), `early` mode with Player2 or Ollama, the same turns on the old code. The unit tests were not run, so the new `CodexClosedSessionTests` has never been run.

## 26 December 2026: recordings of the final check read once more, four fixes for mode `early` (`verify_vanilla`, `verify_mk1212`)

- **How:** three read-only reviews, one per campaign (`final_vanilla`, `final_mk1212`, `final_lotr`). Age of Justinian was dropped by the user.
- **Fixed, all new with `early`:**
  - Our own early buildings were counted as spending of Attila's AI, so the next draft was shown too little gold (Nicaea turn 6: 3,925 shown, 11,807 real). `treasury_before` is now read before our first order, and `force_management.treasury` is projected as well.
  - A new move or attack from a front agent deleted the drafted recruits of that army (Western Rome turn 6: 6 recruits). They now stay unless the agent orders other recruits or cancels the army.
  - Front agents attacked neutral factions. Their rules now say that this is refused, and they see the strategist's `avoid`.
  - The note to the ruler about skipped orders came from an older map and could name the wrong ones. It is now written from the orders that were really skipped.
- **Live, `early`, turns 1-3 each, Luna low and Helium low:** vanilla 41.7, 29.4, 37.6 s; MK 1212 62.3, 44.7, 55.7 s. No errors, files restored. MK 1212: 3 to 5 early orders per faction on turn 1 and spending of Attila's AI logged as 0; the gold in all 6 drafts was equal to the gold at the hold. Vanilla turn 3: the agent changed the march of army 250 and its 3 drafted recruits were kept (then refused, the unit was not on offer). `avoid` was in all 4 agent prompts of that turn. The corrected note and a refused attack on a neutral did not come up. France's first army check found no matching snapshot and was made at the hold instead.
- **Left as it is (`early`):** a draft does not wait for a strategy review that is still running (2-25 s late in three cases); a slot freed by a demolition is built on in a later turn.
- **Older problems, open:**
  - An attack or march that runs out of movement goes on in the next turn although the model wants something else and is not told. Rohan lost Theodred's army this way (`final_lotr` turn 7). Next-turn battles of this kind: 4 of about 219 recorded ones.
  - All Rohan forces have no movement on turns 4 and 7, in the runs of 6 December too. Probably the Rohan script of the mod, not proven.
  - `enter_settlement` into a city with an army inside merges the armies and is reported as `settlement_not_entered`.
  - Odds can name an army that cannot reach the target this turn; `exposure_1t` leaves out enemy armies at sea; `outer_staging_retry` can give two armies the same tile; prices in MK 1212 are often shown too high; `raise_army` accepts units the city does not offer.
  - A strategy review on Ollama blocks the turn calls of the same local model (all three slow calls of `final_lotr`).
- **Unit tests:** not run. New: `test_drafted_recruits_survive_a_new_attack_but_not_new_recruits_or_a_cancel` (its cases were checked once by hand).

## 26 December 2026: eight older problems fixed (`fix8_lotr`, `fix8_mk`, no-LLM probes)

- **Unfinished orders:** an attack or march that stopped short is now shown to the model on the next turn, and `hold` really cancels it (a one-tile step). Control run: Rohan's army 28 attacked on turn 6, got no orders on turn 7 and was gone on turn 8. With the real `hold` code it was alive on turn 8. A `move_to` onto its own tile did not cancel the attack.
- **No movement for all Rohan forces:** the reading is wrong. On such a turn army 28 marched from (416,356) to (394,346). When every force of a faction, at least two garrisons included, reads as spent, its armies now count as full and are marked `movement_estimated`. Seen in 8 of 769 recorded faction turns.
- **MK 1212 building prices:** the DLL now reads the game's own price from the build list. The first version read the wrong field (offset 4 instead of 8) and gave nothing. After the correction 4 of 4 buildings cost exactly the price read (3375, 2250, 1500, 3375).
- **Odds** prefer an army within about one turn and otherwise show the distance (`far=`). **`exposure_1t`** counts enemy armies at sea for port cities. **Staging retries** no longer give two armies one tile. **Entering an occupied city** is reported as `merged_into_city_army` or refused beforehand.
- **Ollama:** turn calls now interrupt a strategy review of the same model. Shown with a stand-in server only (about 1 s per turn call while a review runs); not proven with a real model.
- **Live:** `fix8_lotr` 3 End Turns, 24 valid and 11 refused orders, no errors. `fix8_mk` in mode `early`, Terra low, 57.7 and 69.5 s, 35 valid and 0 refused, no errors. Files restored.
- **Unit tests:** all test files run in parallel, the bridge tests on Lua 5.1 (the version Attila uses): 61 of 61. One outdated test (it expected one session per turn, the default is three) was corrected and passes. Still failing: `test_falls_back_to_another_loopback_address`, because a real Ollama runs on this PC.

## 26-27 December 2026: night test, part 1 (`cmd_*`, `probe_deals*`, `ab_*`, `ab2_*`)

- **Every order type without a model** (scripted answers through the real pipeline): `cmd_mk`, `cmd_lotr`, `cmd_van2`, 14 End Turns, 320 valid orders, no errors, files restored. Not covered: siege orders. `cmd_van` sent no orders (mistake in the test script) and serves as a timing baseline: 32-34 s per End Turn.
- **`military_access` and `make_tributary` had never worked** (0 of 7 and 0 of 9 proposals reached the other side). Both need extra deal terms that the DLL did not set: the length of the access (the game's own deals use -1 in both directions) and who becomes the tributary. Fixed in `state_writer.cpp`. `probe_deals5`: 125 of 200 proposals are now evaluated, the rest is not allowed by the game. `probe_deals6`: access accepted twice for gold and listed on both sides by `query_treaty`. No faction agreed to become a tributary. The opposite flag was tested on purpose and made us the vassal (`probe_deals4`), so the direction used is right by elimination, not seen in an accepted deal.
- **Mode `early` dropped good attacks:** the draft expects MUSTER to be over at the next turn start. When Attila's AI had mustered the army again, the drafted march was refused. Nicaea lost an attack on a city with 4 weakened units this way (`ab_early_mk1212_helium` turn 3). The missing `set_stance` DEFAULT is now added when the draft is checked (`leave_muster_first`), no prompt change.

## 27 December 2026: night test, part 2 (`cmd_siege*`, `edge_*`, `long_*`, `probe_mt`, `probe_muster*`)

- **Attack on a city taken earlier in the same turn:** two armies were sent against Montpellier, the first took it and the second would have attacked its own faction's army. The bridge now refuses that order. Seen live in `cmd_siege2` turn 3. Attila fought both walled cities at once, so no lasting siege arose: siege equipment and `maintain_siege` orders could not be tested (see part 3).
- **Armies in MUSTER cannot march to an attack while recruits are in training** (`probe_muster` to `probe_muster4`). Théodred had ordered three units and one had arrived. The game kept him in MUSTER, `set_stance` DEFAULT gave back only his movement, and `attack` answered "ok" without effect. Plain marches worked, a march right beside the enemy did not. One turn later the recruits had arrived and he was in DEFAULT. In 61 recorded resets the stance changed once. Attacks on an enemy at the gate do work (4 recorded victories). The prompt had promised a same-turn attack; that sentence is corrected, and so is the follow-up message.
- **Minas Tirith (Dawnless Days) lets no field army in:** 11 of 11 entries failed, by both commands, from every side, with full movement and no siege (`probe_mt`). The model kept trying and planned as if the army were inside. A city that refused an army now shows `entry_refused` with the turns; the first successful entry clears it.
- **Timeout errors** carried the whole command line with the system prompt (18 KB) into the log. They now name only the program. A temporary folder still in use no longer ends the Codex client with a traceback.
- **Edge cases:** four LLM factions with a 3 s player turn (69.9 s per End Turn, no errors), model calls that all time out (turn goes back to the game, 2 of 2 End Turns completed), modes `economy`, `click`, `next`, and continuing a saved campaign in `early`: no turn errors.
- **MK 1212, England as the player:** End Turn stays grey on turn 11 without a visible window. It also happens without any LLM code (`blk_native`), so it belongs to the campaign. Long MK 1212 runs are compared up to turn 10.
- **Mode `early` often saw nobody to trade with:** a draft cannot ask the game who accepts trade, and every accepted deal, war or new city discarded the last list. The draft then read an empty `verified_trade_partners`. Over six pairs of runs `early` proposed 125 deals and the old version 200 (accepted: 24 and 50). Drafts now use the last list without present partners and enemies; what is not possible is still dropped at turn start. All `early` rounds up to and including `long_early_mk1212_helium` have this handicap.
- **Orders carried out** over the same six pairs are otherwise similar (recruits 430 in `early`, 382 old). The count of "valid" orders is lower in `early` only because orders sent ahead are not in it.
- **`mtfix`:** `entry_refused` seen in the prompt from the turn after the failure; the model stopped trying to enter Minas Tirith and fought in the open instead.

## 27 December 2026: night test, part 3 (`long_*_vanilla_terra`, `long2_early_lotr_helium`, `probe_horde*`, `probe_siege_leo`)

- **Factions that began as a horde could not recruit after taking their first city** (old version too). The game keeps "may open a horde camp" set for them, so our DLL gave the army a camp, which ended its MUSTER, and the game refused every unit; the recruit list was empty as well. In `long_early_vanilla_terra` the Visigoths sat on 12,000 gold and were wiped out. The DLL now uses the recruitment of the province when the faction owns land there and the camp only otherwise. Same saved turn before and after (`probe_horde4`, `probe_horde5`): all recruits refused, then all accepted in MUSTER, and the army had 3 units instead of 1 on the next turn. An army raised this turn still cannot recruit before the next one.
- **Shortened turns hid what the ruler can build.** With one conversation over three turns, turns 2 and 3 left out `build_options` and `adjacent` of a city when they had not changed. Over all recorded runs of this branch the model built in 20-41 % of the cities with a visible list and in 4-5 % of those that only said "same as last turn"; small factions ordered 1.14 instead of 1.82 buildings a turn. These two and the repair list of an unchanged city are now always listed, `slots` and the rest are still left out. No instruction was added.
- **Vanilla, Terra low, 20 turns, before these two fixes:** `early` 61.9 s, old 92.3 s, Attila's AI alone 44.4 s per End Turn. Western Rome 68 -> 54, 59 and 43 cities; Visigoths 0, 2 and 5.
- **Dawnless Days, Helium low, 20 turns, `early` with the trade fix (`long2_early_lotr_helium`):** 32.9 s, Gondor 19 -> 20, Rohan 14 -> 14 cities, no errors.
- **Sieges:** of 74 recorded city attacks from within 10 tiles, 72 started with movement left and 69 of those led to a battle at once, walled or not, so for LLM factions no lasting siege forms and the siege equipment orders have nothing to act on. Isengard never started a battle when attacked by Leofwine (`probe_siege_leo`), like Minas Tirith a matter of that map.
- **Unit tests:** `test_rolling_session`, `test_plan_ahead`, `test_unfinished_orders` 24 of 24, `test_faction_ai` 175 of 175.
- **Second round, Helium low:** Dawnless Days, 20 turns: `early` 32.9 s (Gondor 19 -> 20, Rohan 14 -> 14), old 42.5 s (16, 13). MK 1212, 10 turns: `early` 66.2 s (France 4 -> 5, Nicaea 4 -> 6), old 79.1 s (4, 7). The MK 1212 `early` run is the first with the lists always shown; none was hidden in its 20 drafts. Nicaea crossed the sea with two armies and took Constantinople on turn 10. No turn errors.

## 27 December 2026: night test, part 4 (`long3_*`, `long4_*`, `quota_early_vanilla_terra`)

First pairs with every fix of the night. Same saves, Legend prompt, 20 turns each. "Median" is per End Turn. "Old" is `a84fa15` with the same installed bridge.

| Pair | `early` mean / median | Old mean / median | Cities at the end, `early` | Cities at the end, old |
|---|---|---|---|---|
| `long3` Dawnless Days, Helium low | 37.8 / 35.4 s | 48.9 / 43.8 s | Gondor 20, Rohan 13 | Gondor 20, Rohan 13 |
| `long3` vanilla, Terra low, turns 1-14 only | 61.0 / 54.8 s | 79.2 / 82.3 s | West Rome 55, Visigoths 6 | West Rome 55, Visigoths 4 |
| `long4` vanilla, Terra low | 77.3 / 56.1 s | 123.0 / 87.4 s | West Rome 59, Visigoths 6 | West Rome 60, Visigoths 8 |

- **`long3_old_vanilla_terra` counts only until turn 14:** the Terra quota ran out and every call failed from turn 15 on.
- **Codex stalls:** in `long4` single calls hung for 318 and 323 s (old) and a draft wait lasted 252 s (`early`); follow-ups of 60 and 65 s in `early`. They make the means unreliable, so compare medians. The cause is not known; one log names an error event of the Codex app-server.
- **Building gap closed:** West Rome's accepted buildings `early` / old: 70 / 64 (`long3`, 14 turns) and 85 / 94 (`long4`, 20 turns). The Visigoths now recruit (23 and 24 units in `early`, none in `long_early_vanilla_terra`).
- **Fixed: repairs on a slot where Attila already works.** Only `early` had these refusals (7 in `long3_early_vanilla_terra`, 10 in `long_early_vanilla_terra`, none in ten old runs), because a draft is written before Attila starts its own repairs. They are now dropped when the draft is settled. `long4_early_vanilla_terra`: none in 20 turns.
- **Quota used up (`quota_early_vanilla_terra`):** both End Turns completed in 42 and 43 s, the LLM factions got no orders, and the log names the usage limit and its reset time. The old version showed "no rollout found for thread id" instead.
- **Won city attacks without a capture** happen in both versions (old 5, `early` 6 over all comparison runs), when several enemy forces stand at the city and are beaten one after another.
- **Time of the first MK 1212 pair over 10 turns:** `early` 68.2 s, old 80.2 s. (The blocked turn 11 is not counted.)
- **Tests with the game closed:** `test_faction_ai` 175 of 175, and the full suite by file afterwards: 714 of 715. The one failure, `test_falls_back_to_another_loopback_address`, also fails in `a84fa15` here, because a real Ollama is running on this computer. `test_state_writer` needed a `lupa` for Python 3.12; the copy in `gpt_tools/runtime` is for 3.13.
- **Quota at the end:** Terra 55 % of the 5-hour window; stopped there because another campaign would have passed the agreed 70 %. Sonnet was not needed.
- **Tokens, `early` against old, per LLM turn over all eight long pairs:** new input 10-39 % more, output 8 % less to 12 % more, and 15-46 % more input when a cached token counts as a tenth (an assumption, not a measured price). The drafts themselves need fewer new tokens than the old plan (15,000-16,000 against 18,000-20,000); the front agents add 6,000-11,000. Strategic reviews are left out on both sides, because the old version does not log theirs.
- **`PLAN_AHEAD` is now `"early"` by default** (the user's decision). All tests pass with it, apart from the Ollama one above.

## 27 December 2026: when front agents are asked, and with which gold (`fr6_early_vanilla_helium`)

- **Recorded calls:** 324 front agents in eight long `early` campaigns, 119 changed the orders. With an order that had become impossible 69 of 84 did; with only soft news (others moved, a city threatened) 41 of 205.
- **Fewer calls (`change_filter.worth_a_call`):** a garrison, odds or strength of others that stand still and that no drafted order targets, and an own army that only recovered, no longer wake an agent or cause the late call to the drafting session. In the recorded runs about 30 calls had no other reason; 2 of them changed an order. An agent that is asked still sees everything. Skipped news is in the audit (`early_check.left_alone`).
- **Gold per front (`front_checks.front_gold`):** it was the gold divided by armies, so 46 of 160 fronts with drafted recruits read too little although the realm could pay. Now the cost of the front's own drafted recruits plus a share of the rest. Offline, 12 such cases asked again with Helium low: 42 of 48 drafted recruits kept with the old figure, 45 with the new one. A small effect, one case.
- **Live, vanilla, Helium low, 6 turns:** 44.6 s per End Turn, no errors, 12 of 12 army checks worked, 24 agents asked, 6 changed orders, **1 front left alone**. So the saving is small; no repeat with the old trigger was played. One 20-turn comparison was started and stopped after a turn (`fr_early_lotr_helium`, no result).
- **Looked at and left as it is:** the agents' rules (11,300 characters) and news of threatened cities, which led to good corrections.
- **Tests:** all pass except `test_overlay_setwindowpos_handles_64bit_hwnd_topmost_and_notopmost`: Windows refuses the topmost window on this desktop at the moment. It passed earlier the same day and neither the overlay nor the test changed.

## 27 December 2026: the slow first packet, hung calls and conversation length (`fx7_`, `roll1_early_vanilla_terra`)

Ideas came from two read-only subagents (tokens, speed) and were checked against the recordings.

- **Slow first packet, cause found:** before every command Attila's Lua decodes the last `result.json`. After `watch_prep` / `watch_click_prep` it held the prepared briefing (20-88 KB). File size against the first packet's wait: r = 0.92 over 192 turns. `write.write_command` now removes `prepared` from that file first (`drop_prepared_from_last_result`); the full receipt stays in `results/<id>.json`, all other fields and the file time stay. Only Python changed. **Live: 2.1-2.7 s before, 0.03-0.05 s in all 16 held turns after.**
- **Hung calls:** a draft gets three times the faction's usual time (at least 75 s), then a new session with the normal limit; a front agent gets the time of the draft, 25-60 s. A Codex timeout now names the last error event. Unit tests only: nothing hung in these runs.
- **Old follow-up text in new drafts:** after a front follow-up the next draft began with that whole message, including "return only new orders" (11 of 40 drafts of `long4_early_vanilla_terra`). Now only the orders are carried over. 0 of 16 drafts had it.
- **Conversation over three turns, Terra (recorded):** West Rome turn 1 / 2 / 3 needed 23,000 / 24,000 / 23,300 new and 2,700 / 26,700 / 50,700 cached tokens; Visigoths 11,300 / 9,400 / 9,300 new and 1,600 / 13,500 / 22,400 cached. Drafts were not faster (22 / 24 / 24 s and 13 / 13 / 14 s).
- **Helium (recorded, 21 conversations without late calls):** 45,500 new and 65,900 cached for three turns, against 48,100 for three first drafts. Drafts of turns 2-3 took 6-7 s instead of 10 s. A tie in tokens, so it stays on. Claude was not measured and keeps 3 turns.
- **Live, Terra, new conversation every turn, 6 turns:**

| Turns 1-6, vanilla | long3 (3 turns) | long4 (3 turns) | roll1 (new each turn) |
|---|---|---|---|
| Mean End Turn | 57.4 s | 54.0 s | **33.1 s** |
| Held per faction turn | 14.2 s | 13.0 s | 4.9 s |
| New / cached input per faction turn | 24,000 / 38,500 | 23,100 / 31,300 | 18,700 / 16,800 |
| Cities at turn 6, West Rome / Visigoths | 64 / 6 | 67 / 5 | 64 / 4 |

- **How to read it:** without an LLM the same six turns took 32.6 and 36.1 s. Not all of the gain comes from these changes: about 9-10 s is the freeze (estimate), the rest is fewer follow-ups and Codex answering faster at that time of day (West Rome's draft 16 s instead of 25-34 s). One run of six turns does not prove equal play in the long run.
- `ROLLING_SESSION_TURNS` no longer applies to Codex (`rolling_session.rolling_window_for`). No turn errors in either run; saves and mod list restored.

## 27 December 2026: Claude's conversation length and code cleanup (`cl3_early_vanilla_sonnet`, `cl3_roll1_vanilla_sonnet`)

- **Claude Sonnet low, vanilla, 3 turns, one conversation over three turns against a new one each turn.** Cost in input tokens, with cache writes counted 1.25 and cache reads 0.1. Turn 1 is left out: the second run found the first run's prompts in the cache.

| Drafts of turns 2 and 3 | One conversation | New each turn |
|---|---|---|
| West Rome | 90,300 | 72,600 |
| Visigoths | 31,900 | 28,800 |
| Sum of draft times | 101 s | 97 s |

  Claude now starts a new conversation every turn, like Codex. Mean End Turn 59.0 s and 53.3 s; three turns each, too few to compare play (West Rome 68 / 68 cities, Visigoths 4 / 5).
- **The second run was played with the cleaned code:** no turn errors, saves and mod list restored.
- **Bug fixed:** `run_turn.py` used `copy.deepcopy` without importing `copy` (in the uncommitted review fixes): a session that died in the middle of a turn would have raised a `NameError` instead of planning again.
- **Removed:** plan-ahead modes `next`, `click`, `economy`, the shadow mode (`--shadow`), and the switches `PLAN_AHEAD_SHADOW`, `PLAN_AHEAD_SHORT_CHANGES`, `ECONOMY_GOLD_SHARE`, `EARLY_ARMY_CHECK`, `FRONT_AGENTS`, `FRONT_FOLLOWUPS`, `COMPACT_NOTABLE_FACTIONS`, `COMPACT_OUR_FACTION`, `TERRAIN_MAP_MODE` with the code behind their other value; tools `compare_drafts.py`, `replay_two_part.py`, `replay_helpers.py` and the `review` action of `replay_models.py`; functions and imports nothing used. `two_part_turn.py` is now `early_turn.py`.
- **Kept on purpose:** the Tkinter window in `launcher/app.py` (fallback when the web window cannot start), `SETTLE_CHECKS` and `COMPACT_PROMPT_TEXT` (new, a way back if a mod causes trouble), `split_turn` and `building_shortlist` (offered in the app).

## 27 December 2026: old planning options removed (`cut2_early_vanilla_terra`)

- **Removed at the user's request, without a fallback:** the app options "Turn planning" (`building_shortlist`, `split_turn`) and "Pre-plan while others play", with `split_turn.py`, `TURN_PLANNING_MODES`, `SPECULATIVE_PREPLAN_ENABLED`, `--pre-plan`, the check whether an old draft still fits, and its re-plan prompt. Unknown settings in a saved profile are ignored. `speculative_plan_step1` is now `draft_turn`; `test_opt_in_turn_planning.py` is now `test_directed_movement.py`.
- The prompts of the normal mode are unchanged (same checksum over 64 prompts). The guard `expected_held_turn` stays in the bridge's Lua; Python no longer uses it.
- **Live, Terra low, 3 vanilla turns:** no errors, all 6 drafts used, saves restored. End Turns 45 / 47 / 43 s; `roll1_early_vanilla_terra` had 37 / 29 / 35 s on the same turns. Attila's own part was the same (about 24 s). The LLM turns took longer: more follow-up checks, slower calls, and a late call to the drafting session on 3 of 3 West Rome turns (1 of 3 there; 2 to 4 of 6 in other runs) for reasons the rules already had, such as too little gold for a drafted recruit. So 33 s is a good run, not the usual value.

## 27 December 2026: last unused code removed (`final_early_vanilla_helium`)

- One read-only review of the whole repository; every claim was checked before anything was removed: statistics of the shared conversation that nobody read, unused constants and parameters, the never offered `new_plan` answer, and `ai_agent/faction_ai/HOW_IT_WORKS.md` (described Scotland prompts that do not exist; `docs/agents/architecture.md` covers it). The report key `speculative` is now `draft_status`. `build_release.py` names nine newer modules; no release was built to test it.
- **Live, Gemini Helium low, 2 vanilla turns:** no errors, all 4 drafts used, the shared conversation continued on turn 2, 42 of 42 game actions accepted, saves restored. End Turns 52 / 35 s.
- **Left for later:** the diplomacy offer prompt is written twice in `planner.py` (65 equal lines), likewise part of the strategy prompt; the switches `AGY_JSON_SCHEMA`, `WAR_MODEL` / `WAR_THINKING` and `PEACEFUL_OBSERVER_FACTION` never leave their default.

## 27 December 2026: the first faction did not draft during the player's turn (user's playtest of the release build)

- **Setup:** Simple mode, vanilla, player `att_fact_iuti`, Franks, Saxons and Geats on Claude Sonnet low, `early` mode.
- **Seen:** End Turns of 74.7 s (turn 1) and 63.2 s (turn 2). The Franks, who act first, were held 46.3 and 35.8 s, of which 21.3 and 19.6 s were spent waiting for their draft. Saxons and Geats were held 1.5-4.8 s.
- **Cause in turn 2:** the turn-start snapshot was ready, but the app's check for destroyed rivals (`on_player_turn_fn`) replaced `state.json` before the watcher used it, so the draft only started at the End Turn click. `run_live_test.py` has no such check, so the test runs did not show it. In turn 1 drafts start at the click by design, because the play order is not known yet.
- **Fix:** `watch_turns._poll_until_hold` uses the snapshot before it calls `on_player_turn_fn`. Checked with a simulated game (old code loses the draft, new code starts it). Not yet checked in a live game.
- **Second playtest, same setup, new campaign on a build made after that fix:** first End Turn 65.1 s, Franks held 39.1 s, 22.6 s of it waiting for their draft. The fix does not cover the first round: the watcher had been connected for 54 s, but drafts of that round started at the click.
- **Change:** when the watcher connects during the player's turn, it takes one snapshot at once and drafts all factions of that round (`draft_on_connect`). What the player does later in that turn is only seen by the army check. Simulated only, not yet live.
- **Turn 2 of the same game: the first fix did not work.** Franks held 30.2 s, 24.4 s of it waiting for their draft (about 375 s of player time unused). The bridge files show why: Attila reported the player's turn at 14:03:57.30 and took the turn-start snapshot at 14:03:57.43, so the rival check still ran first. It now waits until the snapshot was used, 5 s at most (`TURN_START_SNAPSHOT_WAIT_S`). A simulated game with this order fails with the old code and the first fix and works now. Not yet live.
- **Live check of both changes (`first_faction_fix`):** disposable vanilla T1 save, observer `att_fact_axum`, Franks, Saxons and Geats on `gpt-6.1-terra` low, 45 s in each player turn, `run_live_test.py` wrapped so that the app's real `_rivals_need_change` ran at every player turn. 4 of 4 End Turns, no errors. All 12 drafts started in the player's turn (first round: 4 s after the watcher armed its holds), no faction waited for its draft (0.0 s, before 20-24 s for the Franks). Franks held 5.5 / 0.8 / 0.9 / 3.0 s; End Turns 33.7 / 48.0 / 33.3 / 36.8 s. The rival check still ran once per turn. Protected files restored with matching checksums. Not tested: the rebuilt app itself, Claude Sonnet, other mods.

## 27 December 2026: battle `sassanid_defend1` (LLM defends, 8 ERE v 12 Sassanids at experience 2) - LOST

- **Setup:** `ascii_sassanid_defend.json --role defender`, officer and general both `claude-sonnet-5-6` low, vanilla, one run. 49 officer calls, 8 general calls, no model errors. Protected files `unchanged`. Log: ignored `runtime/ascii_sassanid_defend1.jsonl`.
- **Result:** results flag `loser` at 374 s. Last officer round 82 v 873 standing. `esc_menu_battle` was opened before the results screen, and the user confirmed ending it by hand; it was already lost. No Windows crash event. The runner reported `attila_exited`.
- **Standing:** 1199 v 1379 at 196 s, 989 v 1190 at 251 s, 673 v 995 at 294 s, 405 v 954 at 314 s, 201 v 910 at 347 s.
- **General too late:** first enemy visible at 2 s, 11 of 12 at 196 s, all 12 at 204 s. First plan asked at 204 s, applied at 212 s, when the cataphracts were already attacking.
- **Formation lock hurt:** spears C got `form line` at 243 s and still showed `forming` while in melee in 9 officer rounds (251-300 s); its attack orders were refused.
- **Cataphracts c:** A and B cut them to about 40 of 80, then left them at 251-257 s ("Stop chasing the broken cataphracts"). They came back into archers F and G and ended with 301 kills, the most of any unit, 34 men left.
- **Enemy missile units were left alone:** two bowmen and two horse archer units ended at 160, 152, 80 and 80 men with 352 kills together. Our infantry spent the fight on the immortals and Dailamites.
- **Good:** elephants shot down from 24 to 2 men by 237 s; cavalry H made 142 kills.
- **Speed, Sonnet 5.6 low:** officer median 4.17 s (p90 6.6), general 5.81 s. Sonnet 5.5 officer in `field_defend1`: 2.38 s. 5.6 generates faster (92 v 46 tokens/s over the whole call) but used 375 v 120 output tokens per officer call. In the fight its visible reply was a median 21 characters, so nearly all of that is thinking. During the fight an officer call came every ~5.5 battle seconds, not 3.
- Different enemy and scenario than `field_defend1`, so this does not compare how well the two models play.
- **Changed after the run (not yet live):** the general starts when half of the enemy units are visible (was all); a forming unit takes orders again once a visible enemy is within 40 m.

## 27 December 2026: battle `sassanid_fair1` (LLM defends, 8 ERE v 9 Sassanids, no experience) - WON

- **Setup:** new spec `ascii_sassanid_defend_fair.json`: as `ascii_sassanid_defend.json` without one cataphract, one bowmen and one horse archer unit, experience 0. Officer and general `claude-sonnet-5-6` low. One run, 152 officer calls (93 `wait`), 25 general calls, no model errors. Protected files `unchanged`. Log: ignored `runtime/ascii_sassanid_fair1.jsonl`.
- **Result:** winner 1 at 810 s, results flag `default`: 443 v 0 standing (218 enemy men left, all routing). Enemy commander dead, ours alive.
- **The two changes of this day were not really tested:** the first plan was asked at 64 s, when all 9 enemies were already visible, and no unit was attacked while forming.
- **Good:** archers shot the elephants from 24 to 2 and the bowmen from 160 to 57 before the main fight. The immortals d came forward alone and were surrounded (156 to 12 men, 478-539 s). In the long melee the general kept units in their fights and the officer mostly answered `wait`.
- **Bad:** the horse archers i made 221 kills and lost 6 men; they were first given as a melee target at 685 s. The cataphracts broke archers F (160 to 14 men) around 408-478 s. Cavalry H was lost after joining the infantry melee. Three infantry units went for the enemy general from 721 s while i kept shooting.
- **Gaps:** around the cataphract charge 24-30 battle seconds passed during single officer calls of at most 7 s, because the user fast-forwarded there (confirmed); the loss of F is not a fair measure of the models.
- **Speed, Sonnet 5.6 low:** officer median 2.82 s (p90 4.2, 237 output tokens), general 4.14 s. Faster than in `sassanid_defend1` (4.17 s, 375 tokens); officer calls every 3 battle seconds in the fight.

## 27 December 2026: battle `sassanid_attack1` (LLM attacks as 9 Sassanids v 8 ERE on native AI) - WON

- **Setup:** new spec `ascii_sassanid_attack.json`: the armies of `ascii_sassanid_defend_fair.json` swapped, no `timeout_winner`, so the AI defends. `--role attacker`, officer and general `claude-sonnet-5-6` low. One run, 67 officer calls (37 `wait`), 13 general calls, no model errors. Protected files `unchanged`. Log: ignored `runtime/ascii_sassanid_attack1.jsonl`.
- **Result:** winner 1 at 338 s, results flag `default`: 813 v 0 standing (106 enemy men left, all routing), 1064 v 1200 at the start. Enemy commander dead, ours alive (46 of 80, 337 kills). With `sassanid_fair1` the LLM has now won this matchup from both sides, one run each.
- **Good:** general A and cataphracts B went wide to the west, rode around behind the line, destroyed both archer units (199-229 s) and then charged the rear of the infantry (266 s on). Infantry held the front meanwhile. A and B made 594 kills together.
- **Bad:** horse archers I went alone to the east, were caught by the enemy cavalry at about 122 s and destroyed (80 to 5 men by 199 s).
- **Elephants did not fight:** 24 of 24 men, 1 kill. They stood at about (-94, 119) from 101 to 298 s through six accepted attack orders on targets about 105-140 m away. They carry bows (`att_bow_composite_horse`, range 150 m, ammo); when a target was 161 m away they walked until it was about 149 m away and stopped. So `attack_unit` most likely makes them stop at bow range and shoot. The mounted general has the same bow but did charge. The unit row shows `busy` and no ammo or range for elephants, so the models could not see it and kept planning around an elephant charge.
- **Speed, Sonnet 5.6 low:** officer median 3.37 s (p90 5.8, 308 output tokens), general 5.10 s; an officer call about every 4 battle seconds in the fight.

## 27 December 2026: new order `charge` for units with bows (`live_tests.py charge`, no LLM)

- **Order:** `A charge c` = bridge verb `charge`: melee mode on, then `attack_unit`. The unit's next attack, move, place or halt turns melee mode off. Elephant rows now show ammo and range. Spec `charge_lab.json`: 2 elephants, Persian bowmen and horse archers v 4 legio held by script.
- **Run 1:** elephants on `charge` reached 11.9 m and made 105 kills. The rest is not usable: the native AI had gathered its units in the centre before the script took them, so lanes 1 and 4 were about 450 m from their targets. The foot archers did not move (target about 179 m away, visibility at the time of the order not recorded).
- **Run 2** (legio teleported back, 134-141 m away): **elephants reached 3.1 m, foot archers 5.1 m.** The user saw them charge. After falling back, the archers shot 188 arrows on a plain `attack`, so the switch back works.
- **Not checked:** the horse archers on `charge` and the control elephants on `attack` did not move or shoot; their targets were not visible to our side, and orders on unseen targets do nothing. The suite therefore ended `verified: false` for those lanes.
- The charging elephants dropped from 24 to 2 men within 25 s against a standing legio (24 kills in run 2).
- **Why flanks were cancelled in `sassanid_attack1`:** at 232 s the officer sent spears E around the east side (`E to 24,11`), but the general's plan, asked at 229 s, arrived at 239 s with `E attack b` and replaced it. At 266 s the officer moved general A around, and the plan asked at 274 s (which had seen that order) sent him straight at the enemy general.
- Offline: parser and prompt checked by script. Unit tests for `charge` were added but not run; the Lua one also needs `lupa`, which is not installed.

## 27 December 2026: `attack ... via`, officer orders kept, and battle `sassanid_attack_hard1` (LLM as 9 Sassanids v 11 ERE at experience 2) - WON

- **New order:** `A attack c via 24,05` / `A charge c via 24,05` = bridge verb `attack_via`: go to the cell, then attack without a new order. The Lua tick starts the second leg within 30 m of the point once the target is visible; `via` per unit is in the state; any new order replaces it.
- **Plans keep newer officer orders:** `apply_plan` drops the general's order for a unit the officer ordered at or after the tick the general was asked (`kept_officer_orders` in the log); the officer reads "Not changed, ordered by you meanwhile".
- **Checks:** 68 tests in the four battle test files passed (Lua ones with `lupa` installed outside the project). Live `live_tests.py via`, no LLM: foot archers and horse archers went to their point and then started the charge on their own (horse archers to 6.6 m of the target); Attila was stopped early at the user's request, so the suite reads `verified: false`.
- **Battle setup:** `ascii_sassanid_attack_hard.json`: as `ascii_sassanid_attack.json`, Romans plus one legio, one sagittarii, one equites promoti, all at experience 2. `--role attacker`, both models `claude-sonnet-5-6` low. 81 officer calls, 14 general calls, no model errors. Protected files `unchanged`. One run.
- **Result:** winner 1 at 383 s, flag `default`: 657 v 0 standing (145 enemy men left, all routing), from 1064 v 1600. Enemy commander dead, ours alive.
- **Cavalry:** A and B went around the west side, routed all three archer units one after the other (204-282 s), then came back into the infantry's rear. 768 kills together, 1 man lost.
- **Elephants:** stood at bow range on `attack` from about 161 to 191 s (3 kills by arrows at most), then `charge e via 17,10` at 197 s. 330 kills by 362 s against units already fighting our infantry; worn down to 1 man by 362 s and gone by 365 s. Previous battle: 1 kill.
- **`via`:** 5 orders given, 1 of them dropped by the rule above, 2 reached the second leg (elephants 213 s, cataphracts 317 s).
- **Horse archers lost again:** sent alone to the east, caught by the enemy cavalry at 191 s, 80 to 10 men by 252 s, 4 kills. Same as `sassanid_attack1`.
- **Side effect of the new rule:** when both models are asked from the same picture, the officer's order wins. That dropped the general's opening order for 6 units (27 s) and 5 orders at 191 s.
- **Speed:** officer median 2.89 s (p90 5.4), general 5.27 s.

## 27 December 2026: drawn formations, `pikewall`, orders shown only when usable (offline only)

- `form` line/column/square/archers_* replaced by a drawing (`form 19,17 N gap 40` + rows of letters). Two faults of the old one: units were placed by where they already stood, not by letter order; neighbours were always 40 m apart while spec-built foot units are 20 m wide.
- `pikewall on|off` (`form_pike_wall`); facts "Archers and horse archers lose in melee", "Spears and pikes ..." (only with pikes); a plan and an officer order from the same picture: the plan wins.
- 35 tests in the order/prompt/planner files passed. No battle played with any of this yet; `sassanid_attack_hard2` was stopped while loading (no result, protected files `unchanged`).

## 27 December 2026: battle `pike_defend1` (LLM as 4 menaulatoi + guards, 2 sagittarii, 1 cavalry v 9 Sassanids) - closed early, no result

- `ascii_pike_defend.json`, `--role defender`, 22 officer and 2 general calls, no model errors. Closed from the Esc menu at 246 s, about 10 s into the melee: 1012 v 1055 standing (from 1200 v 1064). Protected files `unchanged`.
- **Drawing used at once:** `form 18,12 N gap 24`, rows `B C D E / . F G . / . A H .`; all units reached their places.
- **Pikes not used (seen by the user):** `form_pike_wall` was sent once per unit (B, C at 20 s; D, E at 161 s) and accepted, but all four units had 0 kills. Cause unknown: the engine gives no readback. D and E got `place`/`face` orders after it, B and C did not.
- **Our map misled the officer:** 24 m spacing on 20 m cells drew the line as columns 16, 17, 19, 20. It read a hole and spent 20-161 s "closing the gap" with whole-cell moves; at the end C and D were ordered 6 m apart (on top of each other) and D, E got their wall 141 s after B, C.
- `D to 18,12 facing N` was rejected 4 times (2 rounds), although our own order text is written that way.
- Horse archers made 110 of their 187 kills.

## 27 December 2026: `live_tests.py pikes` (no LLM) - pike units start in the pike wall, `form_pike_wall` is a toggle

Four menaulatoi, each charged by savaran cataphracts, 40 s of fighting, one run. The user saw pikes down on the two outer units only (no order; sent twice).

| Sent | Pike kills | Pike men left (160) | Cavalry left (80) |
|---|---|---|---|
| nothing | 30 | 145 | 50 |
| wall once | 0 | 100 | 80 |
| wall once, turned away and back | 0 | 109 | 80 |
| wall twice | 31 | 141 | 49 |

- So in `pike_defend1` our `pikewall on` took all four units OUT of the wall. Fixed: tracked as on from the start, `on` is sent only after `off`; prompt says so. 71 tests in the four battle files passed; not yet live.
- Also changed: the picture shows a standing formation with its true gap; `A to 12,05 facing N` accepted.
- Unknown: whether the wall survives a rout or a long move, and whether campaign battles start the same way. Protected files `unchanged`.

## 27 December 2026: battle `pike_defend2` (same as `pike_defend1`, pike wall tracking and formation picture fixed) - LOST

- 91 officer and 12 general calls, no model errors; winner 2 at 528 s, flag `loser`: 0 v 338 standing (from 1200 v 1064). Officer median 3.30 s, general 5.73 s. Protected files `unchanged`. One run.
- **Formation:** `form 19,17 N gap 25`, `B C D E / . F A G / . . H .`, then no repositioning until contact (the false hole did not come back).
- **Pikes worked:** final kills B 75, C 127, D 87, E 100 (0 each in `pike_defend1`). Elephants were gone before they did damage (2 kills seen). Cavalry H made 90 kills.
- **Lead until about 440 s:** 578 v 478 standing at 425 s, 551 v 396 at 441 s; then 324 v 404 at 479 s. Our general's unit routed between 479 and 483 s, C and E by 519 s.
- **436 s:** officer sent C and E out of their places with attack orders. C had 118 kills and got none for the next 30 s (its opponent d had just routed). **458 s:** the general took C out of the wall because "it has no kills so far"; the row only shows kills of the last 20 s. The officer did the same with E.
- **Archers in melee:** the general sent G around to charge (313 s): 159 to 60 men and routed by 376 s, about no kills gained, although the prompt says archers lose in melee.
- **Enemy shooters:** persian bowmen 99 kills with 1 man lost, horse archers 137 kills. Nobody attacked the bowmen.

## 27 December 2026: abilities and formations for the LLMs (`ability_lab2`, `ability_lab_dd`; no LLM) - work

- Four vanilla sessions and one Dawnless Days session, protected files `unchanged` each time. Two probe additions: `try_unit`, `ui_click parent/child`.
- State was read from the game's own ability buttons and effect icons; rules in `battle_bridge_technical.md` §5b.
- **Built:** `ai_agent/battle_ai/abilities.py` + `unit_data.ability_catalogue`. Data-driven, no ability keys in the code. The table (version 16) decodes fully for vanilla (133 rows), Dawnless Days (142) and MK1212 (142).
- **Finished code, scripted replies, vanilla:** 14 units discovered with exactly their abilities; after two rounds of orders 9 of 9 formations matched the buttons. `inspire i` refused twice and no longer offered; second `frenzy` rejected ("ready in 189s"); `scare` rejected with no enemy in range.
- **Dawnless Days, same code:** 8 units incl. Denethor and Balin with the mod's names and numbers; 7 of 7 formations matched twice; hero and unit abilities accepted, positive icons on four units that had none before.
- **Not shown:** how strong any ability is; MK1212 live; single-enemy war cry; a unit whose formation the game itself ends (tracking would be wrong until toggled). 74 tests in the four battle files passed; full suite not run. No LLM has played with this yet.
