# FAQ & Quick Fixes

### Do I need to pay for API keys?
**No.** The mod uses your existing **Antigravity (`agy`)**, **Codex (`codex`)**, or **Claude Code (`claude`)** login on your PC.

### Why is TWASE needed?
TWASE (`rfuzzo/TWASE`) lets Attila load custom AI bridge scripts cleanly alongside any workshop mod without touching your game or mod `.pack` files. Make sure `TWASE\config.ini` has `auto_load_mods = true`.

### Windows Defender flagged `state_writer.dll` — is it safe?
Yes. `state_writer.dll` is built from open-source C++ code in `state_writer/native/state_writer.cpp`. It never connects to the internet and verifies your `empire.retail.dll` version before loading hooks so it won't crash incompatible builds.

### Turns feel slow — how do I make them faster?
- Watch **1–5 key neighbors** instead of dozens of factions.
- Use a fast model with **`low`** thinking (`gemini-3.8-flash-low` or `gpt-5.4-mini`) for turn execution.
- Keep **Auto-answer simple offers** and **Plan strategy during my turn** **ON** in Settings.
- **Pre-plan while others play** shortens waits but usually costs extra tokens (the draft rarely matches the final turn), so it is off by default.

### The `F9` overlay won't appear on top of Attila
Exclusive fullscreen hides desktop overlays:
1. Click **Borderless Attila** in the **Diplomacy Chat** tab (**Borderless Attila (for overlay)** in Settings is on by default).
2. Or set a different **Overlay hotkey** in Settings if `F9` is used by Steam/GeForce/OBS.

### Launching Vanilla or a different mod gives a `used_mods.txt` warning
- For **Vanilla / DLC** with no mods: enable **Allow launch with no mods** in **Settings / Advanced…** (it is a safety check that otherwise stops *Play* when Attila's mod list is empty).
- For **any other mod** (Dawnless Days, Ancient Empires, etc.): launch Attila through Steam/mod manager first, then use **Scan Running Game → Attach to Running Game**.

### Where are technical / developer docs?
Architecture, modding internals, and testing docs live in [`docs/agents/`](../agents/architecture.md).
