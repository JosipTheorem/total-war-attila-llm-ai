# FAQ & Quick Fixes

### Do I need to pay for API keys?
**No.** The mod uses your existing **Antigravity (`agy`)**, **Codex (`codex`)**, or **Claude Code (`claude`)** login on your PC — completely free local models through **Ollama**, or a free **Player2** account (daily credits, no GPU needed).

### How do I use Player2 (free account, no GPU needed)?
1. Install the **Player2** app from player2.game, start it and sign in with your own Player2 account.
2. Pick the **Vanilla · Player2 (free account)** starter profile, or in **Settings / Advanced…** set **AI app** to `player2` and leave **Model** on `CLI default`.
- `CLI default` uses the model you chose in the Player2 app. Every model uses some of your daily Player2 credits (Joules): measured about 2–3 Joules per faction turn for small factions on the default model, ~5–13 on DeepSeek Flash, and ~10–12+ Joules/turn for large empires (e.g. Gondor/Rohan). A free account's daily credits last a few game turns with several AI factions.
- Turns can take 30-190 s per faction, and Player2's servers are sometimes busy; a faction whose call fails plays that turn with Attila's own AI.
- AI-to-AI diplomacy offers must be answered within about 35 s while Attila waits, so on Player2 they often fall back to the default answer.
- The Player2 app must be running and signed in while you play. **Check Preflight** shows whether it is, and your Joule balance.
- Each player uses their own Player2 account: nobody shares a key or a quota.

### How do I use local models (Ollama)?
1. Install **Ollama** from ollama.com, start it, and download a model, e.g. `ollama pull qwen3.5:9b`.
2. In **Settings / Advanced…** set **AI app** to `ollama` (click **Refresh models** if your models are not listed) and pick a model.
3. **Thinking `none`** is fastest (≈10 s per faction turn with a 9B model on an RTX 5070); `low`/`high` think first and can take minutes per turn.
- Bigger models play better but need more VRAM; models must fit your GPU to be reasonably fast.
- The Ollama app must be running while you play. **Check Preflight** tells you if it is not, or if a model is missing.
- **Ollama context** in Settings sets how much the model can read (32K recommended). The model stays loaded for the whole session so turns start instantly, and is freed from GPU memory when you stop.

### Why is TWASE needed?
TWASE (`rfuzzo/TWASE`) lets Attila load custom AI bridge scripts cleanly alongside any workshop mod without touching your game or mod `.pack` files. Make sure `TWASE\config.ini` has `auto_load_mods = true`.

### What if Windows flags a file?
Keep protection enabled. A reputation warning can occur with a new unsigned download. If antivirus reports a threat, stop and report the exact filename, detection name and version to the author. Compare the ZIP SHA-256 with the published value. A matching hash confirms the download matches the release. It does not establish safety.

The native helper runs in ATTILA and checks the engine version before enabling hooks. Source code is included in the separate source download.

### Turns feel slow — how do I make them faster?
- Watch **1–5 key neighbors** instead of dozens of factions.
- Use a fast model with **`low`** thinking (`gemini-4-hydrogen-low`, `gemini-helium-low`, or `gpt-6.1-terra`) for turn execution.
- Keep **Auto-answer simple offers** and **Plan strategy during my turn** **ON** in Settings.
- **Early planning (`PLAN_AHEAD = "early"`) is now on by default:** AI factions draft their turns in the background while you play and while earlier factions move, cutting End Turn wait times by roughly 15–37% (at the cost of ~10–39% more new input tokens).

### What happens when my AI plan reaches its usage limit?
Attila's own AI plays those factions until the limit resets. The launcher shows until when, and the LLM then takes over again by itself. In the one turn where the limit is reached, the faction may stand still.

### The `F9` overlay won't appear on top of Attila
Exclusive fullscreen hides desktop overlays:
1. Click **Borderless Attila** in the **Diplomacy Chat** tab (**Borderless Attila (for overlay)** in Settings is on by default).
2. Or set a different **Overlay hotkey** in Settings if `F9` is used by Steam/GeForce/OBS.

### ATTILA closes while loading a campaign
Open Steam and sign in before clicking Play. Wait until your library is available. If loading still fails, try the same save through Steam with its original mod list. If the campaign loads there, use Attach in the launcher. Report the game version, mod list and whether the crash occurs before the first turn.

### Launching Vanilla or a different mod gives a `used_mods.txt` warning
- For **Vanilla / DLC** with no mods: enable **Allow launch with no mods** in **Settings / Advanced…** (it is a safety check that otherwise stops *Play* when Attila's mod list is empty).
- For **any other mod** (Dawnless Days, Ancient Empires, etc.): launch Attila through Steam/mod manager first, then click **Start** in Simple mode, or use **Scan Running Game → Attach to Running Game** in Advanced.

### Where are technical / developer docs?
Architecture, modding internals, and testing docs live in the project repository under `docs/agents/`.
