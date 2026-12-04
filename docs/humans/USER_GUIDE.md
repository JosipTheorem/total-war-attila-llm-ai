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
- **Not showing over the game?** Run Attila in windowed/borderless mode — click **Borderless Attila** in the **Diplomacy Chat** tab (or turn on **Auto borderless fullscreen** in Settings).
- **Change hotkey:** Open **Settings / Advanced… → Overlay hotkey** (`F9`, `F10`, `F11`, `Ctrl+Shift+D`, `Ctrl+Shift+C`, `Alt+C`, or `Off`).

---

## Key Settings (*Settings / Advanced…*)

| Setting | What It Does | Recommended |
|---|---|---|
| **Default AI (Model & Thinking)** | Picks speed vs. smartness. Fast models + `low` thinking keep turns quick. | `low` for turns |
| **Strategic review** | Runs a deeper `high`-thinking big-picture plan every few turns in the background while *you* play. | `Every 3 turns` + Background ON |
| **Imperial mode** | Automatically scales huge empires (`hybrid` focuses AI on borders/wars while Attila handles peaceful interior provinces). | `auto` |
| **Speculative pre-plan & warm replan** | Pre-thinks AI turns while earlier factions move so you wait less. | `ON` |
| **Instant [policy] diplomacy** | Auto-handles simple free trade / non-aggression offers in `< 1 ms` without calling an AI model. | `ON` |
| **Lock native diplomacy** | Stops Attila's built-in AI from sending random treaties behind your LLM rival's back. | `ON` |
| **Allow empty mod list (Vanilla)** | Turn ON when launching Vanilla Attila or DLCs with no mods enabled. | Only for Vanilla |
| **Back up selected save** | Automatically saves up to 5 rolling backups before launching. | `ON` |

> [!NOTE]
> **Save & Reload Safe:** If you reload an earlier turn's save, each AI faction's memory automatically rewinds to match that turn.

---

## Uninstall

1. Close *Total War: ATTILA*.
2. Open **Settings / Advanced…** and click **Uninstall Bridge** (removes the mod bridge scripts and `state_writer.dll`).
   *(From source, you can also run `python state_writer/install.py --uninstall --install --discover-logs`. TWASE is kept in case other mods use it — delete `winmm.dll` and `TWASE\` from your Attila folder to remove TWASE too.)*
