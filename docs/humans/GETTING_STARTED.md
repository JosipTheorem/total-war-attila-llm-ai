# Getting Started

Give rival factions in **Total War: ATTILA** real AI brains — and talk directly with their rulers in-game using **`F9`**. Works with **MK 1212 AD**, **Vanilla**, **Dawnless Days (LotR)**, and any other mod.

---

## What You Need

1. **Windows 10 / 11** + **Steam copy of *Total War: ATTILA***
2. **TWASE** ([download `rfuzzo/TWASE`](https://github.com/rfuzzo/TWASE)) — lets the game load this mod cleanly alongside other mods
3. **Python 3.11+** (standard Windows installer)
4. **One AI app already signed in on your PC:**
   - **Antigravity (`agy`)**, **Codex (`codex`)**, or **Claude Code (`claude`)**
   *(Uses your existing subscription — no API keys needed.)*

---

## 3-Minute Setup

1. **Install TWASE:** Extract `winmm.dll` and the `TWASE\` folder from TWASE into your *Total War: ATTILA* game folder (where `Attila.exe` is). Open `TWASE\config.ini` and make sure `auto_load_mods = true` is set.
2. **Open the Launcher:** Run:
   ```powershell
   python -m campaign_data.launcher.app
   ```
   *(Or double-click `campaign_data/launcher/launch.pyw`.)*
3. **Install the Bridge:** If prompted in the launcher, close Attila and click **Fix / Install Bridge** once.

---

## How to Play

### Option A — Launch from the App
1. Pick your **Save** at the top.
2. Pick **1–5 rival factions** you want the AI to control.
3. Click **Play (Launch Attila)**.

### Option B — Attach to Any Open Campaign *(Any Mod)*
1. Start Attila normally (MK 1212 AD, Dawnless Days, Vanilla, etc.) and load your campaign.
2. In the launcher, click **Scan Running Game**.
3. Pick **1–5 rival factions**, then click **Attach to Running Game**.

> [!TIP]
> **Best experience:** Start with **1–5 neighboring rivals** rather than the whole map so turns stay fast.

---

**Next:** [User Guide](USER_GUIDE.md) · [FAQ](FAQ.md)
