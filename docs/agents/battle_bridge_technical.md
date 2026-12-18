# Battle bridge: technical overview

Status on 18 December 2026. Everything marked ✔ was verified **live** from game readback (positions, ammo, kills, wall health, phases) via `battle_bridge/live_tests.py` or direct bridge probes. How to run it: [HOW_TO_RUN_BATTLE_LIVE_TESTS.md](HOW_TO_RUN_BATTLE_LIVE_TESTS.md). Results: `docs/agents/experiment-log.md` (14, 17 and 18 Dec). Open work: `TODO_battles.txt`.

Goal: LLMs command every side of a battle (player army, enemy AI armies, allied armies of other factions). Nothing assumes "alliance 1 = us".

---

## 1. Pieces

| Path | Role |
|---|---|
| `battle_bridge/battle_script.lua` | In-battle Lua (installed as `data/script/llm_battle/llm_battle.lua`): state every ~1 s, orders, phases, results screen, event recording. |
| `battle_bridge/campaign_hook.lua` | Campaign-side mod (`data/campaigns/*/mods/llm_battle/scripting.lua`): makes campaign battles load the bridge; clicks "fight" on the pre-battle popup. |
| `battle_bridge/client.py` | Python API: `send`, `read_state`, `record`, `units`, battle flow (`start_battle`, `standing`, `decided`, `finish_battle`), `face`, exact formations (`formation_slots`, `form`). |
| `battle_bridge/battle_builder.py` | JSON spec -> battle XML: field, siege, naval, campaign-map tiles, several armies per side. |
| `battle_bridge/packs.py` | Read-only pack access: shipped battle XMLs (`shipped_battle_xml`, `swap_sides`), db keys + spec validation (`validate_spec`, vanilla + mod lists). |
| `battle_bridge/launch_battle.py` | Shared install / backup / launch / teardown (`start`, `stop`, `launched`), campaign hook install. CLI for hand play. |
| `battle_bridge/live_tests.py` | Live suites: `orders ai_free controls morale rally combat siege ravenna siege_artillery naval options campaign campaign_siege`; `campaign_session()` = disposable campaign save + hook + cleanup. |
| `battle_bridge/record.py` | Record a battle a human plays (`--spec`, `--shipped`, `--campaign <save>`): per-second changes + engine command events (`runtime/recording.jsonl`). |
| `battle_bridge/specs/*.json` | Battle setups (field, ally, versus, siege, naval, MK1212). |
| `ai_agent/battle_ai/` | LLM layer: `orders.py` (validate model JSON), `run_battle.py` (one model), `run_versus.py` (two models). |
| `tests/test_battle_bridge.py`, `tests/test_battle_ai.py` | Offline tests (the Lua runs under `lupa` with a mocked battle API). |

The campaign bridge (`state_reader/`, `state_writer/`) is unchanged; campaign Lua is unloaded during battles, hence this separate bridge.

---

## 2. Launching

```text
Attila.exe game_startup_mode battle script/llm_battle/llm_battle.xml [; llm_battle_mods.txt;]
```

- `launch_battle.start(xml, mods=..., results_click=...)`:
  - installs our loose files (folder with `llm_battle.owner`) and resets `runtime/`;
  - backs up `auto_save.save`, `Quick Save.save` and `used_mods.txt`;
  - launches Attila detached and waits for the bridge to tick.
- `stop()` kills Attila, removes our mod-list copy and verifies/restores the protected files. `launched()` wraps both.
- Mod units (MK 1212, Dawnless Days): `mods=<mod list file>` is copied to `<game>/llm_battle_mods.txt` and passed on the command line. The user's `used_mods.txt` is untouched. ✔ MK1212 English vs Scottish units.
- `results_click` (default `button_dismiss_results`) is clicked by the bridge on the results screen. For a command-line battle that exits Attila.

---

## 3. Battle XML (builder)

Each of these crashed Attila with 0xC0000005 on load until fixed:
- Every alliance needs a `<victory_condition>` (+ `<rout_position>`).
- A campaign-map battle (`Terrain/battles/main_attila_map/` + `tile_map_position`) needs a `<weather>` block (the builder always writes one) and the tile's own `tile_upgrade` keys (Londinium `level1`; Ravenna `level2` + `escalation3`).
- Reinforcement armies (`<reinforcement_army>` / `<approach_angle>`, 8 layouts tried) always crash, so the builder refuses them.

Options (see the builder docstring):
- **Battle:** map / tile, `type` (`land_normal`, `settlement_standard`, `naval_normal`), `time_of_day`, `season`, `precipitation`, `duration`, `weather`, `sea_surface`, `skip_deployment`, fortification damage.
- **Sides:** 1–4 armies per side (allied factions).
- **Per army:** `deployment` (`"map"` or a box; units outside their area are clamped to its edge) and `assault_equipment`.
- **Siege tags:** `deployment_area_alliance_index`, `victory: capture_settlement`, `starting_tickets`, `deploys_first`, `battlefield_owner`, `subculture`.
- **Per unit:** `general`, `experience`, `abilities`, `shot_type`, exact `x/z/angle/width`.
- Unit size is not an XML option; it is a game setting.

`launch_battle.battle_xml(spec)` checks every faction and unit key against the game db and refuses unknown keys:
- tables `db/factions_tables` and `db/main_units_tables`;
- read from `data.pack` plus the mod list's packs, including Steam Workshop `add_working_directory` folders;
- vanilla has 1,510 unit and 366 faction keys; with MK1212, 7,532 units.

Live ✔:
- other maps (Catalaunian Plains, Adrianople);
- night + winter + snow;
- a time limit (600 s -> `remaining_conflict_time` 598.8);
- a land battle on a campaign tile;
- our own siege specs (both sides) and naval spec;
- MK1212 units.

The battle API has no weather/season readback, only setters.

---

## 4. State (`runtime/battle_state.json`, ~1 s)

- **Per unit:** `id` (`alliance.army.unit`), `name` (XML script_name), `type`, `pos {x,y,z}`, `officer`, `ordered`, `bearing`, `men`, `men_start`, `routing`, `shattered`, `moving`, `idle`, `under_missile`, `ammo`, `kills`, `cav/inf/art`, `garrisoned`, `hidden`, `leaving`, `width`, `seen_by` (other alliances that can see it).
- **Per army:** `commander_alive`, `reinforcements` (`a.r.R<i>`, waiting off-map).
- **Battle:** `phase`, `speed`, `tick_interval_ms`, `remaining_conflict_time`, `local_alliance`, `panels`, `buildings` (fortifications only: index `i`, name, health, owner, pos, anchor), `buildings_total`, `vehicles` (siege equipment).

The state holds the true position of every unit, so anything shown to a model must be filtered by `seen_by`.

---

## 5. Orders (`client.send(verb, ...)`)

Selector: `1.1.3`, `1.1.2+1.1.3` (one army) or `1.1.*` (whole army), for any alliance. An order takes those units away from the native AI until `release`.

| Order | Engine call | Live |
|---|---|---|
| `move <sel> x z [run]` | `goto_location` | ✔ walk 7.8 m vs run 16.3 m in 8 ticks |
| `halt` | `halt` | ✔ 0 m after |
| `rotate <deg>` / `client.face(id, deg)` (`place id . . deg`) | `rotate` / `goto_location_angle_width` | ✔ 89° turn; face 0.6° off target |
| `place <id> x\|. z\|. deg [width] [run]` | `goto_location_angle_width` | ✔ exact formations: `client.form(ids, line/column/block/wedge, x, z, deg)` put every unit within 12.7 m of its slot |
| `formation <key>` | `change_group_formation` | ✘ accepted, but no shape change ("column" came out wider than "single_line" in 2 runs); use `form` |
| `attack <sel> <target> [run]` | `attack_unit` | ✔ only for **visible** targets (unseen ones are ignored silently) |
| `attack_location <sel> x z` | `attack_location` | ✔ archers and ballistae (only in range; does not move the unit) |
| `fire_at_will 0/1`, `melee 0/1`, `run 0/1`, `withdraw [run]` | same names | ✔ fire on/off by ammo; melee: archers charge to 9 m; run 2.4 -> 5.4 m/s; withdraw (engaged units only) |
| `ability <key>` / `can_ability <id> <k1+k2>` | `perform_special_ability` | ✔ by effect: defensive testudo 1.24 -> 0 m/s, diamond 1.63 -> 0.62 m/s. `current_special_ability` never reports it. |
| `shot <type>` | `change_shot_type` | ✔ engine-validated (flaming accepted, invalid rejected); no readback |
| `morale default\|fearless\|rout` | `morale_behavior_*` | ✔ `rout` routs a unit; `fearless` ends a rout within 1 s; `default` does not end one |
| `teleport <sel> x z deg [width]` | `teleport_to_location` | ✔ deployment placement of own, allied and enemy units (≤5.3 m) |
| `attack_building <sel> <i> [run] [piece]` | `attack_building` | ✔ onager vs wall 1.0 -> 0.8. Alexandria ram: piece 2. Ravenna ram: piece 5. Wall crews: piece 1 (§5a). |
| `occupy_vehicle <sel> <i>`, `climb <sel> <i>` | `occupy_vehicle`, `climb_building` | See §5a. Engines start crewed, so don't occupy. ✔ ladder: `climb` at walk moved it 197 m to the wall (custom siege). |
| `reinforce <a.r.R<i>>` | `deploy_reinforcement` | ✔ campaign battle: Donald's 8 waiting units brought on, 18 -> 26 units |
| `speed 0.1..4` | `modify_battle_speed` + timer re-register | ✔ 0.25 -> 0.32 m/s of 1.97; 0.1 still ticks; 0 refused (it would freeze the bridge for good) |
| `end_phase` | `end_current_battle_phase` | ✔ ends deployment, the pre-battle screen, VictoryCountdown |
| `release <sel>` | `release_control` on every cached controller that shares a unit | ✔ |
| `ui_dump`, `ui_click`, `building_names`, `ping` | UI / diagnostics | ✔ |
| `methods <unit\|uc\|vehicle\|equipment\|building\|battle> [id]` | metatable listing | ✔ lists the engine methods of an object (the wiki was unreachable) |
| `try <sel> <uc method> [b:i\|v:i\|n:x\|t\|f ...]` | any `unit_controller` method | ✔ probing: b = building, v = vehicle, n = number, t/f = bool |

### 5a. Siege engines — Alexandria and Ravenna verified 18 Dec

The second Lua argument is a **building piece index**. The command event hides it. In vanilla Aksum's Alexandria assault, piece 1 on the gate produces the same event as piece 2 but leaves the ram parked. Piece 2 targets the gate successfully. On a straight wall use piece 1. The engine rejected 0 on both and 2 on the straight wall.

```python
# Aksum siege.save only. Bind the crews before ending deployment.
client.send("attack_building", "1.1.11", 10, 0, 2)   # walk, gate piece 2
client.send("attack_building", "1.1.7", 2276, 0, 1)  # walk, wall piece 1
```

- Live ram command via IPC: `try 1.1.11 attack_building b:10 n:2 f` calls `uc:attack_building(building, 2, false)`. Vehicle 2 drove from (345.6, -506.8) to (310, -312.827), gate 0.94 → 0, fresh infantry passed through. Crew 12 also advanced with explicit take_control + piece 2, then was halted for isolation. The regular verb with an explicit piece was subsequently verified live in Ravenna. Default 1 preserves previous wall and artillery calls.
- Vehicles expose position only. During weather/deployment the six vehicles coincided with infantry slots 12, 11, 10, 9, 8, 7 respectively. Bind then. After deployment crews may trail by 14–24 m. Neither occupy nor a preliminary move is needed. Stop trusting indexed IDs when the roster changes.
- Use building `anchor` (position), not `pos` (central_position), for the approach. At impact the ram was 7.83 m from (310, -305) but 20.07 m from the centre. Check repeated 0.08 drops to zero. Disable fire_at_will, since halt alone permits shooting. Compare ammo per survivor through the breach.
- Crews 7, 8, 9 reached walls 2276, 2268, 2275 with Attack Building at walk. Officer y=9.142 matched the defenders. Unit centre can project to ground or the top of the equipment. Neither proximity, ordered position nor garrisoned alone proves wall occupation. A dead officer may have no position. See the experiment log for crew 10.
- `python battle_bridge/live_tests.py campaign_siege` uses this save's layout only. Do not infer equipment type from vehicle index across maps.


**Custom Ravenna, enemy assault verified live.** Run `python battle_bridge/live_tests.py ravenna` for the fresh Roman defence fixture. Local alliance 1, scripted Saxons 2. Use the regular verb after halting enemy units. These are the successful orders from this deployment:

```text
attack_building 2.1.4 1757 0 5
attack_building 2.1.3 1761 0 1
move 2.1.2 -555 -505 0
attack_building 2.1.2 1753 0 1
move 2.1.5 -415 -365 1
```

Wait until the ladder nears its waypoint before ordering wall 1753. Send the reserve only after the gate reaches zero. The ram destroyed the gate with seven 0.14 hits and a final 0.02. The reserve crossed within 1 m of the anchor. Tower and ladder formations both travelled along the parapet at y=25.142 (anchor + 15). The tower officer starts above parapet height, so height alone is insufficient. Verify lateral movement away from the docked vehicle.

The `siege` suite now uses Ravenna too. The separate `siege_artillery` variant adds an onager for wall tests and has not been tested live.

The target piece depends on gate geometry. Here **roman_fort_gateway_e used 5**. Pieces 2–4 produced events without moving the ram. Alexandria's **eastern_fort_small_wall_gateway_a used 2**. These are observations on two fixtures. Check the actual target, ordered position and movement before generalizing. Enemy deployment can reshuffle crews even with explicit XML positions. The Ravenna suite checks initial officer proximity and tower height and fails on unexpected assignments.

#### Proposed automatic gate targeting (design only, 18 Dec)

The model should eventually request a breach, e.g. `{"action":"breach_gate","units":["2.1.4"],"target":1757}`. This is **not** in the eight-action model schema today. Python owns crew matching, retries, approach paths and evidence. Keep raw `try` and arbitrary Lua inaccessible to model output.

1. Check unit ownership, current identity, crew/vehicle pairing, gate health and visibility. Refuse ambiguous assignments. Record the current vehicle, gate anchor, health and ordered destination before issuing anything. Native AI may already be moving.
2. Try one positive piece index at a time at walk. Prefer a previously verified mapping for the same gate asset and game/mod context, then known candidates and a bounded ascending search without duplicates. Start with 2 for Alexandria's gate and 5 for Ravenna's. Stop on a confirmed out-of-range upper bound, loss of crew, a replaced order, battle end or retry/time limit.
3. Wait for fresh ticks between attempts. An acknowledgment or Attack Building event does not establish movement. A matching destination is provisional. Give the engine time to turn and check vehicle progress toward the anchor. Once a crew is responding, stop probing. Do not overwrite a working attack. If it stalls, distinguish a path obstruction from a rejected piece and try a limited waypoint recovery.
4. Confirm repeated health loss while the ram is at the gate. Exclude artillery and other attackers before learning a mapping. Damage and stopping distance vary between gates. Cache only verified results with the asset and context, never a battle-local building ID. Revalidate next encounter and invalidate a failed hint. Report a breach only at zero health, and verify passage separately.
5. Return explicit failure or uncertainty when evidence runs out. Log attempts, rejection details, ticks, movement, damage and interference. Replay both recorded sieges plus false positives before testing on a new settlement.

### Taking armies away from the native AI (`live_tests.py ai_free`) ✔

- **Baseline**, no orders for 40 s: the native AI moved the ally 71 m and the enemy 362 m. The player army (no AI) moved 0 m.
- **Control:** after `halt 1.2.*` and `halt 2.1.*`, all 12 units moved ≤1 m in 60 s. The AI no longer steers them.
- **Release:** the AI takes them back (305 m in 40 s).
- **Partial:** holding half the enemy army kept that half still (≤2.1 m) while the other half kept moving (132 m). Control is per unit.

### General abilities

- `com_rally` has no measurable effect on a script-forced rout.
- In a natural rout during combat, the general teleported next to the routing unit and `com_rally` was accepted. The unit stopped routing 20 s later. That is plausible but not proven, because units also recover on their own.
- War cry: no readback.

---

## 6. Battle flow (`client.py`)

- `start_battle()`: until `Deployed`. A campaign battle opens on the weather screen (`waiting_panel`, buttons `button_battle_start` / `button_wait`), and `start_battle` clicks `button_battle_start`. `end_phase` underneath leaves that screen up, and a late click then hangs on `black_fade` (live, 18 Dec). Deployment is ended with `end_phase`.
- `standing(state)`, `decided(state)`: one side broke (VictoryCountdown/Complete) or has no standing men.
- `finish_battle()`: sends `end_phase` (VictoryCountdown can last minutes; Complete follows 9–57 s later), then returns the bridge's `_battle_end` record with:
  - men and standing men per alliance;
  - `winner` (most standing men);
  - `results_flag` (the results screen's `faction_flag`: `loser` when alliance 1 lost, `default` when it won).
  Both signals agreed in every live battle. The engine's "Battle Results" command event never fired.
- At `Complete` the bridge timer stops for good and the battle objects are torn down. The results screen is therefore handled inside the `PanelOpenedBattle` event, using the last cached snapshot.

---

## 7. Campaign battles (`campaign_hook.lua`) ✔

- On `UICreated` / `FirstTickAfterWorldCreated`, the hook calls `scripting.game_interface:add_custom_battlefield("llm_battle", 0, 0, 1000000, false, "", "script/llm_battle/llm_battle.lua", "", 0, false, false)`. Every battle that is fought then loads the bridge.
- The pre-battle popup has two `button_attack` (`button_set_attack/...` for field battles, `button_set_siege/...` for sieges). `campaign_fight.txt` lists paths, one per line; from the 3rd TimeTrigger on the hook clicks the first whose whole path is visible (earlier clicks are ignored).
- A save made with the pre-battle popup open goes straight into the battle on load. `live_tests.campaign_session` then yields `camp=None`.
- Live run on `AI_ARMY_IN_OPEN.save` (MK1212; England's John, 46, attacks Scotland's William, 38):
  1. The bridge loaded and `start_battle` got past the loading screen.
  2. Reinforcements were deployed and a unit moved.
  3. The battle was fought to the end: Scotland won, and the flag read `loser`.
  4. The results screen was dismissed and the game was back on the campaign map.
- Attila's campaign API has no `teleport_to`, so a test save needs a player army within reach of an enemy army.
- `live_tests.py campaign_siege` (`Aksum siege.save`, vanilla): Aksum's assault on Alexandria with the script driving the engines. Loading, the weather screen, deployment and orders work; gate breach and wall ascent verified via direct probes (§5a). Watch out: enemy reinforcements arrive by ship mid-battle.

---

## 8. Recording a human (`record.py`)

To compare human orders with script orders, the recorder keeps:
- per-second changes: unit position, moving, garrisoned and routing; vehicles; fortification health;
- the engine's command events (`_cmd_event`: name, unit, position, building) and unit selections.

The human always commands alliance 0, and in a siege the engine makes alliance 0 the settlement owner whatever `battlefield_owner` says, so a custom battle cannot put the human on the attacking side (a swapped benchmark left the Saxons owning Londinium). "Entity Hit" events (~30/s) are filtered out.

`record.py --campaign "<save>.save" [--mods <used_mods file>]` handles that case:
- It copies the save to `LLM_BATTLE_RECORD.save`, installs the bridge and hook (nothing is clicked) and continues into the copy. The human attacks and fights, and every fought battle is recorded.
- Without `--mods` it writes an empty mod list (vanilla). Otherwise the user's own list (e.g. Dawnless Days) is inherited and vanilla saves crash.
- Everything is restored when Attila closes. The recorder deletes only its copy: saves the user makes stay (`Aksum siege.save` was made this way).

---

## 9. Engine gotchas

- There is no `math.huge`. Errors inside timer and event callbacks vanish silently, so `pcall` and log everything.
- Timers run on game time: speed < 0.1 stops them for good, and they are dead after `Complete`.
- Battle objects are torn down at `Complete` (`count()` is no longer a number).
- In a 30k-building loop, 4-argument `string.find`, `string.lower` or a closure per item broke the whole Lua state. Keep such loops to plain calls.
- `UIComponent` is a callable table in battle. `battle:ui_component("layout")` works; `UICreated` does not reach our script.
- `building:is_garrisoned` is not a plain getter. `army:ships()` is empty in naval battles (ships are ordinary units, `att_shp_*`).
- Attacks ignore unseen targets. Released AI armies resume their own plan (the Vandals defend ~900 m west).
- Battle-Lua prints go to `<game>/TWASE/logs/twase-*.log` (`[Lua] [llm_battle] ...`).

---

## 10. LLM layer (brief)

- `run_battle.py`, each round:
  1. slow the battle to `--think-speed` (0.1);
  2. summarise own units, plus visible enemies and their last-seen positions;
  3. ask one `TurnSession`;
  4. validate the reply with `orders.py` and send the orders;
  5. resume normal speed.
  It ends with `client.finish_battle()` once the battle is `decided`.
- `run_versus.py`: two loops at once (ally vs enemy). The player's general is teleported to a corner during deployment and halted there.
- Live (Claude haiku): 1.1–1.5 s per reply, 0 rejected orders.
- Prompt quality is out of scope until control is complete.
