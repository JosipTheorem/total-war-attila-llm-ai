# Total War: ATTILA LLM AI

Let LLMs (`agy`, `codex`, `claude`, or free local models via `ollama`) take over rival factions in **Total War: ATTILA** — and negotiate with their rulers in-game using **`F9`**.

---

## Features

- **Real Campaign AI:** Plans army movements, sieges, recruitment, construction, and diplomacy based on live map state, memory, and personality prompts.
- **In-Game Diplomacy Overlay (`F9`):** Chat directly with AI-controlled rulers while playing — without alt-tabbing out of Attila.
- **Works With Mods & Vanilla:** Includes an MK 1212 AD preset plus **Attach to Running Game** for Vanilla ATTILA, DLCs, Dawnless Days (LotR), and custom mods.
- **No Separate API Keys:** Uses your existing local **Antigravity (`agy`)**, **Codex (`codex`)**, or **Claude Code (`claude`)** login — or free models running on your own PC through **Ollama** — on pure Python 3.11+ stdlib + Tkinter.

---

## Quick Start

1. **Download & Unzip** the release (or run from source via `python -m campaign_data.launcher.app`).
2. **Launch:** Double-click **`ATTILA LLM AI.exe`** (no Python installation needed in the release build).
3. **Install Bridge:** With Attila closed, click **Fix / Install Bridge** once (auto-installs bundled **TWASE** + campaign bridge scripts).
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
