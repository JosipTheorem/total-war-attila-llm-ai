# Battle bridge: technical overview

Status on 18 December 2026. Everything marked ✔ was verified **live** from game readback (positions, ammo, kills, wall health, phases) via `battle_bridge/live_tests.py` or direct bridge probes. How to run it: [HOW_TO_RUN_BATTLE_LIVE_TESTS.md](HOW_TO_RUN_BATTLE_LIVE_TESTS.md). Results: `docs/agents/experiment-log.md` (14, 17 and 18 Dec; 18 Dec "five gaps" entry for siege automation, abilities and ammo). Open work: `TODO_battles.txt`.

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
| `battle_bridge/siege.py` | Crew binding without vehicle types, role from crew geometry, `EngineAssault` (automatic gate/wall piece selection, recovery, damage attribution), `SiegeDesk` (runs validated `breach_gate` / `assault_wall`), learned piece hints (`runtime/gate_hints.json`). |
| `battle_bridge/unit_data.py` | Read-only inventory from installed db tables: unit abilities, missile weapon, allowed shot types (vanilla + mod list). |
| `battle_bridge/ammo_session.py` | Live ammo session (`specs/ammo_lab.json`): flaming for visual check, default vs whistling volleys; stays open until `runtime/stop_session`. |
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

- **Per unit:** `id` (`alliance.army.unit`), `name` (XML script_name), `type`, `pos {x,y,z}`, `officer`, `ordered`, `bearing`, `men`, `men_start`, `routing`, `shattered`, `moving`, `idle`, `under_missile`, `ammo`, `range`, `via` (still on the first leg of `attack_via`), `kills`, `cav/inf/art`, `garrisoned`, `hidden`, `leaving`, `width`, `seen_by` (other alliances that can see it).
- **Per army:** `commander_alive`, `handicap` (difficulty: 1 easy .. -2 very hard), `reinforcements` (`a.r.R<i>`, waiting off-map).
- **Battle:** `phase`, `speed`, `tick_interval_ms`, `remaining_conflict_time`, `local_alliance`, `panels`, `buildings` (fortifications only: index `i`, name, health, owner, pos, anchor), `buildings_total`, `vehicles` (siege equipment).

The state holds the true position of every unit, so anything shown to a model must be filtered by `seen_by`.

---

## 5. Orders (`client.send(verb, ...)`)

`client.send_many([(verb, ...), ...])` sends several orders that all run in the same tick, in order.

Selector: `1.1.3`, `1.1.2+1.1.3` (one army) or `1.1.*` (whole army), for any alliance. An order takes those units away from the native AI until `release`.

| Order | Engine call | Live |
|---|---|---|
| `move <sel> x z [run]` | `goto_location` | ✔ walk 7.8 m vs run 16.3 m in 8 ticks |
| `halt` | `halt` | ✔ 0 m after |
| `rotate <deg>` / `client.face(id, deg)` (`place id . . deg`) | `rotate` / `goto_location_angle_width` | ✔ 89° turn; face 0.6° off target |
| `place <id> x\|. z\|. deg [width] [run]` | `goto_location_angle_width` | ✔ exact formations: `client.form(ids, line/column/block/wedge, x, z, deg)` put every unit within 12.7 m of its slot |
| `formation <key>` | `change_group_formation` | ✘ accepted, but no shape change ("column" came out wider than "single_line" in 2 runs); use `form` |
| `attack <sel> <target> [run]` | `attack_unit` | ✔ only for **visible** targets (unseen ones are ignored silently) |
| `charge <sel> <target> [run]` | `melee(true)` + `attack_unit` | ✔ elephants to 3 m, foot archers to 5 m of a visible target (27 Dec); horse archers not checked. The next `attack`/`move`/`place`/`halt` turns melee mode off again: archers shot again |
| `attack_via <id> <target> x z [run] [charge]` | `goto_location`, then `attack_unit` | ✔ (27 Dec) within 30 m of the point the script attacks by itself once the target is visible; any new order replaces it |
| `attack_location <sel> x z` | `attack_location` | ✔ archers and ballistae (only in range; does not move the unit) |
| `fire_at_will 0/1`, `melee 0/1`, `run 0/1`, `withdraw [run]` | same names | ✔ fire on/off by ammo; melee: archers charge to 9 m; run 2.4 -> 5.4 m/s; withdraw (engaged units only) |
| `ability <key>` / `can_ability <id> <k1+k2>` / `ability_state <id> <k1+k2>` | `perform_special_ability` (one argument only) | ✔ by effect, matrix in §5b. A key the unit does not own raises an engine error. `current_special_ability` stays `none` and `can_perform` stays true after use; only the UI shows on/off and recharge (§5b). |
| `shot <type>` | `change_shot_type` | ✔ engine-validated against the unit's data (11/11 matched, §5b); flaming confirmed visually by the user; no getter for the active type |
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
| `try <sel> <uc method> [b:i\|v:i\|n:x\|s:key\|u:id\|p:x:z\|t\|f ...]` | any `unit_controller` method | ✔ probing only (never model output): b = building, v = vehicle, n = number, s = string, u = unit, p = position, t/f = bool |
| `try_unit <id> <unit method> [typed args]` | any read method of a unit | ✔ probing only; returns the value |
| `breach_gate` / `assault_wall` (model actions, not bridge verbs) | `siege.SiegeDesk` -> `attack_building` | ✔ Ravenna + Londinium (§5a) |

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

#### Automatic siege targeting (`battle_bridge/siege.py`, live 18 Dec)

Model JSON `{"action":"breach_gate","units":["2.1.4"],"target":<gate i>}` or `assault_wall` (ladder/tower) is validated by `orders.py` (one own unit, an intact fortification index of the right kind) and executed by `SiegeDesk`. Raw `try` and Lua are never reachable from model output.

1. **Crew binding** (`bind_crews`) over a window of ≥5 fresh states with an unchanged roster. Per vehicle and unit, evidence per sample: centre overlap <0.5 m (pre-attachment, campaign), officer within 8 m **and** crew width, idle ordered position within 6 m. Strong evidence (overlap, officer + width) beats an officer that only stands close; a rival with the same kind of evidence makes the vehicle ambiguous unless paired movement (crew moving with the vehicle ≥80 %) separates them. One unit can't crew two vehicles. Rejected vehicles are reported, never guessed.
2. **Roles from geometry:** attached crew width (vanilla, MK1212) 9.0 = ram, 5.6 = ladder, 7.0 = tower; officer >10 m above the vehicle = tower. Held on Alexandria, Ravenna (×2) and Londinium with three unit types. The XML equipment order matched vehicle index in all custom battles but is only a cross-check: a conflict rejects the binding. When geometry gives no role and nothing contradicts the battle's equipment list (Dawnless Days ram crew), the listed role is used and reported as `role_source: equipment list`. Without a list (campaign; Alexandria after deployment, widths not attached yet) the role stays unknown and siege actions are refused.
3. **Piece selection** (`EngineAssault`): verified hint for the gate **asset** first (`SEED_PIECES` + learned `runtime/gate_hints.json`), then 1..8 one at a time. A piece is accepted only when the crew's ordered destination moves to within 18 m of the anchor on a fresh tick (wrong pieces leave it unchanged: Ravenna 2–4, Alexandria crew 12 piece 1, Londinium 1–2). An "out of range" error bounds the search. A native destination already at the target is halted first so a response is attributable.
4. **Approach and recovery:** progress toward the anchor; after 30 ticks without progress: 1) waypoint 35 m in front of the target on the engine's side, 2) sidestep, then fail; walls retarget to the next nearest wall (deterministic) after two recoveries. A docked wall engine without ascent re-issues the attack (max 2).
5. **Evidence:** a gate hit counts only with the ram ≤12 m from the anchor and no own shooting (ammo per living man) or artillery; a hint is learned after 2 attributable hits and invalidated when it fails later. Breach = health 0. Wall ascent = crew ≥5 m above the vehicle (tower: formation centre only, its officer starts on the deck) within 30 m of the anchor and moving ≥5 m along the parapet away from the engine. Crossing = unit centre ≥15 m past the anchor on the far side at ground level (`siege.crossed`).
6. Unit ids shift when the roster shrinks; the assault rebinds from the vehicle (strict, same type) or fails. The Lua controller cache is rebuilt when an army's unit count changes.

Live (`live_tests.py auto_siege` / `auto_siege_londinium`, enemy Saxons scripted):

| | Ravenna (regression) | Londinium tile (unseen, new armies) |
|---|---|---|
| Binding | ram 2.1.4, ladder 2.1.2, tower 2.1.3, 0 rejected | same, 0 rejected |
| Gate | `roman_fort_gateway_e` (index 1800 this launch, 1757 before) | `western_fort_small_wall_gateway_a` #11 |
| Pieces | hint 5, accepted first try | 1, 2 no change; 3 accepted; learned 3 |
| Damage | 8 hits at 6.33 m, all attributable, health 0 | 8 hits, all attributable, health 0 |
| Reserve crossing | ✔ | ✔ |
| Ladder | ✘ stalled 80 m short (old sidestep recovery) | ✔ officer y 28 (parapet), moved along the wall |
| Tower | ✔ formation on the parapet | ✘ docked 13.6 m from the wall, crew stepped off to the ground |
| Negatives (ladder→gate, infantry→gate, ram→wall) | all refused | all refused |

With mod lists loaded (Ravenna spec, `auto_siege_mk1212` / `auto_siege_dd`), after the recovery changes:

| | MK1212 | Dawnless Days |
|---|---|---|
| Binding | geometry, all three | ladder/tower by geometry; ram crew width differs under DD, role from the battle's equipment list (`role_source`) |
| Gate | hint 5 first try, 1 stall recovery, 22 attributable hits, breached | hint 5 first try, 26 attributable hits, breached |
| Reserve crossing | ✔ | ✔ |
| Ladder / tower on wall | ✔ (ladder after 1 docked re-issue) / ✔ | ✔ / ✔ (2 re-issues each) |
| Negatives | refused | refused |

Gate damage per hit depends on the mod (8 hits vanilla, 22 MK1212, 26 DD). The learned-hint key takes a caller-supplied context (`SiegeDesk(context=...)`); the suites still use `vanilla`, so mod runs share the vanilla key (the same piece 5 worked in all three). Not re-run: the vanilla Ravenna ladder and Londinium tower after the recovery changes. Building indices change between launches of the same battle: never cache them. Offline replays of both 18 Dec captures reproduce every recorded outcome (`tests/test_battle_siege.py`).

### Taking armies away from the native AI (`live_tests.py ai_free`) ✔

- **Baseline**, no orders for 40 s: the native AI moved the ally 71 m and the enemy 362 m. The player army (no AI) moved 0 m.
- **Control:** after `halt 1.2.*` and `halt 2.1.*`, all 12 units moved ≤1 m in 60 s. The AI no longer steers them.
- **Release:** the AI takes them back (305 m in 40 s).
- **Partial:** holding half the enemy army kept that half still (≤2.1 m) while the other half kept moving (132 m). Control is per unit.

### General abilities

- `com_rally` / `com_war_cry` given through the XML: `ability_state` shows them on the general only (archers 0). `att_gen_*` are 0 unless granted.
- `perform_special_ability` takes exactly one argument: a unit or position target raises "expecting one argument". Rally and war cry are area abilities around the general; there is no target.
- No activation readback: availability stays 1 right after use and 20 s later; `current_special_ability` stays `none`.
- `com_rally` has no measurable effect on a script-forced rout (not evidence either way). One natural rout recovered 20 s after rally (17 Dec): plausible, not proven. The matched-condition suite (`live_tests.py rally_lab`: near+rally, near without ability, far+rally, no general; repeated; plus war cry vs none) is written but **not run**: the user closed the ability work after visual confirmations. Rally and war cry effects remain unproven.

### 5b. Ability and ammo matrix (vanilla, 18 Dec; mods below)

Denominator from installed data (`unit_data.py`): **30 distinct unit abilities** on 875 land units (`a_mp_test_5` is a test entry), plus 15 general abilities (`com_*`, `att_gen_*`); **8 shot types** on 371 missile units. Measured with a twin unit of the same type as concurrent control (`live_tests.py ability_lab`).

| Ability | Unit | Target | Accepted | Measured effect | Notes |
|---|---|---|---|---|---|
| form_testudo_defensive | legio comitatenses | self | ✔ | 1.24 -> 0 m/s (twin 1.20 -> 1.39) | ✔ |
| form_diamond | equites promoti | self | ✔ | speed ×0.24 vs twin | ✔ |
| form_wedge | Moorish light cavalry | self | ✔ | speed ×0.19 vs twin | ✔ |
| rapid_advance | Vandal berserkers | self | ✔ | speed ×1.29 vs twin | ✔, also seen by the user |
| form_testudo, form_shield_wall | palatina guards | self | ✔ | ×1.13 / ×1.14 (no slowdown) | effect not shown by speed |
| quick_reload | ballistarii | self | ✔ | invalid trial (unit barely firing, 0.28 vs 6.32 shots/s) | unproven |
| precision_shot | sagittarii | self | ✔ | fire rate ×0.75 vs twin | single trial |
| frenzy | berserkers, Moorish cavalry | self | in data | not measured | untested |
| com_rally, com_war_cry | general | area | ✔ | see General abilities | unproven |
| form_pike_wall | menaulatoi | self | ✔ | toggle, ON at battle start: 30 / 31 kills with it, 0 / 0 without | ✔, seen by the user |
| 27 Dec: all formations of the lab units, timed and general abilities | 14 vanilla types | self | ✔ | button state / effect icon read from the UI | see "UI readback" below |
| any ability the unit lacks (4 cases) / bogus key | — | — | ✘ engine error | speed ×0.92–1.05 | negative controls ✔ |
| other 21 unit abilities (douse_fire, use_the_whip, steady_retreat, form_hoplite_phalanx, refill_ammo, …) | — | — | — | — | untested |

**UI readback and rules (27 Dec 2026, scripted lab battles without an LLM; vanilla and Dawnless Days):**
- Release the units, `ui_click review_DY/<1000+n>` selects unit n, then `ui_dump button_parent 3`: `selected` = formation on, `inactive` = recharging or changing, `active` = ready/off. For units with ammo, button 2 is fire-at-will. This takes control and changes the player's selection: labs only.
- `effect_icon [positive|negative]` under `unit_id_holder/<id>` (own and enemy units) shows that an ability took effect.
- `try_unit <id> is_behaviour_active s:<name>` works for `fire_at_will` and `defend`, not for formations.
- Only the pike wall starts on. One formation at a time. Formations survive moving, attacking and script-forced routing. Static ones (table flag): square and shield screen ignore a move, stationary testudo ends on a move, all three end on an attack; off + move in one tick works.
- Recharge counts from the moment of use; a recharging ability raises "does not support this special ability".
- No target: encourage landed on its own unit, scare on the nearest enemy (45 m), rally / raise banner / inspire group / war cry group on units in range. `att_gen_inspire_01` was refused every time.

**Ability table (`unit_data.ability_rows`, `db/unit_special_abilities_tables`, version 16):** decodes to the last byte for vanilla (133 rows), Dawnless Days (142) and MK1212 (142). Row: key, active s, recharge s, uses (-1 unlimited), range, own unit, friends affected, enemies affected, update flag, first use after s, optional projectile, clear flag, target friend / enemy / ground, target range, optional formation, "cannot move" flag, 5 bytes, row id. A pack with another layout is skipped with a message. Names and texts: `unit_abilities_tooltip_text_<key>` in the `.loc` files, `Name||Description`.

| Shot type | Unit | Accepted | Effect |
|---|---|---|---|
| small_arm_default / flaming / heavy / whistling | sagittarii (bow) | ✔ all four | flaming: seen by the user; whistling vs default on armoured nobles: 0 kills/234 vs 13/391 (one trial) |
| small_arm_poison, artillery_flammable, bogus | sagittarii | ✘ ("does not support this shot type") | — |
| small_arm_flaming | legionaries (javelin, default only) | ✘ | — |
| small_arm_whistling | equites promoti | ✘ | — |
| small_arm_heavy | ballistarii | ✔ | — |
| small_arm_flaming | general (no missile) | ✘ | — |

Acceptance matched the data inventory in 11/11 cases (vanilla), 7/7 MK1212 longbowmen (default, heavy, extended, flaming accepted; whistling, poison, artillery rejected) and 5/5 Dawnless Days Gondor archers (default, flaming).

Mods (`live_tests.py mod_check_mk1212` / `mod_check_dd`, own + enemy orders, formation ability vs twin, shot types, archers firing default and flaming, all 5/5 each): MK1212 `form_wedge` on mounted serjeants ×0.49; DD `form_testudo_defensive` on Gondor citadel guard 0 m/s; abilities a unit lacks rejected in both. Mods use `a_mp_test_*` keys as real abilities (DD: most units), so they count in a mod's denominator. Dawnless Days faction keys are `rom_fact_*` (e.g. `rom_fact_gondor`): the plain name `gondor` passes `validate_spec` (it checks against every string in the table) but crashes Attila on load. A sagittarii unit that had fired ~2,240 arrows later refused whistling it had accepted earlier (probably ammo-dependent). There is no getter for the active type (unit methods listed live); the selected type is inferred from accepted switch + damage or visuals.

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
- Unit ids (`a.r.u`) are slot indices and shift when a unit leaves; in campaign battles names shift too. Building indices change between launches of the same custom battle.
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
