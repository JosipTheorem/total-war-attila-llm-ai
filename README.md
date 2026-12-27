# Total War: ATTILA LLM AI

This is a mod for Total War: Attila that lets LLMs play the campaign. No battles yet. Total War: Attila has many great and amazing mods, but the native AI sometimes ruins the immersion and acts passive or bland. This is an attempt to bring strategic depth to AI factions as well as add personality that can be fine-tuned to one's liking. The project is still not complete, and the LLM context might still not be designed in the best way to make it as smart and efficient as possible. That is why any help and contribution to this project is very welcome. I hope that you will find some fun in it, because that is what it was designed for.

Let AI models play rival factions in **Total War: ATTILA**. They plan their turns, move armies, build, recruit and make deals, and you can talk to their rulers in-game with **`F9`**.

Works with Codex (`codex`), Claude Code (`claude`) and Antigravity (`agy`) using your existing login, or with free local models through **Ollama**, or cloud models through the **Player2** app (free account with daily credits).

<!-- Screenshot / GIF goes here, e.g.:
![Launcher and the F9 Diplomatic Court](docs/images/screenshot.png)
-->

> **Unofficial fan project.** Not affiliated with or endorsed by Creative Assembly or SEGA. *Total War* and *Total War: ATTILA* are trademarks of their respective owners. This project contains no game files.

---

## Features

- **AI that plays the campaign:** each AI faction reads the live map, remembers past turns, follows a personality and gives real orders: armies, sieges, buildings, recruitment, diplomacy.
- **In-game diplomacy (`F9`):** write to an AI ruler while you play and get an in-character reply.
- **Your choice of AI per faction:** cloud models through the official apps you already use, or free local models via Ollama.
- **Always strong rivals:** by default the AI plays the 3 biggest factions near you. When one is destroyed, the next biggest takes its place. You can also pick the factions yourself.
- **Ready-made starter profiles:** vanilla ATTILA, one profile per AI app: agy, Codex, Claude, Ollama and Player2. Save your own profiles with any factions and models.
- **Mods and vanilla:** works with vanilla ATTILA, MK 1212 AD, DLCs, Dawnless Days and other mods (try **Attach to Running Game** for custom campaigns, compatibility varies).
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
  - **Ollama** running with a downloaded model (free, runs on your own PC; a GPU is strongly recommended)
- Running from source instead of the release? You need **Python 3.11+** (no extra packages).

---

## Quick Start

1. **Download** the latest release zip and extract it into a new, dedicated folder.
2. **Start Steam**, sign in and wait for your library to load. **Launch** `ATTILA LLM AI.exe` (no Python needed).
3. **Set up once:** with Attila closed, click **Set up**. This connects the AI to the game and installs the TWASE script loader if you don't have it.
4. **Play:** choose which AI plays and how many rivals you want, then click the big button. It opens your save, or joins the campaign you already have open.

The launcher starts in **Simple** mode. **Advanced** (top right) shows every setting: profiles, a model and personality per faction, prompts and more.

**Upgrading from a test build?** If the launcher finds an unfamiliar 32-bit bridge, choose Yes only if you recognize it as your previous ATTILA LLM AI installation. It will save the old file as `state_writer.dll.<id>.bak` next to Attila.exe. Choose No if unsure. Unrelated DLLs are left alone. To restore a backup, close the game, uninstall the new bridge, then rename your backup to `state_writer.dll` if that filename is free.

**Classic interface?** The modern launcher needs Microsoft Edge WebView2. If the launcher shows a compatibility message, keep the exact message for a bug report. The classic interface can still install the bridge.

---

## Safety & Privacy

- **Game hook:** the bridge includes a small native helper (`state_writer.dll`, built from the open source in `state_writer/native/`). It runs inside the game process to read diplomacy offers and trade checks, so **antivirus software may flag it**. It checks the exact game version before enabling anything and never connects to the internet.
- **Your data:** your chosen AI receives campaign summaries, memory, custom instructions and diplomacy messages. Cloud clients send these to their providers. For local inference, use a downloaded local model and a local Ollama server. Check OLLAMA_HOST before play. Avoid personal information in prompts and chat.
- **Single-player only:** made for single-player campaigns; not designed or tested for multiplayer.
- **AI provider terms:** you are responsible for following your AI provider's terms of use. Automatic AI turns use your own plan's quota or usage limits.

---

## Known Limitations

- **Player2 support is new.** Tested in game for short Vanilla runs (5 turns with 4 factions; 3 turns with 1 faction). Player2's servers were sometimes busy (failed turns fall back to Attila's own AI), and every turn uses some of the player's daily Joules.
- **Ollama support is new.** It has been tested with real turn prompts outside the game, but not yet in a full in-game campaign.
- **Partial control:** taxes, governors, edicts, research, agents and character skills stay with Attila's own AI (see [What the AI controls](#what-the-ai-controls-and-what-it-doesnt)).
- **Speed:** every AI faction thinks during the AI turns, so more factions means longer waits. 1–5 factions are recommended for comfortable play (the hard limit is 100).
- **Windows and the Steam version only.** It has only been tested with the Steam version of the game. The GOG and Epic versions have not been tested yet and may be refused by the game-version safety check.

---

## Speed, Tokens & Quota (measured)

Measured in real test campaigns (Dec 2026) on one Windows PC with **early planning (`PLAN_AHEAD = "early"`, on by default)**. Your numbers will differ with the model, thinking level, map size, number of AI factions and your hardware.

**Turn times**

| | Typical (measured) |
|---|---|
| End Turn with Attila's own AI only (no LLM factions, vanilla) | ~32–45 s |
| End Turn with 2 LLM factions (vanilla, `early` mode: `gemini-helium-low` / `gpt-6-luna` low · `gpt-6.1-terra` low) | ~30–43 s · median ~55–56 s *(was ~82–87 s)* |
| End Turn with 2 LLM factions (Dawnless Days · MK 1212 AD, `gemini-helium-low`, `early` mode) | median ~35 s · ~66–68 s |
| End Turn with 4 LLM factions (vanilla, `gpt-6.1-terra` low, `early` mode) | ~71–95 s, mean ~83 s *(was ~130–145 s)* |
| Late-game End Turn with 2 huge empires (~70 regions, vanilla T95–99, `claude-sonnet-5-6` low, `early` mode) | ~81 s *(was ~170 s)* |
| One LLM faction's hold time in `early` mode (`gemini-helium-low` · `gpt-6-luna` low · `gpt-6.1-terra` low, 4 factions) | ~4.6–4.9 s · ~6–7.5 s · ~13.3 s |
| Local model via Ollama (`qwen3.5:9b`, thinking `none`, RTX 5070), per faction hold | ~23–24 s (Dawnless Days, normal mode) |
| Strategic review (every 3 turns) | ~20–55 s, runs in the background during **your** turn |

**How End Turns stay fast:** by default (`PLAN_AHEAD = "early"`), `draft_timing.py` schedules each AI faction to draft its full turn in the background — the first while **you** play, later ones at End Turn click or while an earlier LLM faction plays. When a faction's turn arrives, its buildings and diplomacy go out as drafted while small parallel **front agents** (`front_checks.py`) only check fronts where the map changed. **Rolling 3-turn sessions** (`rolling_session.py`) reuse prompt cache across turns, **compact prompt text** (`prompt_format.py`) trims ~10% of input tokens, and **settle checks** (`settle.py`) poll engine completion instead of waiting fixed pauses.

**Tokens per LLM faction turn**

- **Drafts (`early` mode):** ~15k–16k new input tokens (vs. ~18k–20k before compact prompts and rolling 3-turn sessions).
- **Front checks:** +6k–11k new input tokens when fronts change; overall `early` mode uses ~10–39% more new input tokens (and -8% to +12% output tokens) than normal play in exchange for **15–37% shorter End Turns** (up to ~50% faster late-game).
- **Normal mode (counted with agy):** Step 1 ~16k input + ~2k output; Steps 2–3 (about half of turns) ~3k new input each + ~2.5k output; median ~19k tokens per faction turn.
- **Model calls:** typically 1 draft + 0–4 small parallel front checks + 0–1 follow-up per faction turn, plus one strategic review every 3 turns.

**Rough estimate:** 5 LLM factions × 10 game turns ≈ 50 faction turns ≈ 80–90 model calls + ~17 strategic reviews ≈ **~1–1.2M tokens**. This is an estimate built from the per-turn numbers above; the strategic reviews' token counts were not measured.

**Quota in practice** (on the subscriptions used for testing; limits depend on your plan):

- Codex reached its 5-hour limit after roughly 70–220 faction turns, depending on the model and thinking level.
- Claude reached its 5-hour limit after about 20–35 faction turns with Opus/Sonnet, and much sooner in `council` mode.
- When a limit is hit, the turn falls back safely to Attila's own AI and the campaign continues.
- To stretch a quota: use fewer LLM factions, low/medium thinking, **Re-plans per turn** 1–2, `auto` instead of `council`, or free local models via Ollama.

---

## For Developers

- [AGENTS.md](AGENTS.md) · [Architecture](docs/agents/architecture.md) · [Live Testing Guide](docs/agents/HOW_TO_RUN_LIVE_TESTS.md) · [Experiment Log](docs/agents/experiment-log.md)

### Let an AI coding agent test, play and analyze by itself

The project is set up so an AI coding agent (Claude Code, Codex, …) can run the real game, play turns and check the results without anyone clicking:

1. **[AGENTS.md](AGENTS.md)** is read automatically by coding agents. It holds the project rules: stdlib-only code, safety rules for live tests, and where things live.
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

campaign_data/launcher/   Desktop app: window, profiles, session worker, F9 overlay, uninstaller
ai_agent/
  faction_ai/             The AI brain: turn watcher, early drafting & front checks (plan_ahead, early_turn,
                          front_checks, change_filter, draft_timing), rolling sessions, compact prompt formatting,
                          briefing, planner, order checker, settle polling, unfinished-order tracking, memory
  agy_agent/ codex_agent/ claude_agent/   Wrappers for the official AI apps
  ollama_agent/           Client for local models via Ollama
  player2_agent/          Client for the Player2 desktop app (free models, player's own account)
  model_catalog.py        Finds which models each AI app offers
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
# Run from source
python -m campaign_data.launcher.app

# Run offline unit + Lua tests
python -m unittest discover -s tests -v

# Sync the Lua scripts and DLL into Attila after edits
python state_writer/install.py --install --with-state-reader
```

### Building the standalone `.exe`

```powershell
python build_release.py --version 0.1
```

This creates `release\ATTILA_LLM_AI_v0.1.zip` (the file to share) and the app folder `dist\ATTILA LLM AI\`. PyInstaller bundles a private copy of the Python interpreter, the standard library and Tkinter, so players need no Python install (and no Docker). See `BUILD_COMMANDS.txt` for flags and one-time setup.

Limits of the bundled build:

- **Windows x64 only.** A Windows build doesn't run on Mac or Linux.
- **Python version is fixed.** The bundle contains the exact Python you built with. A newer Python means rebuilding.
- **Size:** tens of MB, because the interpreter, standard library and Tcl/Tk are included.
- **Antivirus:** PyInstaller exes are sometimes flagged because malware uses the same packer. Code-signing the exe reduces that.
- **AI apps aren't bundled.** Users still need their own signed-in `agy`/`codex`/`claude` or a running Ollama. The app only finds and calls them.

---

## License

[MIT](LICENSE): free to use, modify and share, including in other projects, as long as the copyright notice stays included. Bundled third-party software keeps its own license (see `THIRD_PARTY_NOTICES.txt`).

---

## Credits

Built on **TWASE** ([`rfuzzo/TWASE`](https://github.com/rfuzzo/TWASE), MIT License) and *Total War: ATTILA*'s campaign Lua scripting system. See `THIRD_PARTY_NOTICES.txt`.

**Built with AI assistance:** AI coding assistants (**Codex**, **Antigravity** and **Claude**) were used for coding, planning and writing documentation in this project.
