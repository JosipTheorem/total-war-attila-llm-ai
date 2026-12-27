# How to Run Live Battle Tests in Total War: ATTILA

Bare-bones guide for testing the battle bridge (`battle_bridge/`) in the real game. It will grow as battle control grows. For what the pieces are and why, read [battle_bridge_technical.md](battle_bridge_technical.md). For campaign tests, read [HOW_TO_RUN_LIVE_TESTS.md](HOW_TO_RUN_LIVE_TESTS.md).

Current scope: vanilla ATTILA. Generated battles are launched straight from the command line. Orders come by hand (`client.py`), from the scripted suites (`live_tests.py`) or from an LLM (`ai_agent/battle_ai/run_battle.py`, `run_versus.py`). They can go to any army: player, allied or enemy. Campaign battles are supported through the campaign hook (`live_tests.py campaign`).

Three ways to test, smallest first:

| What | Command | Time |
|---|---|---|
| Hand orders | `launch_battle.py` + `client.py` (Steps 2–3) | minutes |
| Every control, scripted, with readback | `python battle_bridge/live_tests.py <suite>` (Step 3b) | 3–12 min per suite |
| Record a battle you play by hand | `python battle_bridge/record.py ...` (Step 3e) | as long as you play |
| LLM commands an army | `python -m ai_agent.battle_ai.run_battle ...` (Step 3c) | ~15 min per 50 rounds |

---

## Hard Rules

1. **No Computer Use, screenshots, mouse clicks or File Explorer.** Launch with Python, control through files, verify from `battle_state.json` and the TWASE log.
2. **No `.bat` files.** Run `python ...` directly from the repo root.
3. **Verify every order from readback.** A `results.txt` line with `"ok":true` only means the engine call didn't throw. A unit has moved only when `battle_state.json` shows its position changing.
4. **Only stop the Attila process you started** (by its PID). Attila must be closed before a launch, and the launcher refuses to start if it is already running.
5. **Never write into game folders other than `data/script/llm_battle/`.** The launcher only writes there, and only if the folder is missing or carries our `llm_battle.owner` marker.
6. **Record real results** in `docs/agents/experiment-log.md`, marking what was verified live vs. offline only.
7. **Never set the battle speed below 0.1.** The bridge timer runs on game time, so at speed 0 (or 0.05) it stops and nothing can unpause the battle. The bridge refuses such speeds; don't work around it.
8. **LLM tests use real AI apps** (claude / codex / agy / ollama through `TurnSession`). Don't substitute hand-written orders for a model run.

---

## Step 1 — Pre-flight (Attila closed)

```powershell
python -m unittest tests.test_battle_bridge tests.test_battle_ai -v   # offline: builder, client, Lua mock, orders
python battle_bridge/launch_battle.py --spec battle_bridge/specs/romans_vs_vandals.json --no-launch
```

`--no-launch` builds the XML and installs `llm_battle.xml` + `llm_battle.lua` into `<game>/data/script/llm_battle/`, then prints the exact `Attila.exe` command. Steam must be running for the real launch.

After editing `battle_script.lua` or a spec, nothing else needs syncing. Every launch reinstalls both files.

---

## Step 2 — Launch into the battle

```powershell
python battle_bridge/launch_battle.py --spec battle_bridge/specs/romans_vs_vandals.json --timeout 120
```

What it does:
1. Builds the XML from the spec and installs the game files.
2. Clears `battle_bridge/runtime/` (`battle_state.json`, `command.txt`, `results.txt`).
3. Backs up `auto_save.save`, `Quick Save.save` and `used_mods.txt` with SHA-256 hashes into `battle_bridge/runtime/backup/`.
4. Starts `Attila.exe game_startup_mode battle script/llm_battle/llm_battle.xml` (vanilla, detached) and prints `{"pid": ...}`.
5. Waits until the bridge has ticked twice.

Expected result after about 15–20 s:

```json
{"status": "ready", "loaded": {"id": "_loaded", "io": true, ...}, "tick": 2.0, "phase": "Deployed"}
```

- `"status": "exited", "returncode": 3221225477` means Attila crashed loading the XML (see Troubleshooting).
- `"status": "timeout"` with `loaded` set means the script loaded but the tick isn't writing (check the TWASE log).

`--xml-arg script/ad_ad_decimum/ad_battle.xml` launches a shipped historical battle instead. It runs that battle's own script, not our bridge, so it is only useful for checking that battle launching itself works.

---

## Step 3 — Read state and send orders

```powershell
python battle_bridge/client.py state                      # full battle_state.json
python battle_bridge/client.py move 1.1.3 -74 -120 1      # unit 1.1.3 runs to x=-74, z=-120
python battle_bridge/client.py move 1.1.2+1.1.3 0 -150 0  # group (same army) walks
python battle_bridge/client.py formation 1.1.* column     # whole army
python battle_bridge/client.py attack 1.1.6 2.1.3 1       # target must be VISIBLE (seen_by contains 1)
python battle_bridge/client.py halt 1.1.6
python battle_bridge/client.py face 1.1.4 90              # turn in place
python battle_bridge/client.py move 2.1.* 0 -120 1        # take control of the ENEMY army
python battle_bridge/client.py release 2.1.*              # hand it back to the AI
python battle_bridge/client.py speed 0.1                  # near-pause (minimum); speed 1 = normal
python battle_bridge/client.py end_phase                  # end deployment / force the end after VictoryCountdown
python battle_bridge/client.py ui_dump layout 3           # battle UI tree
```

- Unit ids are `alliance.army.unit` from `battle_state.json`. Alliance 1 is the player side and alliance 2 the AI.
- Selectors: `1.1.3`, `1.1.2+1.1.3` (same army) or `1.1.*` (whole army). They work for either side.
- Coordinates are `x` and `z` in metres, with the map centre at 0,0. Our line starts near z=-250 and the enemy near z=+250. The Vandal AI on Ad Decimum then moves to around x=-850.
- `send` waits up to 5 s for the matching line in `results.txt` and prints it. After the battle reaches `Complete` nothing answers any more (expected).

Check that an order worked (repeat a few times, a few seconds apart):

```powershell
python -c "import json;s=json.load(open('battle_bridge/runtime/battle_state.json'));u=[u for a in s['alliances'] for r in a['armies'] for u in r['units'] if u['id']=='1.1.3'][0];print(s['tick'],s['phase'],u['pos'],u['moving'],u['men'],u['seen_by'])"
```

Logs: battle Lua `print` output goes to the newest `<game>/TWASE/logs/twase-*.log`. Expect `loaded battle_bridge/0.2 io=true`, `phase ...`, and one `cmd <line> -> true ...` per order.

---

## Step 3b — Scripted live tests (`live_tests.py`)

```powershell
python battle_bridge/live_tests.py orders     # move/run/halt/rotate/face, exact formations, engine formation keys, speeds, release (~6 min)
python battle_bridge/live_tests.py ai_free    # native AI moves AI armies; control stops it; release gives it back; partial control (~4 min)
python battle_bridge/live_tests.py controls   # deployment placement, ability effects, morale, ammo, ground attacks, run, melee (~8 min)
python battle_bridge/live_tests.py morale     # forced rout + fearless, rally, melee
python battle_bridge/live_tests.py rally      # natural rout in combat + general's rally
python battle_bridge/live_tests.py combat     # ranged/charge/fire hold, withdraw, fight to the end + winner + results screen
python battle_bridge/live_tests.py ravenna    # player Romans, enemy Saxon ram (piece 5), tower, ladder and reserve crossing
python battle_bridge/live_tests.py siege      # same Ravenna assault, writes siege_report.json
python battle_bridge/live_tests.py siege_artillery  # separate Ravenna variant for defender control and artillery vs wall (not live-verified)
python battle_bridge/live_tests.py naval      # shipped Cartagena: ship movement, fleet combat vs AI fleet
python battle_bridge/live_tests.py options    # other maps, night/winter/snow, campaign tile, our siege + naval specs, MK1212 units
python battle_bridge/live_tests.py campaign   # real campaign battle (AI_ARMY_IN_OPEN.save, MK1212): fight click, reinforcements, end, back to map
python battle_bridge/live_tests.py campaign_siege  # Aksum siege.save (vanilla): Alexandria assault, script drives ram + ladders (gate piece 2, wall piece 1, see technical §5a)
python battle_bridge/live_tests.py auto_siege      # Ravenna: automatic crew binding + gate piece search + ladder/tower + reserve crossing via SiegeDesk (~4 min)
python battle_bridge/live_tests.py auto_siege_londinium  # same on the Londinium tile with new armies (unseen gate asset, ~6 min)
python battle_bridge/live_tests.py ability_lab     # ability/shot inventory from data, ammo acceptance, movement + fire-rate abilities with twin controls, general ability availability (~12 min)
python battle_bridge/live_tests.py rally_lab       # natural routs: near+rally / near none / far+rally / none, repeated; war cry vs none (NOT run yet)
python battle_bridge/live_tests.py mod_check_mk1212  # MK1212 units: orders, formation ability vs twin, shot types vs data, archers firing (~4 min)
python battle_bridge/live_tests.py mod_check_dd      # same with Dawnless Days (specs/mods/dawnless_days.txt; factions rom_fact_*)
python battle_bridge/live_tests.py auto_siege_mk1212 # automatic Ravenna siege with the MK1212 mod list loaded
python battle_bridge/live_tests.py auto_siege_dd     # same with Dawnless Days
python battle_bridge/ammo_session.py               # flaming (for a visual check) then default vs whistling volleys; create runtime/stop_session to close
```

Siege automation notes:
- The piece hint file is `battle_bridge/runtime/gate_hints.json` (asset name -> piece, 0 = invalidated). Delete an entry to force a fresh bounded search.
- `auto_siege*` write every tick to `runtime/auto_siege_<spec>_states.jsonl`; the step report holds each engine's `tried` pieces, hits, recoveries and a 10-tick vehicle track.
- Equipment, ammo and ability checks: hold the rest of the army with `halt` + `fire_at_will 0` so damage and movement are attributable. Never use `morale rout` as rally evidence.

For new siege layouts use `auto_siege*` (automatic targeting, [technical §5a](battle_bridge_technical.md#5a-siege-engines--alexandria-and-ravenna-verified-18-dec)). `ravenna` and `campaign_siege` keep their fixture-specific piece indices as regression checks.

Each suite launches and stops Attila itself and checks the protected files (`"protected"` line at the end). Report: `battle_bridge/runtime/<suite>_report.json`. **Run one at a time; wait for `"protected"` before the next.**

The `campaign` suite copies the save to a disposable `LLM_BATTLE_CAMPAIGN_TEST.save`, swaps `used_mods.txt` to the MK1212 list (restored at the end), installs and later removes the campaign hook. The save must have a player army within reach of an enemy army (Attila's campaign API can't teleport). `campaign_siege` does the same with `Aksum siege.save` and an empty (vanilla) mod list. That save opens straight into the battle, because it was made with the pre-battle popup open.

If a suite is stopped by hand (its Python killed), its cleanup does not run. Close Attila, then run:

```powershell
python -c "import sys; sys.path.insert(0,'.'); from battle_bridge import launch_battle as lb, client; from game_controler.start_game_continue import launch_continue as lc; r=lc.detect_game_root(); lb.uninstall_campaign_hook(r); (lc.default_save_dir()/'LLM_BATTLE_CAMPAIGN_TEST.save').unlink(missing_ok=True); print(lb.verify_or_restore(r, client.RUNTIME_DIR/'backup'))"
```

---

## Step 3c — LLM commands an army (`run_battle.py`)

```powershell
python -m ai_agent.battle_ai.run_battle --agent claude --model haiku --thinking low --interval 10 --max-rounds 50 --launch battle_bridge/specs/romans_vs_vandals.json
```

- `--side 1` (default) commands the player army; `--side 2` commands the AI army instead.
- `--think-speed` (default 0.1) is the battle speed while the model thinks. Speed is back at 1 between rounds.
- `--launch SPEC` starts Attila and handles backup, teardown and auto-dismissing the results screen. Without it the loop attaches to a battle that is already running.
- Output: one line per round (`round`, `tick`, `model_s`, `note`, `sent`, `rejected`) and a final `result`.
- Full per-round log: `battle_bridge/runtime/battle_ai_log.jsonl`.
- Check that rejected orders stay near 0, that `model_s` stays low, and that the units really move (state file) and fight (men and kills).
- Reference (17 Dec, haiku low, 50 rounds): median 1.3 s per reply, 122/122 orders accepted. The model found the hidden enemy by scouting in round 10. Undecided at round 50: 343 v 338 men.

---

## Step 3d — LLM commands an army from an ASCII map (`run_ascii.py`, current main path)

```powershell
python -m ai_agent.battle_ai.run_ascii --launch battle_bridge/specs/romans_vs_vandals.json --role attacker --label my_run
```

- Design, prompt contents, order list and known limits: `battle_llm_loop.md`.
- `--role attacker|defender` must match the spec. By default the native AI waits, so the LLM attacks. For a defence add
  `"timeout_winner": 0` to a copy of the spec: a time-out is then our win and the native AI has to attack.
- `--mods <list>` for a mod battle, e.g. `battle_bridge/specs/mods/dawnless_days.txt`. Unit classes and abilities are then
  read from the mod's packs too.
- `--side` / `--army` choose whose units the LLM commands.
- Defaults: officer and general both `claude-sonnet-5-6` low. `--planner-model ""` turns the general off.
- `--max-battle-s N` stops early; without it the battle runs to the game's own result. `--keep-open` leaves the game running.
- Log: `battle_bridge/runtime/ascii_<label>.jsonl` (prompt, reply, commands, refusals, units per round; the general's
  records have `kind: planner`).
- A run uses many Claude calls. A usage limit mid-battle shows as replies "You've hit your ... limit" and makes it invalid.
- Fast-forwarding by hand gives the models less time per battle second, so note it with the result.

**Difficulty:** `battle_state.json` has `handicap` per army (`army:army_handicap()`, 1 easy .. -2 very hard).
With prefs `battle_difficulty -2`, a command-line battle read `0.0` for both armies (20 Dec): these battles
seem to run at normal whatever the prefs say (not re-checked at prefs 1). To make the AI harder, use unit
`"experience"` and more enemy units in the spec.
If you edit the prefs file for a test, back it up first and restore it byte-for-byte (sed in Git Bash changes CRLF).

---

## Step 3e — Record a battle you play (`record.py`)

For comparing human play to scripted orders. You play; the recorder keeps what changed each second and the engine's command events.

```powershell
python battle_bridge/record.py --spec battle_bridge/specs/quick_skirmish.json
python battle_bridge/record.py --shipped script/ca_cartagena/ca_battle.xml
python battle_bridge/record.py --campaign "WRE_HYBRID_50_FINAL.save"            # vanilla campaign: you attack, fight by hand
python battle_bridge/record.py --campaign "Kingdom of England 1216 AD .save" --mods campaign_data/iberia_smoke/used_mods.mk1212.txt
```

In a custom battle you always command alliance 0, which the engine makes the owner (defender) of a siege. To play the attacker, use `--campaign`. It opens a disposable copy of the save with the bridge in every fought battle; nothing is clicked for you. Without `--mods` it runs vanilla; it never inherits your mod list. Saves you make in it stay. To force a war: state_writer `force_declare_war` (see the experiment log, 18 Dec night).

Close Attila (or Ctrl+C) when done. Output: `battle_bridge/runtime/recording.jsonl` (first line = full start state, then one line per second with changes, plus `"event"` lines).

---

## Step 4 — Teardown and verification (mandatory)

1. Stop the Attila PID that the launcher printed:
   ```powershell
   Stop-Process -Id <pid>
   ```
2. Verify the protected files (this also restores any that changed):
   ```powershell
   python -c "import sys;sys.path.insert(0,'.');from pathlib import Path;from battle_bridge import launch_battle as lb;from game_controler.start_game_continue.launch_continue import detect_game_root;print(lb.verify_or_restore(detect_game_root(),Path('battle_bridge/runtime/backup')))"
   ```
   Expected: `{'auto_save.save': 'unchanged', 'Quick Save.save': 'unchanged', 'used_mods.txt': 'unchanged'}`.
3. Delete any extra test XMLs you put into `data/script/llm_battle/`. Keep `llm_battle.xml`, `llm_battle.lua` and `llm_battle.owner`.
4. Add the results to `docs/agents/experiment-log.md`.

---

## Making a new battle

Copy `battle_bridge/specs/romans_vs_vandals.json` and change the factions, unit lists, `map`, `weather`, `time_of_day`, `season`, `duration` or `skip_deployment`.

- Use unit and faction keys that exist in the game data of the mod list you launch with. `validate_spec` only proves the string exists somewhere in the table: Dawnless Days factions are `rom_fact_<name>`, the bare `<name>` crashes on load.
- Use unit and faction keys that exist in vanilla. Known-good keys are in the shipped XMLs (`att_rom_*`, `att_ger_*`, `att_nor_*`, `att_fact_eastern_roman_empire`, `att_fact_western_roman_empire`, `att_fact_vandali`, `att_fact_visigothi`, `att_fact_saxones`).
- Keys are not checked against the game DB yet, so a wrong key will probably crash the game.
- Only `terrain/battles/ad_decimum/` has been verified as a map.

---

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Exit code `3221225477` (`0xC0000005`) within ~10 s, no `[Lua]` lines after TWASE init | The XML is invalid for the engine. Known cause: a missing `<victory_condition>` / `<rout_position>` (the builder adds them). Bisect by swapping parts with a shipped XML. |
| `_loaded` in `results.txt` but no `battle_state.json` | An error inside a callback (swallowed by the engine). Look for `snapshot error`, `encode error` or `state write failed` in the TWASE log. Remember there is no `math.huge`. |
| `results.txt` has no line for an order | The order line was invalid, or the id was already used. `client.py` makes unique ids and validates tokens. |
| Every order times out, state `tick` frozen | The battle is at speed < 0.1 (timer stopped; can't recover, restart the battle) or the battle reached `Complete` (normal: the timer ends there). |
| `attack` accepted but the unit doesn't move | The target isn't visible to the attacker's alliance (`seen_by`). Move closer or scout first. |
| Enemy army walks away after `release` | Normal: the AI returns to its own plan (the Vandals defend ~900 m west). Keep it controlled for tests. |
| `VictoryCountdown` lasts minutes | Send `end_phase`; `Complete` and the results screen follow within ~10–60 s. |
| `withdraw` does nothing | It only acts on units that are engaged; idle units ignore it. |
| Campaign battle loads but nothing moves, phase `PrebattleWeather` | The loading screen ("wait / start deployment") waits for input: send `end_phase` (twice) to reach `Deployed`. |
| Campaign "fight" click does nothing | The popup was still animating, or the wrong `button_attack` was clicked: use the path `button_set_attack/button_attack` (default in the hook). |
| Battle Lua dies silently after a code change, later events look like garbage | Avoid 4-argument `string.find`, `string.lower` and per-item closures in big loops; keep battle Lua to plain calls. |
| A test says "Attila.exe is already running" | A previous run is still tearing down. Wait for its `"protected"` line. Never start two runs at once. |
| Launcher says Attila is already running | Close it (only if you started it), then wait until the process is gone before relaunching. |
| Loose files ignored | Check `<game>/data/script/llm_battle/` contains the files, and that the XML path argument matches. |
