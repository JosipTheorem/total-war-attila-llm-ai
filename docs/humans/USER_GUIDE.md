# User Guide

Quick tour of the launcher, in-game **`F9` Diplomacy Overlay**, and key settings.

---

## The 4 Tabs

- **Play:** Pick a save (or **Scan Running Game**), add **1–5 rival factions**, customize their AI/personality, and hit **Play** or **Attach**.
- **Prompts:** Edit how any faction behaves, or write your own custom personalities.
- **Campaign Feed:** Live log of what AI rulers decided each turn (armies, buildings, war, diplomacy).
- **Diplomacy Chat:** Message any AI ruler directly — send peace offers, alliances, trade requests, threats, or roleplay.

---

## In-Game Diplomacy Overlay (`F9`)

Talk to AI rulers without alt-tabbing out of the game:

- Press **`F9`** anytime during a campaign to pop open the **Diplomatic Court** overlay on top of Attila.
- Press **`F9`**, **`Escape`**, or **`×`** to close it and jump straight back into Attila.
- **Not showing over the game?** Run Attila in windowed/borderless mode — click **Borderless Attila** in the **Diplomacy Chat** tab (**Borderless Attila (for overlay)** in Settings does this automatically and is on by default).
- **Change hotkey:** Open **Settings / Advanced… → Overlay hotkey** (`F9`, `F10`, `F11`, `Ctrl+Shift+D`, `Ctrl+Shift+C`, `Alt+C`, or `Off`).

---

## Key Settings (*Settings / Advanced…*)

Hover any **ⓘ** in Settings for a one-line explanation. The defaults are good for most campaigns.

| Setting | What It Does | Default |
|---|---|---|
| **Default AI for factions** (AI app, Model, Thinking) | Speed vs. smartness. Fast models + `low` thinking keep turns quick. `ollama` runs free local models (pick an installed model; thinking `none` is fastest). | `agy` · `gemini-4-hydrogen-low` · `low` |
| **Ollama context** | Ollama only: how many tokens the local model reads at once (fixed, so the model is not reloaded between turns). 32K fits every measured turn prompt; 64K/128K need more VRAM. | 32K |
| **Strategic plan** + **Plan strategy during my turn** | A deeper big-picture plan every few turns, computed while *you* play. | `Every 3 turns` · ON |
| **Large empires** | `auto`: one AI runs everything, from 12 regions it switches to `hybrid` (AI runs border/crisis provinces, Attila the calm interior). `council` runs an Emperor + governors and uses **many** more tokens — only when picked explicitly. | `auto` |
| **Turn planning** | `current`: each faction plans live on its own turn. `building_shortlist`: fewer building options in the prompt. `split_turn`: the next faction prepares a short draft while another plays. | `current` |
| **Pre-plan while others play** | Fully pre-plans the next faction's turn. Shorter waits, but usually extra tokens. | OFF |
| **Auto-answer simple offers** | Free trade / non-aggression / access offers answered by rules, without calling the AI. | ON |
| **LLM decides diplomacy** | Stops Attila's built-in AI from sending treaties for LLM factions. | ON |
| **Allow launch with no mods** | Safety check for *Play*: ON for Vanilla Attila / DLC starter profiles; OFF for mod presets. | ON (Vanilla) / OFF (mods) |
| **Back up the save first** | Up to 5 rolling backups before launching. | ON |
| **Borderless Attila (for overlay)** | Lets the `F9` overlay appear over the game. | ON |
| **Memory & chat limits…** | How much each faction remembers (turn history, milestones, lessons, notes, battles) and how much chat goes into prompts. Higher = more tokens. | 10 · 15 · 8 · 8 · 8 · 8 rounds · 2 turns |

> [!NOTE]
> **Save & Reload Safe:** If you reload an earlier turn's save, each AI faction's memory automatically rewinds to match that turn.

---

## Uninstall

1. Close *Total War: ATTILA* and *ATTILA LLM AI*.
2. Double-click **`Uninstall.exe`** in your `ATTILA LLM AI` folder and click **Uninstall**, then **Finish**.
   It removes everything ATTILA LLM AI added:
   - the bridge scripts (`data\campaigns\<campaign>\mods\state_writer` / `state_reader`) and `state_writer.dll` from every Attila folder your profiles point to,
   - TWASE (`winmm.dll` + `TWASE\`) **only if ATTILA LLM AI installed it** — a TWASE you installed yourself for other mods is left alone,
   - all app data in `%LOCALAPPDATA%\ATTILA LLM AI`,
   - the `ATTILA LLM AI` program folder itself (deleted a few seconds after you click **Finish**).

   Tick **Keep my faction profiles, custom prompts and AI campaign memory** if you plan to reinstall later. Your Attila saves are never touched.
   *(Settings / Advanced… → Uninstall Bridge inside the app only removes the bridge files from Attila.)*
