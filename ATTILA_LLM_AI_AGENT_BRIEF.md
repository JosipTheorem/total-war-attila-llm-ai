# Project Brief: LLM-Controlled Opponents for Total War: ATTILA

**Working title:** ATTILA Agent Commander  
**Research snapshot:** 8 November 2026  
**Target:** **Total War: ATTILA on Windows, including modded campaigns**  
**Intended audience:** An autonomous coding agent (Codex, Claude Code, or similar) tasked with investigating, prototyping, and then implementing the project.

> \*\*Instruction to coding agent:\*\* Treat this as a research-backed engineering brief, not as proof that every interface works in a live campaign. \*\*First demonstrate the game-side read/write bridge and enemy-faction control in a real Attila installation.\*\* Record what is tested, what only appears in documentation, and what is still impossible. Do not promise a complete LLM opponent before those feasibility gates pass. Do not silently switch the target to Warhammer or another Total War game.

\---

## 1\. Vision

I love Total War but the built-in strategic and tactical AI can be predictable, passive, or simply stupid. I want to use my **existing ChatGPT Plus / Codex or Claude Pro / Claude Code subscriptions**, via their **official command-line clients**, as the strategic brain of **one or a few selected enemy factions** in Total War: ATTILA. **Do not use separately billed model API calls by default.**

My goal is not to play the game automatically for myself. I want a **more dangerous, coherent, resource-aware, strategically creative opponent** while I control my own faction as usual.

A successful agent would, within Attila's actual rules:

* Set and maintain longer-term goals (conquer a province, secure a frontier, undermine a rival).
* Assess opportunities and threats using *current game state* and limited strategic memory.
* Coordinate multiple armies instead of sending them to die individually.
* Prefer sensible recruitment, construction, technology, economy and diplomatic policies, **to the extent that legal game interfaces permit these actions**.
* React to the player, but not cheat with omniscient information, free troops or fabricated gold.
* Optionally command enemy units in real-time battles via a hybrid tactical planner + fast local executor.
* Work with major Attila overhaul mods (e.g. Medieval Kingdoms 1212 AD, The Dawnless Days, other custom factions and unit packs), **subject to actual compatibility testing**.
* Control configurable factions only; all other factions retain native AI.
* Fail safely and permit return to native behavior.

**Success criteria:** Better *decisions*, not just harder difficulty or inflated enemy bonuses. The system must be observable, reproducible, and demonstrably improve coordination against vanilla AI in repeatable scenarios.

### Explicit non-goals for v1

* Training or fine-tuning a new foundation model.
* An LLM inference request every second, or issuing every unit micro-command through a language model.
* Replacing all factions' AI at once.
* Rebuilding Attila's pathfinding, combat simulation, or campaign rules.
* Using fake cheats (`grant\_unit`, free cash, instant technology or teleporting) as the standard execution method.
* Shipping a multiplayer exploit, anti-cheat bypass or public model-credential proxy.
* Using UI screenshots/OCR as the *first* choice when structured game telemetry can be obtained.

\---

## 2\. Key result of external research

**I did not find a verified, finished, publicly documented end-to-end Attila mod that already lets an external LLM control an enemy faction through ordinary campaigns and all ordinary battles.** This is not proof that none exists. The important discovery is that **Attila-specific modding foundations now exist**, including two script extenders, a scripting console, official campaign/battle scripting interfaces, and modding tools. Other Total War projects offer *architecture* and some reusable external logic.

### 2.1 Attila-native projects — first priority

|Resource|Evidence / what exists|How to use it|Caveat|
|-|-|-|-|
|**TWASE — rfuzzo**|MIT-licensed **Attila script extender**; in-game Lua console, Lua logs, auto-load script mods from a campaign `mods/\*/scripting.lua`, `twase` API for faction attitudes and region/database queries. Windows build support tied to specific Steam/GOG game binaries.|**Primary candidate for a development entry point.** Inspect source; prototype reading faction state and running campaign Lua without overwriting a major overhaul's main script. Potential host for a new bidirectional command bridge.|Small/new project, game-build-specific native hooking. Its README does **not** establish an already-made LLM bridge or full enemy action control. Don't run another native extender concurrently until compatibility is confirmed.|
|**twdll — bukowa**|GPL-3.0 **C++/Lua extension** for Attila, with world/model/battle hooks and APIs such as `GetBattleInfo()`, `SaveGame()`, `LoadGame()`, model tweaks, unit removal and technology status. Authors document loading via the campaign's `scripting.lua` after the world exists.|Alternative/advanced native interface. Especially interesting for **extending missing game observability**, hooking lifecycle events, and adding carefully designed native order functions. Read its tests and source before extending it.|GPL obligations when redistributing derivatives; DLL/memory-hook complexity and game-version dependence. Documented functions are **not** a ready-made ordinary recruitment/building order API.|
|**Consul Scriptum — bukowa**|GPL-3.0 **in-game Lua console/sandbox** (normal `.pack`), supports Attila in **beta**. Can dynamically execute `.lua` files, transfer regions and inspect campaign state. Its battle mode is experimental for Attila.|Excellent **manual discovery and debugging tool**: find actual live context, dump test values, exercise harmless calls before writing a custom bridge.|Interactive debugging != automatic file/socket bridge. May conflict with other scripts, and beta support should be tested.|
|**Creative Assembly Attila campaign scripting docs**|Official list of campaign commands (notably `move\_to`, `attack`, `join\_garrison`, `disable\_movement\_for\_faction`, `enable\_movement\_for\_faction`, `FactionTurnStart` event).|Build a **capability/probe matrix** from documented commands. Test using safe disposable saves.|Official page explicitly warns some old commands might have degraded. The documented `disable\_movement\_for\_faction` **freezes all characters**; do not assume it selectively disables *only AI* while still allowing scripted movement.|
|**Creative Assembly Attila battle scripting docs**|Official Lua battle object model, access to armies/units, `unitcontroller`, `take\_control`, `release\_control`, `attack\_unit`, `goto\_location`, `change\_formation`, timers, and `AIObjectivePlanner`.|Strong basis for eventual **hybrid tactical control**, especially giving high-level objectives to groups while native AI handles detail.|The docs primarily explain **scripted battles with battle XML**, not guaranteed injection into arbitrary normal campaign battles. This is the **main battle integration feasibility gate**.|
|**Rusted PackFile Manager (RPFM)**|Reads/edits Attila `.pack` files, DB, scripts, localization; modding support includes Attila.|Inspect actual active mods; compare override order; create an additive pack; discover modded faction/unit/building keys.|Inspect conflicts and avoid modifying subscribed Workshop packs directly.|
|**WH3-Mod-Manager (Shazbot)**|Supports Attila; preset/load-order management, conflict checks and pack table inspection; repo mentions pack CLI/MCP tools.|Optional **mod inventory/conflict scanner** and development tooling.|Its per-game functionality must be tested for Attila; not a live Attila game-control API.|

Primary source links:

1. TWASE: https://github.com/rfuzzo/TWASE
2. twdll: https://github.com/bukowa/twdll and docs https://bukowa.github.io/twdll/
3. Consul Scriptum: https://github.com/bukowa/ConsulScriptum and https://consulscriptum.com/ and Attila workshop https://steamcommunity.com/sharedfiles/filedetails/?id=3717893382
4. Official Attila campaign script commands: https://wiki.totalwar.com/w/Total\_War:*ATTILA\_KIT*-\_Campaign\_Script\_Interface
5. Official Attila extra scripting/event guides: https://wiki.totalwar.com/w/Total\_War:*ATTILA\_KIT*-\_Extra\_Scripting\_Guides
6. Official Attila battle scripting: https://wiki.totalwar.com/w/Total\_War:*ATTILA\_KIT*-\_Battle\_Script\_Documentation
7. Attila Kit scripting index: https://wiki.totalwar.com/w/Total\_War:\_ATTILA\_Kit\_Scripting.html
8. RPFM: https://frodo45127.github.io/rpfm/
9. WH3-Mod-Manager: https://github.com/Shazbot/WH3-Mod-Manager

### 2.2 Related projects from other Total War games — reuse concepts, not game-specific APIs

|Project|What to borrow|What **not** to assume|
|-|-|-|
|**rome-battle-ai** (MIT)|LLM commander + a **fast deterministic reflex executor**; compact tactical observations; periodic/event-triggered replanning; structured orders; model-provider abstraction.|Its hooks and memory structures target **Rome: Total War Remastered**, not Attila. Do **not** copy its hook/offset code into Attila.|
|**WH3-MCP** (MIT)|An excellent **two-file JSON command/result bridge** idea, command IDs, tool wrapper, structured state extraction, acknowledgements. It polls a command JSON file about once per second in Warhammer III.|Warhammer III has a different scripting/runtime environment. **This does not prove Attila Lua can read/write files or poll during gameplay.** Reimplement after capability tests.|
|**tww3-mod-wingman**|Sequenced campaign actions, recovery from stalled turns, order budgets, autopilot safety, post-battle handling, spectator/debug UI, save persistence.|Its Warhammer-specific campaign manager, UI and scripting functions are **not** a drop-in Attila port. Check its license before copying source.|

Links:

* Rome Battle AI: https://github.com/Cegli865/rome-battle-ai
* WH3-MCP: https://github.com/PassingByPixels/wh3-mcp
* Wingman: https://github.com/JosiahSiegel/tww3-mod-wingman

### 2.3 Existing Attila 'AI improvement' mods are NOT LLM agents

They change AI data, personalities, recruitment templates, military priorities, or balance; they do not demonstrate external LLM-driven turn-by-turn reasoning. However, they are valuable for baseline comparison, mod compatibility, and understanding what native data knobs actually achieve.

* **BRAN MK 1212 CAMPAIGN AI:** changes aggression, expansion, diplomacy, military economy and other campaign behavior for Medieval Kingdoms 1212 AD. Workshop listing warns against combining it with other AI submods. https://steamcommunity.com/sharedfiles/filedetails/?id=1969390751
* **BRAN MK 1212 BATTLE AI:** changes battlefield settings, morale/formation behavior and balance; not an LLM controller. https://steamcommunity.com/sharedfiles/filedetails/?id=1970248844
* **Better AI Recruitment and Army Composition:** changes AI recruitment composition, especially melee vs missile priorities; useful as a native-AI baseline. https://steamcommunity.com/sharedfiles/filedetails/?id=575505020
* **The Dawnless Days:** a large Attila overhaul whose 2026 changes include AI personalities, task generators, construction guidelines and recruitment templates; a useful example of how deep Attila's data-driven AI settings can go. https://www.nexusmods.com/totalwarattila/mods/1

**Important:** Several Steam Workshop pages show warning banners about unavailability/incompatibility while still exposing mod descriptions. Verify actual workshop availability and compatibility inside the installed game; never assume these warnings are irrelevant.

\---

## 3\. Architecture: strategic agent + Attila bridge + game-side executor

```text
User plays ATTILA normally (heavily modded campaigns possible)
                          |
             ATTILA game-side script / optional native extender
                 |                         ^
          observation export         validated action import
                 v                         |
       +--------------------------------------------+
       | Local Attila Bridge (Python recommended)     |
       | - lifecycle detection / campaign-turn gating  |
       | - compact state and modded key resolution      |
       | - action legality checks / ACK / retries       |
       | - executable capability registry              |
       | - save identity, logs, telemetry, watchdog     |
       +--------------------------------------------+
                 |                         ^
         compact, redacted state      structured JSON plan
                 v                         |
       +--------------------------------------------+
       | Strategic Planner                           |
       | official Codex CLI / Claude Code CLI         |
       | one or a few selected AI factions             |
       | per-turn/event planning, short memory         |
       +--------------------------------------------+

     Later, for real-time battles:
         tactical snapshot -> LLM battle objectives (slow)
                             -> local tactical/reflex controller (fast)
                             -> Attila battle unitcontroller / AI planner
```

**Separate two different responsibilities:**

1. **Thinking:** Model chooses objectives, priorities and *intended* actions. Its output is structured data, not arbitrary Lua code.
2. **Doing:** Local validator + Attila-side executor perform only operations proven legal and available for the correct faction, game mode, save and turn. The engine remains responsible for actual mechanics.

### 3.1 The bridge: candidates in preferred investigation order

1. **Vanilla `.pack` + Consul Scriptum proof-of-concept.** Test listening to a campaign event and reading a small part of the live model; run a harmless known game-interface call in a disposable save. Check if sandboxed Lua supports any *safe* file read/write.
2. **TWASE + dedicated `mods/attilla\_agent/scripting.lua`.** Prefer additive script loading instead of replacing `campaigns/<campaign>/scripting.lua` belonging to the overhaul. Add export/import or bridge plugin only if its code/extension mechanism allows it.
3. **twdll/native C++ shim** if native state access, missing APIs, polling, or normal battle hooks require it. Start with a tiny instrumented PoC. Don't combine native hook frameworks without compatibility analysis.
4. **UI automation fallback** only for actions that cannot be legitimately issued through the script/game API, and only if bounded and reliable. Human-UI automation generally cannot straightforwardly control *another faction's* private UI; do not pretend it solves enemy AI control.

**IPC:** Prefer atomic versioned JSON request/result files *only after testing that Attila-side code can use them*. If not, implement a narrow Windows named-pipe or localhost bridge in a trusted native component; no arbitrary Lua `eval` from LLM output, no untrusted listeners, no credential forwarding. Never execute LLM-authored code directly in the game.

Message envelope (example, **our proposed protocol**, not an existing Attila API):

```json
{
  "protocol\_version": 1,
  "campaign\_id": "sha256-of-save-and-mod-context",
  "turn": 38,
  "faction\_key": "faction\_key\_from\_live\_game",
  "sequence": 221,
  "request\_id": "unique-uuid",
  "kind": "execute\_plan",
  "actions": \[
    {"id":"a1","type":"move\_army","army\_id":"stable\_army\_ref","destination":{"x":42.0,"y":19.5}}
  ]
}
```

Validate all fields. Require exact game/save/faction/turn match; reject stale messages. On retries, do **not** double-execute a successful action. Return per-action status and observed state after execution.

### 3.2 Model input

Use **current structured state**, not a giant accumulated chat transcript:

* `campaign\_id`, game/mod build, turn, selected faction and whether it is actually controlled by the AI.
* Faction treasury, income, upkeep, public order, food, religion/sanitation if available, war/diplomacy state.
* Regions, neighbors, settlement buildings, slots and available improvements **only if these can actually be read**.
* Armies (stable IDs or verified lookup strings), units, strength estimates, replenishment, position, movement allowance, local enemy threat.
* Reachable targets, province adjacency, distance and reinforcement support; avoid requiring the model to infer navigation from raw XY alone.
* Available executable actions **with validated options** and explicit costs.
* Fog-of-war-aware observations: don't expose enemy forces that the faction could not plausibly observe.
* Small persistent memory: long-term objective, target, commitment horizon, recent setbacks, last execution failures, enemies previously encountered.
* World changes since last planning call, not every irrelevant entity in the world.

Small memory is enough because all objective game facts are read again each turn. Save history/logs **outside** the prompt for debugging and evaluation.

### 3.3 Strategic reasoning policy

Planner should return a **hierarchy**:

1. **Long-term objective:** e.g., unite a specific region while keeping the main frontier defended.
2. **Operational objectives:** e.g., concentrate two armies at a staging area; defend supply routes; replenish after a costly battle.
3. **Current-turn plan:** individual executable instructions, with priorities, prerequisites and a fallback.

A local *deterministic* planner/evaluator should provide the model with candidate targets, reachable tiles, army ratios, budget availability and legality checks. A model should rank and combine these, not fabricate coordinates, ignore costs or call undocumented engine APIs.

Avoid strategy oscillation: maintain goals for several turns unless something materially changes. Allow adaptive replanning on lost settlements, sudden armies, defeat, diplomacy changes, or new opportunities.

**Personality:** Different factions can have different risk tolerances, diplomatic ethics, defensive priorities and victory objectives. Use mod-supplied faction traits if available. Do not let a single shared model secretly coordinate opposing factions via one shared strategic memory.

### 3.4 Example output schema (proposal, NOT verified action support)

```json
{
  "faction\_key": "actual\_game\_faction\_key",
  "turn": 38,
  "objective": "secure the eastern border then counterattack",
  "stance": "defensive",
  "actions": \[
    {
      "priority": 1,
      "type": "move\_army",
      "army\_id": "army\_ref\_17",
      "destination\_id": "reachable\_tile\_or\_named\_target\_4",
      "reason": "join friendly reinforcements"
    },
    {
      "priority": 2,
      "type": "recruit\_units",
      "army\_id": "army\_ref\_17",
      "unit\_key": "verified\_mod\_unit\_key",
      "count": 2,
      "reason": "strengthen infantry screen"
    }
  ],
  "memory\_update": {
    "goal": "defend eastern border",
    "last\_failure": "avoid isolated attack"
  }
}
```

**Warning:** `recruit\_units` is an *aspirational* action; currently no verified legal Attila AI recruitment command has been established by this research. Do not implement it with fake spawning or unstated costs. Feature-gate unsupported actions, and make the validator tell the model what is actually executable.

\---

## 4\. Campaign control: supported primitives vs unsolved mechanics

### 4.1 Attila commands documented by Creative Assembly (all require in-game testing)

Attila's **campaign game-interface** reference lists:

* `move\_to(character\_lookup, x, y, queued)` — character movement (actual legality and what happens for NPC faction must be tested).
* `attack(attacker\_lookup, target\_lookup, queued)` — scripted attack of character target; docs contain an apparent copy/paste error in their example (the command is named `attack` but example begins `move\_to`).
* `join\_garrison(...)`, `leave\_garrison(...)`, `seek\_exchange(...)` — campaign army/garrison operations.
* `disable\_movement\_for\_faction(faction\_key)` / `enable\_movement\_for\_faction(faction\_key)` — documented freeze/unfreeze, **not a proven selective native-AI override**.
* `add\_exclusion\_zone(...)` — potentially restrict native AI movement in an area.
* `disable\_movement\_for\_ai\_under\_shroud(...)` — scoped movement restriction; do not confuse with a general faction ownership switch.
* `force\_change\_cai\_faction\_personality(...)` — native AI steering, useful for hybrid mode, not equivalent to direct orders.
* `FactionTurnStart`, `FactionTurnEnd` in the official event interfaces; scripts can observe lifecycle changes.
* `grant\_unit`, `create\_force`, `treasury\_mod`, `force\_diplomacy`, etc. exist as **scripted force/cheat-like operations**, but are *not* evidence of real vanilla-style, cost-aware recruitment/diplomacy. **Do not use them to simulate legitimate purchases by default.**

References: the official campaign interface and extra scripting guides above.

### 4.2 The critical campaign tests

**P0a — Read live campaign:** On a local disposable save, read an enemy faction's treasury, its armies and their positions, and its owned regions. Prove how to get a valid lookup for an army from the live model. Save sample structured output.

**P0b — Execute enemy move:** Issue `move\_to` to one *non-player* army in a normal campaign, verify it legally moves without teleporting, and observe the result after one tick/turn. Test while the player is taking a turn and while the enemy turn is active.

**P0c — Suppress conflicts:** Test whether native AI overrides the scripted move. Investigate which restrictions/AI-personality techniques work in Attila; **don't assume Warhammer's `cai\_disable\_movement\_for\_faction` exists in Attila**. Prove that any attempted freeze does not also block our own move or permanently stall the turn.

**P0d — Recruitment \& construction:** Find **real** action APIs (or engine UI/order-queue hooks) for an AI-owned faction to recruit and build while deducting actual resources and observing normal turns/time. If unavailable, keep those parts native and only *influence* through legal AI configurations. No fake instantaneous `grant\_unit`/cash adjustments.

**P0e — Turn lifecycle:** AI turns may pass faster than CLI response latency. Determine whether orders can be prepared during the **player turn** and applied atomically at a verified safe point, or whether a safe deferral mechanism is possible. Do not disable turn progression globally without proof that it can be restored safely. **Never leave an infinite turn-blocking loop.**

**P0f — Save/reload:** Confirm hooks, controlled faction list, memory state and pending actions survive save/reload without duplicate commands. Check clean fallback if CLI is unavailable or the mod is disabled.

### 4.3 Recommended MVP campaign strategy

* Begin with **one enemy faction and one army**.
* Initially control **only movement/target selection** if validated; leave economy, construction, recruitment and diplomacy to native Attila AI.
* Prove attacking, siege entry and reinforcement coordination individually before turning on a longer-range autonomous plan.
* Gradually expand the action registry **only when there is a legal engine path**.
* If full enemy control proves impossible, a transparent **hybrid AI steering mod** is still valuable: LLM chooses strategy while native AI performs lower-level tasks guided by supported faction behavior settings, mission markers or data changes.
* Do not frame a hybrid result as full replacement.

\---

## 5\. Battles — plan for a later, separate milestone

### 5.1 Evidence: Attila already exposes battle unit commands

Creative Assembly's Attila battle docs describe:

```lua
-- Illustrative excerpt of the documented object model.
-- Only use inside an actually supported battle-script context.
local battle = empire\_battle:new()
local alliances = battle:alliances()
local army = alliances:item(1):armies():item(1)
local unit = army:units():item(1)
local controller = army:create\_unit\_controller()
controller:add\_units(unit)
controller:take\_control()
-- Supported commands in documentation include:
-- controller:goto\_location(battle\_vector, move\_fast)
-- controller:attack\_unit(target\_unit, primary\_attack, move\_fast)
-- controller:change\_formation(formation\_key)
controller:release\_control()
```

It also describes an **AI objective planner** with `defend\_position(position, radius)`, `attack\_unit(target)` and `capture\_settlement(start, end)`. This is potentially preferable to taking over every unit. **Control handback may cause strange native AI behavior; test explicitly.**

### 5.2 The major unsolved battle problem

Those functions are documented in the context of **scripted battle definitions and battle XML**. We do **not yet know** whether we can initialize them in every normal field/siege battle arising out of a modded campaign, and on the actual enemy army.

**First battle proof:** Initiate an ordinary non-scripted battle from a campaign. Show that our code receives a battle-start signal, obtains a live army/unit hierarchy for the enemy, issues **one** safe order (or an AI planner objective), and regains native control cleanly at the end. If no Lua context is available, research **twdll battle hooks** or a new narrow native bridge; never claim the battle half is finished based on custom scripted-battle demos.

### 5.3 Hierarchical tactical controller

**Slow LLM commander:** every \~10–30 seconds *when safe* or on major events. Observes compact battle state (friendly/enemy visible units, positions, strength, morale, fatigue, ammo, formations, terrain and objectives), produces group goals:

* hold center, avoid exposing general
* position spearmen to intercept enemy cavalry
* skirmish / target lightly protected unit
* commit reserves after enemy flank weakens
* coordinated attack/withdrawal

**Fast local executor:** \~2–4 updates/second *if feasible*, entirely local and deterministic; checks threats, target validity, routes, spacing, minimum morale, ranged line of sight and triggers a replan when necessary. Avoid repeated oscillating movement and pointless micro-orders.

**Game engine:** pathfinding, combat physics and unit movement remain native.

**Special cases:** siege paths, ladders/gates, ambushes, naval battles, artillery, reinforcements and deployment are distinct later phases. Start with ordinary land battles and 1v1 armies.

Reuse **architecture**, state/action schemas, and tested heuristics from `rome-battle-ai`; implement Attila-specific memory/control from scratch. Don't copy Rome-specific memory addresses.

### 5.4 Battle fallback

If the enemy-side control hook fails, immediately stop the tactical controller and return units to native AI. If controller order acknowledgements are stale or an LLM call times out, local executor continues current safe goals or yields control. A delayed model response **must not issue commands** for a battle that has already ended.

\---

## 6\. Subscriptions and model invocations

Default requirement: use **official** CLI tools logged into the user's eligible accounts, not API keys or an unofficial subscription-to-API gateway. Check current provider terms, available models, quotas and whether scripted personal use is supported. Subscription is **not unlimited**, and coding-focused clients may introduce latency/overhead for game turns.

* **Codex:** documented `codex exec` noninteractive mode, `--output-schema`, `--output-last-message`, `--ephemeral`. Use read-only/no edits for inference; feed an explicit JSON state, produce schema-validated JSON; don't provide write access to game/mod folders to the LLM process.
* **Claude Code:** documented print/headless mode `claude -p ... --output-format json`; use a provider adapter and validate the nested response. Subject to subscription limits and current permitted usage.
* **Model selection:** configurable medium/standard model, low/medium effort for ordinary turns; more expensive reasoning only for rare major strategic decisions. Never hardcode a particular model alias as guaranteed available.
* **One planner call per controlled faction turn initially.** Additional calls only for changed circumstances or special events. No LLM inside tight battle-control loops.
* **Timeouts:** separate timeouts for external inference, game RPC and fast tactical control. Hard call budget per faction and battle.
* **If an invocation is throttled or fails:** cached goal/local heuristics, or return to native AI. No blocking of player progress.

Official CLI references:

* Codex noninteractive: https://learn.chatgpt.com/docs/non-interactive-mode
* Codex CLI reference: https://learn.chatgpt.com/docs/cli/reference
* Claude Code headless docs: https://code.claude.com/docs/en/headless

**Request-count example (illustrative only):** 1 faction × 50 turns = \~50 campaign planner calls; 3 factions × 50 turns = \~150. Battle usage depends on how often the tactical commander replans. These numbers are *requests*, not tokens or subscription quota units.

### Model-adapter contract (proposed)

```python
class PlannerAdapter:
    def plan\_campaign(self, state: dict, schema: dict, timeout\_s: int) -> dict:
        """One bounded, validated, noninteractive CLI invocation."""
        raise NotImplementedError

    def plan\_battle(self, state: dict, schema: dict, timeout\_s: int) -> dict:
        raise NotImplementedError
```

Use subprocess argument arrays, not shell-interpolated user or model strings; handle JSON parsing, code fences, unexpected CLI output, rate limit, and timeout explicitly. Avoid leaving live coding agents running unattended with broad file-system/tool permissions.

\---

## 7\. Support for modded Attila campaigns

The mod list is not yet specified. **Do not assume vanilla faction keys, unit IDs, campaign folder paths or building trees.** Make the tooling discover them from the game and active `.pack` files.

1. **Enumerate active packs and their load order** (RPFM / installed mod manager). Hash/record mod list in session metadata.
2. **Resolve campaign folder** (`main\_attila` for vanilla grand campaign; an overhaul may change the target). Consult the active `campaigns` table / pack script paths. Do not overwrite the mod's `scripting.lua` without proof it is safe.
3. **Discover actual faction keys and live game entities.** Use real model references, not display names, where possible.
4. **Generate valid action catalog from the active campaign**, including modded unit/building/technology keys and costs as read from current state or game tables.
5. **Hook conflict detection.** AI overhaul mods often modify CAI tables; identify conflicts and provide opt-in behavior. Do not stack incompatible CAI mods blindly.
6. **Save versioning.** Save metadata includes game patch, pack hashes, faction list, agent version and strategy state.
7. **Test matrix:** vanilla grand campaign first, then one large overhaul, then a mixed mod setup. Test fresh campaign and existing save separately.

**Approach:** Prefer an additive agent mod and external bridge. Leave third-party assets/pack files untouched. Do not redistribute borrowed assets or proprietary Total War files.

\---

## 8\. Suggested implementation layout

```text
attila-agent-commander/
  README.md
  docs/
    feasibility-matrix.md
    attila-api-probe-results.md
    mod-compatibility.md
    protocol.md
    experiment-log.md
  agent/
    strategic\_planner.py
    tactical\_planner.py
    evaluator.py
    goal\_memory.py
    schemas/
      campaign\_state.schema.json
      campaign\_plan.schema.json
      battle\_state.schema.json
      battle\_plan.schema.json
  bridge/
    server.py
    protocol.py
    game\_state.py
    command\_validator.py
    cli\_codex.py
    cli\_claude.py
    logger.py
    watchdog.py
  game\_mod/
    campaign/
      scripting.lua
      state\_probe.lua
      command\_executor.lua
    battle/
      battle\_probe.lua
      unit\_executor.lua
    native/                # optional only if feasibility demands it
  tools/
    inspect\_mods.py
    replay\_plan.py
    verify\_install.py
  tests/
    fixtures/
    test\_protocol.py
    test\_validator.py
    test\_turn\_idempotency.py
    test\_planner\_schema.py
    test\_fake\_game.py
```

`attila-api-probe-results.md` filename can be corrected to `attila-api-probe-results.md` during setup. The tree is a suggested design, not a prescribed framework.

### Instrumentation

Log: game build, active mods, faction/turn, state hash, planning duration, CLI exit status, input/output size, structured plan, validation failures, action status, actual new game state, total turn time, battle reaction latency, crash/hang. Do not store subscriptions' credential tokens or secrets. Add a **dry-run mode** that never modifies the game.

### Evaluation

Compare under similar starting saves/seeds and mod set:

* Number of idle turns or armies with no useful movement.
* Rate of mutually supporting vs isolated attacks.
* Frontier coverage, threat response, casualties relative to achieved gains.
* Economic sustainability and recruitment mix where executable.
* Illegal/stale/failed action rate.
* Human-perceived challenge and fun (not just enemy win rate).
* Runtime overhead, LLM request count and subscription throttling.

Keep vanilla and native AI mods as baselines.

\---

## 9\. Step-by-step work order and acceptance gates

### Gate 0: Source and environment audit — deliver *before* coding large features

* Clone/read the **current** TWASE, twdll and ConsulScriptum source/READMEs (inspect version and licensing).
* Read Attila campaign and battle docs; compare their named functions to actual Lua contexts.
* Check whether TWASE and twdll can each run against the **locally installed** Windows Attila binary; identify the installed game's version. Do not install both in the same test profile until collision risk is understood.
* Identify active mods and their script entry points; make a backup and disposable save.
* Produce `docs/feasibility-matrix.md` with confidence: `DOCUMENTED`, `PROBED\_WORKS`, `PROBED\_FAILS`, `UNKNOWN`.

**Done when:** We have chosen a tested entry point and can run a harmless Lua probe in a live campaign.

### Gate 1: Enemy campaign observation

* Listen to campaign lifecycle events and identify the selected enemy faction.
* Extract actual turn, faction identity, treasury, army list + positions and owned regions.
* Export one compact observation via a verified IPC mechanism (or log for first proof).

**Done when:** `state.json` matches the visible/verified game state in 3 consecutive fresh tests and one loaded save, without crashing.

### Gate 2: Legal enemy action and conflict test

* `move\_to` a test enemy army using a valid game lookup; verify destination and costs.
* Observe whether native AI overwrites the order, and test turn ordering and safe failure.
* Demonstrate **one legal attack/engagement order** if available.
* Implement command ACK, idempotency, validation and a safe stop switch.

**Done when:** One specified non-player faction can be reliably influenced through repeatable legal orders during an ordinary campaign without hanging the game.

### Gate 3: CLI planning integration

* Implement `CodexCLIAdapter` and optional `ClaudeCLIAdapter`, with schema-validated one-shot responses.
* Send compact state with selectable objective and real available action catalog.
* Execute a **single** validated action (or observe it in dry-run), collect result, update memory.
* Handle CLI failure, malformed JSON, timeouts and exceeded usage limits.

**Done when:** A complete read → plan → validate → execute → verify turn works without manual copy/paste.

### Gate 4: Campaign strategic behavior

* Add target scoring, staging/support logic, resource budgets, persistent goals, multiple armies and reactions to threats.
* Investigate economy/recruitment/building actions **individually**; only enable if legal action mechanism verified.
* Add native-AI fallback for not-yet-supported systems.
* Test same save over 20–50 turns and compare with native baseline.

**Done when:** Repeated campaign runs demonstrate coherent multi-turn operations without fake resources or stalled turns.

### Gate 5: Battle feasibility spike — independent track

* Verify injection/observation in a **normal campaign-triggered field battle**, not merely a scripted custom battle.
* Identify controlled enemy units, enumerate them and apply one reversible order.
* Prototype `AIObjectivePlanner` first; `unitcontroller` direct micro only if necessary.

**Done when:** An ordinary enemy battle unit obeys a script order and control can be returned safely, including battle end.

### Gate 6: Hybrid battle brain

* Reuse Rome Battle AI's event-driven LLM commander/local reflex **design**.
* Add group objectives, response deadlines, terrain/position telemetry and fallback policy.
* Benchmark battles against vanilla at fixed unit compositions and maps.

**Done when:** The hybrid can complete several ordinary field battles without stalls, collisions or excessive LLM calls. Siege/reinforcement support is separate work.

\---

## 10\. Risks and decisions

|Risk|Severity|Mitigation / decision|
|-|-|-|
|Script environment cannot control NPC faction as intended|**Critical**|Gate 2. Support hybrid AI steering if full override fails; do not call it full replacement.|
|Lua script cannot run in arbitrary normal campaign battles|**Critical**|Gate 5. Investigate twdll/native hooks. Keep campaign and battle integrations independent.|
|No real cost-aware construction/recruitment API for NPCs|**High**|Feature gate; leave those subsystems native unless native order queue proven. Never simulate with free spawning.|
|Attila AI turn resolves before model response|**High**|Plan asynchronously **while player is taking their turn**, then apply at safe lifecycle event; do not freeze game's main thread waiting for model.|
|Native extender incompatible with a new patch or another mod|**High**|Pin supported build; maintain compatibility matrix and opt-out; segregate native components.|
|Mod overrides conflict with campaign `scripting.lua`|**High**|Prefer additive TWASE loader or small, well-documented compatible patch; never overwrite third-party packs.|
|Fog-of-war cheat or nonexistent target selected|Medium|Visibility filter + deterministic reachable-target validator.|
|CLI throttling, cost/usage overhead and model latency|Medium|1 call/turn, compressed snapshots, event triggers, request budget, cached strategy and fallback.|
|Corrupted save, orphaned scripts or duplicate commands|**High**|Disposable backups, save ID checks, idempotency, watchdog, stop switch and native fallbacks.|
|External code copyright/license|Medium|MIT components reusable with notices; GPL code requires license compliance for redistribution; check Wingman license.|

**Go/no-go rule:** Do not invest significantly in battle LLM development until ordinary Attila campaign battle hooks and enemy unit order control are proven. Do not build complex strategy prompts until turn and enemy-movement control are proven.

\---

## 11\. First task to hand to the coding agent

> \*\*Task: Attila LLM Opponent — Feasibility Spike 0\*\*
>
> You are implementing a mod+local CLI orchestration system for \*\*Total War: ATTILA\*\*, including modded single-player campaigns. Do not switch games. Read this entire brief and all linked Attila-native sources before coding. Focus on the narrowest working proof. Start by inspecting TWASE, twdll, Consul Scriptum, Creative Assembly's Attila campaign Lua API and local mod pack/script structure. Produce a capability matrix distinguishing documented features from live-tested behavior. Then implement a minimal, safe campaign-only probe that: (1) runs in an ordinary Attila campaign without clobbering other mods, (2) logs the turn and state of one selected non-player faction including one army, and (3) attempts one explicitly approved legal non-player army movement \*\*on a disposable test save\*\*, with logging and verification. If engine access is not available in your environment, build the offline bridge/test harness and state exactly which in-game steps remain untested; \*\*do not fake a passing game integration test\*\*. Use no separately billed LLM APIs. Do not attempt recruitment, battles, raw Lua execution from model responses, memory editing or ambitious multi-faction automation until the minimal game-side probe is established. Commit small changes, add tests and a `docs/experiment-log.md` with findings and next recommended gate.

### Expected first deliverables

* Short `README.md` for building/installing/testing the Attila proof on Windows.
* Source-verified game interface / tool decision in `docs/feasibility-matrix.md`.
* `game\_mod` Lua probe or a proven equivalent native hook and a sample observation log.
* Local bridge protocol parser and offline tests.
* `docs/experiment-log.md` with exact installation, campaign/mod/version, passed and failed probes, and outstanding blockers.
* **One demonstrably working NPC action in a real game**, or an explicit honest blocker report if unavailable.

\---

## 12\. Final recommendations

1. **Use Attila-native tooling first:** TWASE for additive scripting/console if compatible; Consul Scriptum as debugging aid; twdll when official Lua cannot expose what we need.
2. **Treat full NPC control as an empirical question.** Movement is documented, but suppressing vanilla AI interference, lawful recruitment/construction and NPC turn timing are not solved by a README alone.
3. **Separate campaign and battle development.** Campaign observability+movement is the fastest path to something fun; normal battle integration is a tougher independent blocker.
4. **Reuse the existing work intelligently:** WH3-MCP's message protocol ideas, Wingman's turn orchestration ideas, Rome Battle AI's tactical architecture, and Attila AI mods as native behavioral baselines—not their incompatible runtime APIs.
5. **Use official CLI inference sparingly and keep the system reversible.** The final product should play like an intelligent opponent, not a cheating script, and must tolerate failure without ruining a campaign.

**Research confidence:** High that the linked projects and Attila's documented Lua primitives exist; **not yet verified** that all desired capabilities work for non-player factions in an arbitrary live modded campaign. That gap is precisely what the first coding sprint must resolve.

