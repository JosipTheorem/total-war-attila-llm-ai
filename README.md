# Total War: ATTILA LLM AI

This is a mod for Total War: Attila that lets LLMs play the campaign. No battles yet. Total War: Attila has many great and amazing mods, but the native AI sometimes ruins the immersion and acts passive or bland. This is an attempt to bring strategic depth to AI factions as well as add personality that can be fine-tuned to one's liking. The project is still not complete, and the LLM context might still not be designed in the best way to make it as smart and efficient as possible. That is why any help and contribution to this project is very welcome. I hope that you will find some fun in it, because that is what it was designed for.

Let AI models play rival factions in **Total War: ATTILA**. They plan their turns, move armies, build, recruit and make deals, and you can talk to their rulers in-game with **`F9`**.

Works with **Codex** (`codex`), **Claude Code** (`claude`) and **Antigravity** (`agy`) using your existing login, **Player2** (free account with daily credits), or free local models through **Ollama**.

<!-- Screenshot / GIF goes here, e.g.:
![Launcher and the F9 Diplomatic Court](docs/images/screenshot.png)
-->

> **Unofficial fan project.** Not affiliated with or endorsed by Creative Assembly or SEGA. *Total War* and *Total War: ATTILA* are trademarks of their respective owners. This project contains no game files.

---

## Features

- **AI that plays the campaign:** each AI faction reads the live map, remembers past turns, follows a personality and gives real orders: armies, sieges, buildings, recruitment, diplomacy.
- **In-game diplomacy (`F9`):** write to an AI ruler while you play and get an in-character reply.
- **5 built-in personalities (plus your own):** *Legend of Total War*, *Cunning Trickster*, *Iron Bastion*, *Grand Diplomat* and *Relentless Warlord* — use a mix, pick one for everyone, or edit and create your own prompts in plain English.
- **Your choice of AI:** use Codex, Claude Code, Antigravity, Player2, or free local models via Ollama — and in Advanced mode, assign different models and personalities per faction.
- **Always strong rivals:** in Simple mode, the AI plays the 3 biggest factions near you by default and brings in the next biggest when one is destroyed. You can also pick exact factions yourself.
- **Automatic campaign memory:** each campaign gets its own memory automatically (tracked via a hidden ID in your save), so switching between campaigns or reloading an earlier turn never mixes up memories.
- **Mods and vanilla:** works with vanilla ATTILA, MK 1212 AD, DLCs, Dawnless Days and other mods (start Attila with your mods and attach to the open campaign; compatibility varies by mod).
- **Before installing**, back up your campaign and any existing TWASE configuration. The bridge adds loose files and enables mod auto-loading. Keep the launcher in its own folder. See the [removal guide](docs/humans/USER_GUIDE.md#uninstall).

### What the AI controls (and what it doesn't)

| The LLM decides | Attila's own AI still handles |
|---|---|
| **Armies:** moving, attacking armies and settlements, stances, recruiting, sieges, raising, merging, transferring and disbanding units, appointing generals | Tax levels |
| **Cities:** constructing, repairing and dismantling buildings | Governors and province management |
| **Diplomacy:** war, peace, deals and treaties it proposes, and answers to offers from other factions | Edicts, research, agents (spies, champions, priests), character skills, family and politics |

During an LLM faction's turn, Attila's own AI still runs its normal phase for that faction, but its armies are frozen and its outgoing diplomacy is locked, so army movement and treaties are decided by the LLM only. The native phase can still spend some gold on its own management.

---

## Explore

- 🗺️ **[How it works — interactive map](docs/humans/HOW_IT_WORKS.html):** click any part of the system to look under the hood, or step through one AI turn. *(Download the file and open it in your browser; GitHub only shows HTML as source code.)*
- 📜 **[Real examples](docs/examples/README.txt):** the exact prompts the AI received and what it answered, from real campaigns: full turns step by step (Codex, Claude Code, Antigravity), diplomacy decisions and a strategic review.
- 📘 **Player guides:** [Getting Started](docs/humans/GETTING_STARTED.md) · [User Guide](docs/humans/USER_GUIDE.md) · [FAQ](docs/humans/FAQ.md)

---

## Requirements

- **Windows 10 or 11 (64-bit)**
- **Total War: ATTILA** on Steam (the only version tested so far; the GOG and Epic versions are untested)
- **One AI option:**
  - **Codex**, **Claude Code** or **Antigravity** installed and signed in, **or**
  - **Player2** desktop app installed and signed in (free account with daily credits), **or**
  - **Ollama** running with a downloaded model (free, runs on your own PC; a GPU is strongly recommended)
- Running from source instead of the release? You need **Python 3.11+** (no extra packages for the classic Tkinter UI; `pywebview` for the modern UI).

---

## Quick Start

1. **Download** the latest release zip and extract it into a new, dedicated folder.
2. **Start Steam**, sign in and wait for your library to load. **Launch** `ATTILA LLM AI.exe` (no Python needed).
3. **Set up once:** with Attila closed, click **Set up**. This connects the AI to the game and installs the TWASE script loader if you don't have it.
4. **Play:** pick your AI app, how many rivals you want (or click **I choose…**), and how they should behave, then click the big button. It opens your save, or attaches to the campaign you already have open.

The launcher starts in **Simple** mode. **Advanced** (top right) opens the full controls: custom faction rosters, search, a model and personality per faction, saved profiles, prompt editor, memory viewer and all tuning settings.

**Default settings (out of the box):**
- **Models & thinking:** Simple mode picks the newest mid-size model your AI app offers on **`low`** thinking (Ollama uses your middle-sized local model with thinking off; Player2 uses the Player2 app default).
- **Background planning:** AI factions draft their turns ahead of time — the first while **you** play, later ones while earlier factions play — and up to 4 small parallel **front agents** adjust army orders if the map changed when their turn arrives.
- **Rivals & personalities:** 3 biggest factions near you with a **Mixed** set of the 5 built-in personalities, and automatic per-campaign memory.
- **Large empires & strategy:** `auto` scaling (switches to `hybrid` at 12+ regions so the AI focuses on borders and crises while Attila handles calm interior provinces), plus a `low`-thinking strategic review every 3 turns in the background during your turn.

**Upgrading from a test build?** If the launcher finds an unfamiliar 32-bit bridge, choose Yes only if you recognize it as your previous ATTILA LLM AI installation. It will save the old file as `state_writer.dll.<id>.bak` next to Attila.exe. Choose No if unsure. Unrelated DLLs are left alone. To restore a backup, close the game, uninstall the new bridge, then rename your backup to `state_writer.dll` if that filename is free.

**Classic interface?** The modern launcher needs Microsoft Edge WebView2. If the launcher shows a compatibility message, keep the exact message for a bug report. The classic interface can still install the bridge.

---

## Safety & Privacy

- **Game hook:** the bridge includes a small native helper (`state_writer.dll`, built from the open source in `state_writer/native/`). It runs inside the game process to read diplomacy offers and trade checks, so **antivirus software may flag it**. It checks the exact game version before enabling anything and never connects to the internet.
- **Your data:** your chosen AI receives campaign summaries, memory, custom instructions and diplomacy messages. Cloud clients send these to their providers. For local inference, use a downloaded local model and a local Ollama server. Check `OLLAMA_HOST` before play. Avoid personal information in prompts and chat.
- **Single-player only:** made for single-player campaigns; not designed or tested for multiplayer.
- **AI provider terms:** you are responsible for following your AI provider's terms of use. Automatic AI turns use your own plan's quota or usage limits.

---

## Known Limitations

- **Player2 support is new.** Tested in-game for short vanilla runs (5 turns with 4 factions; 3 turns with 1 faction) and Dawnless Days. Player2's servers were sometimes busy (failed turns fall back to Attila's own AI), and every turn uses some of the player's daily credits.
- **Ollama support is newer.** Tested with real turn prompts and a short Dawnless Days in-game run (`qwen3.5:9b`, no thinking), but not yet in a long multi-turn campaign with early planning.
- **Partial control:** taxes, governors, edicts, research, agents and character skills stay with Attila's own AI (see [What the AI controls](#what-the-ai-controls-and-what-it-doesnt)).
- **Speed:** AI factions draft in the background (starting while you play) and run quick front checks when their turn arrives, so more factions still add time to End Turn — especially if you end your turn quickly. 1–5 factions are recommended for comfortable play (the hard limit is 100).
- **Windows and the Steam version only.** It has only been tested with the Steam version of the game. The GOG and Epic versions have not been tested yet and may be refused by the game-version safety check.

---

## Speed, Tokens & Quota (measured)

Measured in our own test campaigns (Dec 2026) on one Windows PC with the default settings (early planning on, `low` thinking). Some rows come from only a few turns. Your times will differ with the model, thinking level, map size, number of AI factions and your hardware.

**Turn times**

| Whole End Turn | Measured |
|---|---|
| Attila's own AI only, no LLM factions (vanilla) | ~32–45 s |
| 2 LLM factions, vanilla, `gemini-helium-low` | average ~45 s (6 turns) |
| 2 LLM factions, vanilla, `gpt-6.1-terra` low | average ~61–77 s, median ~55–56 s (14 and 20 turns) |
| 3 small LLM factions, vanilla, `gpt-6.1-terra` low | ~33–48 s (4 turns) |
| 4 LLM factions, vanilla, `gpt-6.1-terra` low | ~71–95 s (3 turns) |
| 2 LLM factions, Dawnless Days, `gemini-helium-low` | average ~33–38 s (two runs of 20 turns) |
| 2 LLM factions, MK 1212 AD, `gemini-helium-low` | average ~66–68 s (two runs of 10 turns) |
| 2 huge empires, late game (vanilla, turns 95–97), `claude-sonnet-5-6` low | 131 s, then ~81 s twice (3 turns) |

| Part of a turn | Measured |
|---|---|
| One LLM faction's own turn | ~5 s with `gemini-helium-low` · ~6–7.5 s with `gpt-6-luna` low · ~13 s with `gpt-6.1-terra` low |
| One faction's turn with a local Ollama model (`qwen3.5:9b`, no thinking, RTX 5070) | ~23–24 s (Dawnless Days, without early planning) |
| Strategic review (every 3 turns) | ~20–55 s, runs in the background during **your** turn |

Single End Turns can take much longer: an AI service sometimes hangs, and in our tests that added up to about 5 minutes. If you end your turn within about 30 seconds, you may also wait for the first faction to finish planning.

**How it works:** AI factions plan their turns in the background, the first one while **you** play (`draft_timing.py`). When a faction's turn comes, its buildings and diplomacy go out as planned, and up to 4 small parallel **front agents** (`front_checks.py`) correct army orders where the map changed. Gemini (agy) and a single Ollama faction keep one conversation for 3 turns (`rolling_session.py`); Codex, Claude and Player2 start fresh each turn.

**Tokens per LLM faction turn**

- **Planning the turn:** ~15k–16k new input tokens.
- **Front agents:** ~6k–11k more new input tokens per turn on average.
- **Early planning costs extra:** ~10–39% more new input tokens than planning at the faction's own turn.
- **Model calls:** typically 1 draft + 0–4 small parallel front checks + 0–1 follow-up per faction turn, plus one strategic review every 3 turns.

**Rough estimate:** 5 LLM factions × 10 game turns = 50 faction turns ≈ **1–1.5M tokens**, plus about 17 strategic reviews, whose tokens we did not measure.

**Quota in practice** (on the subscriptions used for testing; limits depend on your plan):

- Codex reached its 5-hour limit after roughly 70–220 faction turns, depending on the model and thinking level.
- Claude reached its 5-hour limit after about 20–35 faction turns with Opus/Sonnet, and much sooner in `council` mode.
- When a limit is hit, the turn falls back safely to Attila's own AI and the campaign continues.
- To stretch a quota: use fewer LLM factions, low thinking, **Re-plans per turn** 1–2, `auto`/`hybrid` instead of `council`, or free local models via Ollama.

---

## For Developers

- [AGENTS.md](AGENTS.md) · [Architecture](docs/agents/architecture.md) · [Live Testing Guide](docs/agents/HOW_TO_RUN_LIVE_TESTS.md) · [Experiment Log](docs/agents/experiment-log.md)

### Let an AI coding agent test, play and analyze by itself

The project is set up so an AI coding agent (Claude Code, Codex, …) can run the real game, play turns and check the results without anyone clicking:

1. **[AGENTS.md](AGENTS.md)** is read automatically by coding agents. It holds the project rules: stdlib-only runtime code, safety rules for live tests, and where things live.
2. **[docs/agents/HOW_TO_RUN_LIVE_TESTS.md](docs/agents/HOW_TO_RUN_LIVE_TESTS.md)** is the step-by-step guide the agent follows:
   - **Launch silently:** Attila starts in the background straight into a *disposable copy* of a save (`launch_continue`). No screen, mouse or screenshots are used; everything goes through the bridge files.
   - **Play:** `watch_turns` lets real AI models play the LLM factions, while `end_turn` ends the observer's turns and answers popups. Tests run in 5-turn blocks.
   - **Analyze:** after each block the agent reads the results: per-turn logs (prompts, model replies, accepted and rejected orders, game receipts, timings) and campaign snapshots from `state_reader` (regions, treasury, wars).
   - **Clean up:** close Attila and restore your `auto_save.save`, `Quick Save.save` and `used_mods.txt`, verified by checksum.
3. **[docs/agents/experiment-log.md](docs/agents/experiment-log.md)** is where the agent records what it actually measured. It never records invented results.

**Try it yourself (or let your agent do it):**

```powershell
# Offline tests (no game needed)
python -m unittest discover -s tests -v

# Live test: check the plan first, then play 5 real turns silently and collect the results
python campaign_data/live_test/run_live_test.py --world vanilla --fresh --turns 5 --dry-run
python campaign_data/live_test/run_live_test.py --world vanilla --fresh --turns 5
```

[`campaign_data/live_test/run_live_test.py`](campaign_data/live_test/run_live_test.py) has presets for vanilla, MK 1212 AD and Dawnless Days, and you can point it at your own save, factions and AI app (`--base-save`, `--player-faction`, `--factions`, `--agent`, `--model`, `--thinking`). It refuses to start while Attila is already open, and writes everything to `campaign_data/live_test/runs/<label>/`: per-turn logs, exact prompts and replies, timings, campaign snapshots and resume checkpoints.

### Project layout

```text
attila_llm_ai.py          App entry point (launcher, worker, chat, uninstall modes)
app_paths.py              Where files live in source vs. the bundled .exe
build_release.py          Builds the standalone .exe and release zip

campaign_data/launcher/   Desktop app: WebView2 UI (web_app.py, simple_mode.py, web/), Tkinter fallback (app.py),
                          profiles, per-campaign memory slots (campaign_slots.py), session worker, F9 overlay, uninstaller
ai_agent/
  faction_ai/             The AI brain: turn watcher, early drafting & front checks (plan_ahead, early_turn,
                          front_checks, change_filter, draft_timing), rolling sessions, compact prompt formatting,
                          briefing, planner, order checker, settle polling, unfinished-order tracking, memory, prompts/
  agy_agent/ codex_agent/ claude_agent/   Wrappers for the official AI apps
  ollama_agent/           Client for local models via Ollama
  player2_agent/          Client for the Player2 desktop app (player's own account)
  model_catalog.py        Finds which models and thinking levels each AI app offers
state_reader/             Lua script inside Attila that writes the campaign snapshot
state_writer/             Lua script + native DLL inside Attila that carry out orders; installer
game_controler/           Launching Attila and safely ending turns
tests/                    Offline tests (python -m unittest discover -s tests)
docs/humans/              Player guides and the interactive map
docs/examples/            Real prompts and model replies from a campaign
docs/agents/              Technical docs: architecture, live testing, experiment log
```

How these parts talk to each other is shown in the [interactive map](docs/humans/HOW_IT_WORKS.html).

```powershell
# Run from source (modern WebView2 UI if pywebview is installed, else classic Tkinter)
python attila_llm_ai.py

# Run classic Tkinter UI directly (stdlib only)
python -m campaign_data.launcher.app

# Run offline unit + Lua tests
python -m unittest discover -s tests -v

# Sync the Lua scripts and DLL into Attila after edits
python state_writer/install.py --install --with-state-reader
```

### Building the standalone `.exe`

```powershell
python build_release.py --version 0.3
```

This creates `release\ATTILA_LLM_AI_v0.3.zip` (the file to share) and the app folder `dist\ATTILA LLM AI\` (`ATTILA LLM AI.exe` + `Uninstall.exe`). PyInstaller bundles a private copy of Python, the standard library, `pywebview` (unless `--tk-only`), Tkinter, and TWASE (unless `--no-twase`), so players need no Python install. See `BUILD_COMMANDS.txt` for flags and one-time setup.

Limits of the bundled build:

- **Windows x64 only.** A Windows build doesn't run on Mac or Linux.
- **Python version is fixed.** The bundle contains the exact Python you built with. A newer Python means rebuilding.
- **Size:** ~30 MB zipped, because Python, the standard library, `pywebview` and Tcl/Tk are included.
- **Antivirus:** PyInstaller exes are sometimes flagged because malware uses the same packer. Code-signing the exe reduces that.
- **AI apps aren't bundled.** Users still need their own signed-in `agy`/`codex`/`claude`/`Player2` or a running Ollama. The app only finds and calls them.

---

## License

[MIT](LICENSE): free to use, modify and share, including in other projects, as long as the copyright notice stays included. Bundled third-party software keeps its own license (see `THIRD_PARTY_NOTICES.txt`).

---

## Credits

Built on **TWASE** ([`rfuzzo/TWASE`](https://github.com/rfuzzo/TWASE), MIT License) and *Total War: ATTILA*'s campaign Lua scripting system. See `THIRD_PARTY_NOTICES.txt`.

**Built with AI assistance:** AI coding assistants (**Codex**, **Antigravity** and **Claude**) were used for coding, planning and writing documentation in this project.
