# Total War: ATTILA Smart AI

Let local LLMs (`agy`, `codex`, `claude`) take over rival factions in **Total War: ATTILA** — and negotiate with their rulers in-game using **`F9`**.

---

## Features

- **Real Campaign AI:** Plans army movements, sieges, recruitment, construction, and diplomacy based on live map state, memory, and personality prompts.
- **In-Game Diplomacy Overlay (`F9`):** Chat directly with AI-controlled rulers while playing — without alt-tabbing out of Attila.
- **Works With Mods & Vanilla:** Includes an MK 1212 AD preset plus **Attach to Running Game** for Vanilla ATTILA, DLCs, Dawnless Days (LotR), and custom mods.
- **No Separate API Keys:** Uses your existing local **Antigravity (`agy`)**, **Codex (`codex`)**, or **Claude Code (`claude`)** login, running on pure Python 3.11+ stdlib + Tkinter.

---

## Quick Start

1. **Install TWASE:** Extract `winmm.dll` and `TWASE\` from [`rfuzzo/TWASE`](https://github.com/rfuzzo/TWASE) into your *Total War: ATTILA* folder and set `auto_load_mods = true` in `TWASE\config.ini`.
2. **Open the Launcher:**
   ```powershell
   python -m campaign_data.launcher.app
   ```
   *(Or double-click `campaign_data/launcher/launch.pyw`.)*
3. **Install the Bridge:** Close Attila and click **Fix / Install Bridge** once inside the launcher.
4. **Play:** Pick **1–5 rival factions** and click **Play (Launch Attila)** or **Attach to Running Game**.

---

## Documentation

- **For Players:** [Getting Started](docs/humans/GETTING_STARTED.md) · [User Guide](docs/humans/USER_GUIDE.md) · [FAQ](docs/humans/FAQ.md)
- **For Developers & Agents:** [AGENTS.md](AGENTS.md) · [Architecture](docs/agents/architecture.md) · [Live Testing Guide](docs/agents/HOW_TO_RUN_LIVE_TESTS.md) · [Experiment Log](docs/agents/experiment-log.md)

### Developer Quick Commands

```powershell
# Run offline unit + Lupa Lua tests (337 tests)
python -m unittest discover -s tests -v

# Sync state_writer + state_reader Lua scripts and DLL after edits
python state_writer/install.py --install --with-state-reader
```

---

## Credits

Built on **TWASE** ([`rfuzzo/TWASE`](https://github.com/rfuzzo/TWASE), MIT License) and *Total War: ATTILA*'s campaign Lua scripting system.
