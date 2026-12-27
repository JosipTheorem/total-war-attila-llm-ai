# LLM battle loop (ASCII map + order lines)

The main path for LLM-commanded battles (`ai_agent/battle_ai/run_ascii.py`). State of 27 Dec 2026.
How to run it: `HOW_TO_RUN_BATTLE_LIVE_TESTS.md` Step 3d. The in-game bridge under it: `battle_bridge_technical.md`.
Live results: `experiment-log.md`. It is started by hand; campaign battles are not handed to it yet.

## Idea
- Every ~3 s a text picture of the battlefield goes to an LLM. It replies with short order lines; Python checks them
  and sends them to the game. The battle keeps running at normal speed while the model thinks.
- The LLM decides everything. Python adds no tactics.
- Game facts in the prompt are fine, tactic rules are not. A fact goes in only once it was seen live or measured.
- The prompt explains only what can be used right now, so it stays short.

## One round
```
battle_script.lua --(battle_state.json, ~1 s)--> BattleView.prompt()  picture
                                                 live_system_prompt() goal, facts, order formats usable now
                                                 ask_model()          one fresh `claude -p` call
game <--(command.txt)-- client.send_many() <---- line_orders.parse()  validated commands
                        game's answers --------> BattleView.remember() current orders, formations, recharge
```
Rejected and refused orders appear in the next picture under `LAST ORDERS`.

## Files
| File | Role |
|---|---|
| `ai_agent/battle_ai/run_ascii.py` | Loop, call timing, `Planner` thread, `apply_plan`, command line |
| `ai_agent/battle_ai/battle_prompt.py` | `BattleView`: map, unit rows, memory of orders; system prompts; `show()` decides what is explained |
| `ai_agent/battle_ai/line_orders.py` | Order lines -> bridge commands, drawn formations, every rejection reason |
| `ai_agent/battle_ai/abilities.py` | Formations and abilities: who has what, prompt text, on/off and recharge tracking |
| `battle_bridge/unit_data.py` | Reads unit classes and the ability catalogue from the game's and mods' packs |
| `battle_bridge/battle_script.lua`, `client.py` | In-game bridge and its Python side |
| `tests/test_battle_prompt.py`, `test_line_orders.py`, `test_battle_planner.py` | Offline tests |

Older path with JSON orders, kept: `run_battle.py`, `run_versus.py`, `orders.py` (run guide Step 3c).

## Two LLMs
- **Officer** (`--model`, default `claude-sonnet-5-6` low): every 3 s. Before first contact, while no visible enemy is
  within 250 m (`--far-m`) of any own unit, only every 12 battle seconds (`--far-period`). Once there is a general's
  plan it only changes orders where the situation changed, else it replies `wait`.
- **General** (`--planner-model`, same default; `""` = off): runs in the background. Starts when half of the enemy units
  are visible, then every 40 s (`--plan-every`), at first clash, and when any unit starts routing (at most once per 15 s).
  Replies `PLAN: ...` plus order lines, which are sent at once. The officer then sees `GENERAL'S PLAN`.
- If both order the same unit, the general wins unless the officer's order came from a newer picture.
- Every call is stateless: no history, tools, MCP, hooks or CLAUDE.md. What must be remembered (plan, orders and their
  age, last results) is written into the picture.

## What the model sees
- **Map:** 20/40/80/160 m cells on a 40x24 grid. Capitals = ours, small = enemy, digits = allies. Only the part with units
  is printed; long empty gaps collapse to one line. Only enemies the game marks as seen are drawn, because an attack on an
  unseen unit silently does nothing.
- **Drawn formation:** `YOUR FORMATION` below the map shows a standing formation with its true spacing (20 m cells would
  fake holes).
- **Own unit row:** type, (GENERAL), role, men, total kills, facing, cell, status (`fighting e 12m, b 19m`), formations and
  abilities, losses and kills of the last 20 s, ammo and range, nearest enemy, `coming: g 60m`, current order with its age,
  `in the way: e 80m ahead`. Example from a live lab:
  ```
  J  lancers of the oasis  cavalry  80/80  0 kills in total  facing N  at 25,11  idle  | wedge on, frenzy in 164s, rapid advance ready, scare ready | order: none
  ```
- Routing own units are one short line: they take no orders.
- **Goal** by `--role`. Until first contact the attacker is told that the defender waits, the defender that the attacker
  marches at it.
- **Game facts:** straight-line moves, melee targeting, no clean disengage, flank and rear, archers lose in melee, cavalry
  charge, spears (and pikes) v cavalry, the general's death. No unit stats yet.

## Orders
One order per unit per reply; formations and abilities go beside it.

| Line | Meaning |
|---|---|
| `A to 12,05` / `A to 12,05 facing N` | go to column 12, row 05 |
| `A move NE 100` | 100 m in one of 8 directions |
| `A,B attack c` | visible enemy only; units with ammo stop at range and shoot |
| `A charge c` | the same, but hand to hand without stopping to shoot |
| `A attack c via 24,05` | go there first, then attack without a new order (`charge` too) |
| `A,B face E` | turn in place |
| `form 12,05 N gap 40` + rows of letters | drawn formation, see below |
| `A,B shield wall on` / `off` | formation the unit has |
| `A use frenzy` | ability with a duration and a recharge |
| `wait` | nothing changes |

- Every move runs. Repeats of the current order are not sent again. `all` means every unit that can take the order.
- **Drawn formation:** front row first, `.` = empty place, short rows centred, the middle of the front row stands on the
  cell; `gap` 15-150 m between centres. Units take no new orders until in place, an enemy within 40 m, or 60 s passed.
  The engine's own group formations do nothing, so each unit is placed separately.

### What is explained when (`BattleView.show`, `ability_lines`)
| Part | Shown |
|---|---|
| `form` | general always; officer until first contact, or while there is no general's plan |
| `attack`, `via` | general always; officer with an enemy in sight |
| `charge` | with `attack`, when one of our units has ammo |
| formations | only those our fighting units have |
| abilities | only those one of our fighting units has ready |
| walls and gates, allies, pikes | only when there are any |

## Formations and abilities
**General rule, so mods work:** the code contains no ability keys. Mods reuse the game's keys for other things (in
Dawnless Days `com_rally` is the Horn of Gondor and `cantabrian_circle` is Replenish Ammo), so a key says nothing.

1. **What an ability is** comes from the numbers in `unit_special_abilities` (`unit_data.ability_rows`): duration, recharge,
   uses, range, formation, "cannot move" flag, target. Mod packs override the base game; the first mod in the list wins.
2. **Name and text** come from the localisation files, shortened to about 150 characters.
3. **Who has it** comes from asking every unit in the running battle (`can_ability`), at the start and when new units
   arrive. That also finds a general's abilities, which are not in the unit data.

Left out by their numbers: passive traits (stamina, training, sea sickness), "kill elephants" (no duration, no formation)
and abilities that only make sense on a chosen spot. Ship abilities appear only on ships.

Rules seen live (evidence in `battle_bridge_technical.md` §5b):
- A formation is a toggle, one at a time per unit. It survives moving, attacking and routing.
- Only units with the pike phalanx start in their formation; sending the toggle takes them OUT of it.
- Static formations cannot move. When such a unit gets a new order the code switches the formation off first; switching
  one on is rejected while the unit is still moving.
- The recharge counts from the moment of use.
- There is no target: an ability works on or around the unit itself. "Encourage" helps the unit that uses it, "Scare"
  hits the nearest enemy. An ability against enemies is rejected when no visible enemy is in its range.

The game reports no state back, so the row (`on`, `off`, `ready`, `active 12s more`, `in 164s`) is tracked from the orders
it accepted. An ability it refuses twice is no longer offered for that unit.

## Known limits
- How strong each ability is has not been measured, only that it takes effect.
- If the game itself ends a formation, the row stays wrong until the next toggle.
- MK 1212: the ability data is read correctly offline, not yet tried in a battle.
- No LLM has played a battle with the ability orders yet.
- No unit stats in the prompt, so the models do not know when to hold and when to charge.
- Models fixate on one target (often the enemy general) while enemy archers shoot freely.
- Officer and general sometimes reverse each other within seconds.
- Difficulty settings do not seem to reach command-line battles (`handicap` 0.0 at very hard).

## Decided against
Priority ranking line, Python-made tactics, conditional or abort orders, predicting enemies that will cross an order's line.
