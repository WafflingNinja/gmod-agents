# gmod-agents: overview

**What:** LLM-driven bots that join your own Garry's Mod sandbox server as normal-looking players: player model and colour, smooth walking/running/jumping, looking around, following people, text chat with a personality, spawning props and building (towers, walls, ramps, forts; weld/rope/freeze), weapons and fighting, plus memory of players, multiple bots, human typing delays and idle behaviour.

**How:**
- A GMod Lua addon (`addon/gmod_agents`) creates bots with `player.CreateNextBot` and drives them every tick in the `StartCommand` hook: navmesh A* pathing with stuck recovery, eased aim with hand drift, human-paced building, combat with skill-based aim error. It polls the daemon over HTTP (`127.0.0.1:27099` by default, needs `-allowlocalhttp`; under Proton a non-loopback address set in `garrysmod/data/gmai_daemon_url.txt`). An overhead label shows what each bot is doing / thinking.
- A Python daemon (`daemon/`, stdlib only) runs one decision loop per bot. Every 1-10 s (sooner when someone talks to it) it turns the game state into a short text report, calls the bot's LLM with tool calling, validates the tool calls, and queues actions. Chat lines are released after a realistic typing delay.
- Providers: any OpenAI-compatible chat completions API (per bot `base_url`, `model`, key env var name), the `opencode` or `claude` CLI (no API key, slower), a scripted `mock` (offline), or `external` (driven by an MCP client such as Claude Code via `python3 -m daemon mcp --bot <id>`).
- Personality: friendly casual gamer by default. Per-bot, per-player anger tracked in the daemon: insults aimed at the bot raise it, time and apologies lower it. Only while provoked may a bot swear at and roast that player. Insulting output while calm is blocked in code; a regex blocklist always applies; slurs and hate are forbidden in every personality file.
- Safety: `gmai_enabled 0` / `gmai_killswitch` freezes everything and pauses the daemon; admin-only commands; per-bot prop caps; per-bot and global LLM rate limits and an hourly token budget; daemon binds to localhost, optional shared token.

**Status:** Python side tested by pytest (a real daemon process driven by a simulated GMod client, MCP, providers against a fake HTTP LLM and fake CLIs, the provoked state machine, typing delay, config). Lua side compiles, loads against a stubbed GMod API and its A* is tested on a fake navmesh. Core features have been run on a live listen server; what still needs eyes-on checking is in `docs/LUA_UNCERTAINTIES.md`, the live test runbook is `docs/LIVE_TESTING.md`.

**Start:** `README.md` -> `docs/SETUP.md` (or `python3 setup_gui.py`) -> `docs/LIVE_TESTING.md`.

```
python3 -m pytest
python3 -m daemon run --force-provider mock --log-file data/daemon.log
# GMod console: gmai_status ; gmai_add alex ; chat "alex follow me"
```
