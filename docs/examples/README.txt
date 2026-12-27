REAL EXAMPLES: WHAT THE AI SEES AND WHAT IT ANSWERS
====================================================

These are real model inputs and outputs from actual Total War: ATTILA
campaigns (MK 1212 AD), recorded by the launcher's logs during play.

SNAPSHOT IN TIME: These examples were recorded in late Nov / early Dec 2026.
Current builds use compact prompt formatting, early background drafting with
parallel front agents, 3-turn rolling sessions, and skip deal-only follow-up
calls, so live prompts and step counts differ from these historical recordings.

TURNS (campaign of 2 Dec 2026, three AI factions, each on a different AI app):

  01_england_codex_turn2_three_steps   England  · codex  (gpt-6.1-terra, medium)  · 3 steps
  02_hungary_claude_turn6              Hungary  · claude (sonnet, medium)          · 2 steps
  03_portugal_agy_turn4                Portugal · agy    (gemini-4-hydrogen-low)   · 2 steps

DIPLOMACY AND STRATEGY (campaign of 28 Nov 2026):

  04_diplomacy_flanders_offers         Three offers to Flanders and the model's decisions
                                       (declined, declined, accepted for 1000 gold), plus
                                       offers answered by rules without any AI call
  05_strategic_review_flanders_turn42  The big-picture review every 3 turns: the prompt and
                                       the plan (army roles, diplomacy, economy) that followed


HOW TO READ ONE TURN
--------------------
Open the files in number order:

  0_ABOUT_THIS_TURN.txt         who played, which model, how long the turn was held
  1_step1_INPUT_prompt.txt      the exact prompt the model received: personality,
                                memory, the faction's view of the map, rules and the
                                answer format
  2_step1_OUTPUT_model_reply.txt   the model's answer: a short plan plus JSON orders
  3_step1_CHECKED_and_RESULTS.txt  which orders passed the order checker, what Attila
                                reported back, and whether a follow-up step is needed

If something worth a second look happened (a deal was declined, a new army was
raised, an attack was launched...), the model gets a short follow-up in the same
conversation: step 2 (files 4-6) and sometimes step 3 (files 7-9). Notice how much
smaller the follow-up prompts are: they only contain what changed.


WHAT WAS CHANGED FOR THIS FOLDER
--------------------------------
- Prompts are verbatim.
- Model replies are the JSON the model returned, pretty-printed for reading.
- Diplomacy decisions show "accept" and "reason" exactly as the model answered (the
  optional memory_note the model may add is not in that log).
- The strategic plan is shown as stored in the faction's memory; the launcher only adds
  "turn", "trigger" and "next_review_turn".
- Game reports ("receipts") are summarised to one line per game action, because
  the raw ones are very long. Accepted and rejected orders are shown in full.
- Nothing else was changed, trimmed or added.

The faction keys (mk_fact_england, ...) and region keys (att_reg_...) are the game's
own internal names. "cqi" numbers are the game's IDs for armies and characters.

How the whole system fits together: ../humans/HOW_IT_WORKS.html
