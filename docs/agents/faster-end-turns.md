# Faster End Turns: state and handover

Branch `experiment/faster-end-turns-ideas`, updated 27 December 2026. Read this first when you continue the work.
Raw results: the 25 and 26 December entries in [`experiment-log.md`](experiment-log.md). Longer local report (gitignored):
`docs/agents/reports/faster-end-turns.md`.

## Start here (26 December 2026)
Work up to `e27bfe5` is committed. **Not committed yet:** `draft_timing.py`, reading answers at once, the settle check for
wars and peace, and their tests and docs. `battle_bridge/` (untracked) belongs to another task of the user: do not
clean, stash or commit it.

State of the user's list (`plan.txt` on the desktop):

| Task | State |
|---|---|
| Best moment to start the draft | **Next task, for another agent.** A first version works (`draft_timing.py`), together with reading answers to letters at once: rounds 2-3 of `start_live1` took **81.7 and 81.0 s** |
| Fixed pauses, one-second polling | Done (`settle.py`, switch `SETTLE_CHECKS`): about 4 s less pause per End Turn, not visible in the total of one block. Polling is already fast during holds. Now also when the LLM declares war on or offers peace to another AI faction |
| Sending drafted buildings before the army check ends | Measured and **not built**: buildings are not what makes a packet slow (see below) |
| Combining small orders | Done and played: `count` for recruits, attacks after marches, orders that run after a move. No measurable time gain (`combined2`: 118 s, like `pa_fronts1`) |
| Fewer follow-up calls | Partly, through the line above. Open: `DEFAULT` stance plus `enter_settlement` in one step, no call for tiny refusals |
| Rolling sessions over 3-5 turns | Done for 3 turns (`rolling_session.py`, `ROLLING_SESSION_TURNS`), on by default. Turns 2-3 always list `build_options`, `repair_options` and `adjacent`: hiding unchanged ones cost about a third of the buildings of small factions |
| Shorter prompts | Done (`COMPACT_PROMPT_TEXT`). About 10 % fewer input tokens, no measurable time gain |
| Fewer Lua file checks in AI turns | Done: about 1,400 reads per End Turn less. A cleanup, no measurable time gain |
| More automatic refusals of offers | Open; the gain was not measured |
| Letters answered later | Rejected by the user |
| Clean up files of the Codex fallback | Open, small. Same code as the hang fix below: `CodexSession.ask()` |

Best moment to start the draft, what the next agent should know:
- Today the first LLM faction drafts from the start of the player's turn. A later one drafts while the LLM faction before it
  plays, or from the End Turn click when that would be too late. The user accepted the End Turn click for West "for now".
- Known gap (`watch_turns._draft_from_snapshot`): a manual battle or a loaded save during the player's turn cancels the first
  faction's draft, and the snapshot at the End Turn click skips that faction. It then plans at its own turn: correct, but slow.
- Not played: three or more LLM factions, and a loaded save while a faction drafts.

What was learned on 26 December:
- **The first packet after the army check sometimes takes about 1 s instead of 0.05 s. The cause is unknown.** It is not the
  buildings (packets with marches only are slow more often), not an idle game (0.03 s after 5.6 s of rest) and not the
  content (the same orders took 0.06 s in a replay). Worth at most about 1 s per LLM turn.
- **An `attack` halts every army marching in the same packet.** Attacks therefore go last, in their own packet
  (`executor.build_state_writer_batches`). Keep that order when you bundle orders or remove pauses.
- **Do not repeat a march in code.** A new order after arrival can give an army free movement.
- **Orders that run after a move or attack** (`split_later_orders` in `executor.py`, `later_orders` in the audit): recruits,
  `MUSTER`, `SET_CAMP`, `AMBUSH`, `RAIDING`. They are checked against the fresh map first, so any new "is the game done?"
  check must come before them.
- **Codex can hang:** twice a front agent gave no answer for 300 s. Its limit is now 60 s (`FRONT_AGENT_TIMEOUT_S`) and the
  replacement call starts a new conversation. Why Codex hangs is unknown; the error text now names the last event.
- **Front agents are skipped when a new letter arrived:** 5 of 9 drafted turns in `compact_terra1`, 3 of 7 in `combined1`,
  3 of 3 in `combined2`. The drafting session then checks everything.
- **Look for a GPU miner before you compare times.** Kryptex was running during both blocks of 26 December with
  `gpt-6.1-terra`; Attila then needed 40 s instead of 23 s until East Rome's turn. Check `nvidia-smi`.
- **Night test of 27 December, `early` against `a84fa15`:** 15-37 % less mean time per End Turn over eight long pairs (Terra and Helium), with about the
  same number of cities once the bugs found that night were fixed. Few runs, large spread: see parts 1-4 in the log.

## Goal and rules from the user
- Much shorter End Turns, without taking any ability away from the LLMs.
- LLM rulers talk **live**. No letters that wait for the next turn.
- Not everybody plans from the End Turn click: the first LLM faction drafts during the player's turn, each next one while
  the LLM faction before it plays.
- The draft is the full plan with the whole briefing. At its own turn a faction only corrects **army** orders.
- **On hold:** letting the drafting session answer only the letter while the front agents check the armies. The user does
  not want this built or switched on yet.
- Tests: `gpt-6.1-terra` low; if the Codex quota is low, a cheap Claude model on low. Few calls, no parallel batches.
  Live blocks of 2-3 End Turns when that is enough: the user finds five too long.

## Result so far
Vanilla, turns 95-99, West (WRE) and East Rome (ERE), Sonnet 5.6 low, one block of 5 End Turns each:

| Run | What is new | End Turn, mean | ERE / WRE hold, rounds 2-5 |
|---|---|---|---|
| `pa_shadow2` | normal play | 169.8 s | - |
| `pa_early1` | early drafts | 117.7 s | 43.6 / 25.4 s |
| `pa_start1`, `pa_start2` | army check starts in Attila's own start phase | 122.8, 127.5 s | 30.2 / 48.3, 37.1 / 39.5 s |
| `pa_fronts1` | small agents do that check, one per front | **113.3 s** | **24.8** / 42.5 s |

| `start_live1` (3 End Turns) | drafts start in time, answers to letters read at once | rounds 2-3: **81.4 s** (`pa_fronts1` rounds 2-5: 108.1 s) | 20.3 / 20.2 s |

Before `start_live1` WRE waited about 22 s per turn for its own draft. Now 4.2 and 0 s.

## How mode `early` works
1. **Draft** (`watch_turns.py`, `run_turn.py`): full briefing, all orders. Nothing reaches the game. Answers to its letters are
   read at once and can still change every order (`_read_answers`).
2. **Turn start:** Python drops drafted orders that became impossible (`two_part_turn.py`) and compares the maps
   (`change_filter.py`).
3. **Check** (`run_turn.check_fronts`, `front_checks.py`): armies are grouped into fronts. A front with news gets a small
   agent (at most 4, all at once), which sees that front, the ruler's plan and its drafted orders. No news, no agent.
4. **Orders are sent.** Buildings and diplomacy go out as drafted. If something changed again while the check ran, the
   drafting session gets one short extra question.
5. **Follow-up** ("call 2", `run_turn.front_followup`): after a battle, a refused order, a stuck or new army or a new enemy, the
   agents of the fronts concerned decide what to do next, and also those where an army can still move.
6. If agents fail, the drafting session does the step. It also does the check when a new letter arrived, so that rulers can
   answer each other at once. That was 5 of 9 checks in `pa_fronts1` and cost ERE 13 s of waiting on turn 96.

## Switches (`ai_agent/faction_ai/config.py`)
| Switch | Default | Meaning |
|---|---|---|
| `PLAN_AHEAD` | `"early"` | `"early"` is the user's design, default since 27 December 2026. `"next"`, `"click"`, `"economy"` are older experiments |
| `EARLY_ARMY_CHECK` | `True` | check during Attila's start phase (only in `early`) |
| `FRONT_AGENTS` | `True` | small agents do that check |
| `FRONT_AGENT_TIMEOUT_S` | `60.0` | longest wait for one small agent; recorded answers took 2-18 s |
| `FRONT_FOLLOWUPS` | `True` | small agents answer the follow-up steps |
| `PLAN_AHEAD_SHORT_CHANGES` | `False` | shorter change list; saved no time |
| `STRATEGIC_THINKING` | `"high"` | the test runs used `low`; scored like medium on 4 prompts |

## Not proven
- Fixes from the code review below: only what the blocks of 26 December happened to touch was played.
- Holding back later orders when a city was not entered: unit test only, it did not come up in the game.
- The 60 s limit and the Codex replacement call: tried with one real call outside the game, not in a real hang.
- One block per mode, so differences of a few seconds or attacks can be chance.
- Plan quality of `early` and of the front agents was never blind-scored.
- Only two LLM factions, Claude and vanilla. Not tested: one or 3+ factions, other LLM clients, MK 1212, very short player turns.
- Attila crash at `Empire.Retail.dll+0x90df62` (first seen in mode `next`): some recorded orders of turn 96 bring it back
  every time in a replay. See "crash that can be repeated" in the experiment log. Which order does it is not known.
- Unit tests: 655 were run for the short prompt (known failures only: `lupa` missing, real game root, F9 window). After the
  order changes six test files were run (247 OK), not the whole suite.

## Next steps, in this order
1. **Done on 26 December 2026** (`draft_timing.py`; starts are the End Turn click or an earlier LLM faction's turn, not any faction's turn). **Best moment to start each draft.** The faction order was the same in every recorded round (ERE 16th, WRE 17th of 35), a
   draft takes 36-58 s. Start the draft as late as possible but in time. For WRE that is before ERE's turn. The older map is
   acceptable because the front agents correct it. Estimate: up to about 20 s per End Turn.
2. **One live block** for step 1 and the review fixes together, compared with `pa_fronts1`. Then a blind score of
   the plans against normal play.
3. **Fixed pauses (done on 26 December 2026).** Before, per End Turn in today's runs: 5.2-5.8 s settle wait after orders, 5-7 s sending, 2.3-2.9 s waiting for
   the writer, 0.7-1.4 s siege wait. Replace waits by "is the game done?" checks. Reading too early shows wrong positions.
4. **Shorter writing (built on 26 December 2026, played live in `compact_terra1`):** `"count": 3` for equal recruits. Measured: 26 % less text, about 3 s per draft.
5. **On hold, the user does not want it yet.** Letters without the slow check: the drafting session answers only the letter while the front agents check the armies at
   the same time. Handing the letter to the agents alone was tried and withdrawn: the ruler then saw it too late.
6. **Same army, new general:** a replaced general gets a new `cqi`; `force_cqi` stays. Python could move the drafted order over.

## Independent code review (25 December 2026)
A reviewer without knowledge of this work read the whole change. Default mode (`off`): no change to played turns found. In the
recorded runs of today none of the bugs had happened. Fixed and checked with stand-in sessions, not in the game:
- the same building or deal drafted twice was dropped completely; one odd field in a model reply could stop the turn
- a second letter to the same LLM court was not live; a letter could stay unanswered when front agents did the check
- AI processes stayed open after some errors or a stop; a leftover draft blocked the next one
- an agent could cancel another front's orders; a replacement agent did not know its front; no check without any army
- an impossible staging or rally goal was not reported; old offers survived loading another save
- `--shadow` was ignored with `early` and `economy` (now refused); one new line would have broken old unit tests

Left as they are, small: the audit logs a `model_request` also when agents answered; `PLAN_AHEAD_FACTIONS = 2` drafts two factions
ahead, so with 3+ LLM factions the third draft is older (belongs to step 1 above); some duplicated code between the
`economy` and `early` modes, which disappears if the older modes are deleted (the user has not decided that).

## Opinion on the collected ideas (`plan.txt`), checked against today's runs
| Idea | View |
|---|---|
| Best place to start the draft | Built. It removed the bottleneck |
| Pauses and polling | Do it second. Independent of the LLM. Whether Attila takes timers under 1 s is unknown: test that first, it is cheap |
| Combined orders | Built. Estimated gain only 4-5 s per End Turn; the main benefit is that marches are no longer cut short |
| Fewer follow-up calls | Weaker than described: only 3 of 45 follow-ups today came back empty, the text says 21-50 %. Good parts: `DEFAULT` stance plus `enter_settlement` in one step, no call for tiny refusals |
| Rolling sessions over 3-5 turns | Later. Saves tokens more than waiting time now, because reading happens in the draft. Risk of old facts |
| Smaller prompts | Partly. Shorter output helps; drafts are 74 % thinking, so a smaller prompt gives less time than hoped. Built as `COMPACT_PROMPT_TEXT`: about 10 % fewer tokens, no measurable time gain (see the experiment log) |
| Fewer Lua file checks in AI turns | Built. No measurable time gain |
| Letters answered later | **No.** The user rejected it |
| More automatic refusals of AI offers | Only if the LLM sets the rules itself |

## Tools
- Live block, as in `pa_fronts1`. Follow `HOW_TO_RUN_LIVE_TESTS.md`; copy the save into Attila's `save_games` first and remove
  the copy afterwards. `video/` is local and gitignored.
  ```
  python campaign_data/live_test/run_live_test.py --world vanilla --label <label> --turns 5 --target-turn 200 --fresh
    --base-save autosave_after_turn_096.save --agent claude --model claude-sonnet-5-6 --thinking low --strategic-thinking low
    --plan-ahead early --player-seconds 60 --used-mods empty
    --factions att_fact_western_roman_empire,att_fact_eastern_roman_empire
    --memory-from <repo>/video/wre_opus_ere_sonnet_100t/memory
  ```
  (one line; the save is `video/wre_opus_ere_sonnet_100t/checkpoints/autosave_after_turn_096.save`)
- Offline, on recorded turns: `replay_fronts.py` (check), `replay_followups.py` (follow-up); both have `--dry` without LLM calls.
- Older comparisons: `replay_models.py` (blind judge), `replay_army_checks.py`, `replay_two_part.py`, `replay_helpers.py`,
  `replay_strategist.py`, `compare_drafts.py`.
