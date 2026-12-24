# User Guide

Quick tour of the launcher, in-game **`F9` Diplomacy Overlay**, and key settings.

---

## The 4 Tabs

- **Simple / Advanced** (top right): Simple has three choices and one button. The rest of this guide describes Advanced.
- **Play:** Pick a save (or open your campaign yourself) and hit **Play** or **Attach**. **Play the biggest factions near me** is on by default: the AI plays that many of the biggest factions around you, and the next biggest replaces a destroyed one. They all use the profile's main AI. Turn it off to build your own list with a personality and AI per faction. Profiles saved by older versions keep their list.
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
| **Construction** | `llm`: the AI chooses buildings, repairs and demolitions. `native`: Attila's own AI keeps building in the LLM factions' cities; the LLM skips construction and runs armies, recruitment, wars and diplomacy (smaller prompts). Works with every Large empires mode. | `llm` |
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
2. Open **Uninstall.exe**. Select **Keep my faction profiles, custom prompts and AI campaign memory** before confirming if you want to keep those files. Custom data folders are left untouched. If you only want to remove the bridge while keeping TWASE, use **Settings / Advanced / Uninstall Bridge** in the launcher instead.
3. Click **Uninstall**, confirm, then click **Finish**.
   The uninstaller removes recognized bridge files and unchanged TWASE files it recorded during installation. It restores a previous auto-load setting if the configuration has stayed unchanged. Earlier installations without file records may leave TWASE behind. Check whether other mods rely on it before removing anything else.
4. After closing the uninstaller, delete the extracted program folder if it contains only this app. Keep any unrelated files. The uninstaller leaves saves alone.
