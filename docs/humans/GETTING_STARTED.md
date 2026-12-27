# Getting Started

Give rival factions in **Total War: ATTILA** real AI brains — and talk directly with their rulers in-game using **`F9`**. Works with **MK 1212 AD**, **Vanilla**, **Dawnless Days (LotR)**, and selected custom campaigns. Compatibility varies.

---

## What You Need

1. **Windows 10 / 11** + **Steam copy of *Total War: ATTILA***
2. **One AI app already signed in on your PC:**
   - **Antigravity (`agy`)**, **Codex (`codex`)**, or **Claude Code (`claude`)**
   *(Uses your existing subscription — no API keys or Python install needed with the `.exe` release.)*
   - **or Ollama** with a downloaded model (free, runs on your own GPU — see the FAQ)
   - **or Player2**: the Player2 app from player2.game, signed in with a free account with daily credits (no GPU needed — see the FAQ)

*(TWASE `rfuzzo/TWASE` is bundled in the release and installed automatically when you click **Set up** (or **Fix / Install Bridge** in Advanced). If running from Python source without the release zip, install Python 3.11+ and extract `rfuzzo/TWASE` into your Attila folder with `auto_load_mods = true`.)*

---

## 3-Minute Setup

1. **Open the App:** Start Steam, sign in and wait for your library to load. Back up your campaign, unzip into a new dedicated folder and double-click **`ATTILA LLM AI.exe`**
   *(Running from source? Run `python -m campaign_data.launcher.web_app` — or `python -m campaign_data.launcher.app` for the classic Tk window.)*
2. **Set up once:** Close Attila if it is open, then click **Set up** (installs missing TWASE files and bridge scripts and enables auto_load_mods in TWASE/config.ini). In Advanced mode the same button is called **Fix / Install Bridge**.

---

## How to Play

### Simple mode (default)
1. Choose which AI plays, which factions it plays and how they behave.
2. Click the big button. If Attila is closed it opens your newest save. If your campaign is already open it joins it, on any mod.
3. Play. Press **F9** in the game to write to your rivals.

The AI plays the biggest factions near you (3 unless you change it). It keeps each one until it is destroyed, then the next biggest nearby takes its place at the start of your turn. They stay the same when you continue that campaign. **I choose…** lets you pick the exact factions yourself; those are not replaced. Each AI app picks a sensible fast default (newest mid-size model on medium thinking for cloud CLIs, no thinking for Ollama, or the model chosen in the Player2 app); change that in Advanced. **Refresh** checks everything again: the game, mods, saves, the connection and your AI apps.

### Advanced mode
Click **Advanced** at the top right for profiles, a model and personality per faction, prompts and all settings.

#### Option A — Launch from the App
1. Pick your **Save** at the top.
2. Leave **Play the biggest factions near me** on, or turn it off and build your own list of **1–5 rival factions**.
3. Click **Play (Launch Attila)**.

#### Option B — Attach to Any Open Campaign *(Any Mod)*
1. Start Attila normally (MK 1212 AD, Dawnless Days, Vanilla, etc.) and load your campaign.
2. In the launcher, click **Attach to Running Game**. The AI plays the biggest factions near you.
3. Want your own list? Turn off **Play the biggest factions near me**, click **Scan Running Game** and add factions before you attach.

> [!TIP]
> **Best experience:** Start with **1–5 neighboring rivals** rather than the whole map so turns stay fast.

---

**Next:** [User Guide](USER_GUIDE.md) · [FAQ](FAQ.md)

---

**Curious how it works?** Open [`HOW_IT_WORKS.html`](HOW_IT_WORKS.html) in your browser for an interactive map of the whole system — click any block to look under the hood, or step through one AI turn.
