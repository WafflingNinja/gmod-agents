# gmod-agents

LLM-driven player bots for Garry's Mod. Each bot takes a real player slot, wears a player model, walks, runs and jumps along the navmesh, looks around, follows people, talks in normal text chat with its own personality, spawns props and builds things, and picks up weapons and fights. A label above each bot shows what it is doing and when it is thinking or typing.

It is meant for your own server (listen or dedicated). It does not read the screen or inject input; it runs as a normal server-side addon.

## How it works

```
 Garry's Mod server                          Python daemon (stdlib only)
 ┌─────────────────────────────┐   HTTP      ┌─────────────────────────────────┐
 │ addon/gmod_agents (Lua)     │  /v1/sync   │ one decision loop per bot       │
 │ movement, aim, building,    │ ──────────> │ state -> prompt -> LLM -> tools │
 │ combat at tick rate         │ <────────── │ validate, chat guard, typing    │
 │                             │  actions    │ delay, rate limits, memory      │
 └─────────────────────────────┘             └────────────────┬────────────────┘
                                                              │
                                     OpenAI-compatible API / opencode / claude CLI
```

The addon polls the daemon every 0.3 s with each bot's state and what happened (chat, damage, deaths). Every few seconds, or sooner when someone talks to it, the daemon asks the bot's model what to do through tool calls (`follow`, `build`, `say`, `attack`, ...). The addon turns those goals into human-looking movement at tick rate. Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Requirements

- Garry's Mod with the sandbox gamemode, in a **multiplayer** game: a listen server with max players of 2 or more (8 is a good number), or a dedicated server. Bots cannot be created in single player.
- A map with a navmesh for good pathing (`gm_construct` ships one).
- Python 3.10+. The daemon uses only the standard library; `tkinter` is needed for the setup GUI, `pytest` for the tests.
- An LLM: an OpenAI-compatible API key, a local server (llama.cpp, ...), or the `opencode` / `claude` CLI already logged in. The `mock` provider needs nothing.

## Quick start

1. Open the setup window: `python3 setup_gui.py`. On Linux, `python3 setup_gui.py --install-icon` once gives you a "GMod Agents" icon on the desktop and in the application menu.
2. Pick a brain (**Mock** is free and needs nothing), tick the bots, press **Start**.
3. Wait for the green `READY` line, then say `alex follow me` in the game chat.

The window installs the addon, picks an address the game can reach, starts the daemon, launches the game if you tick that box, and adds the bots. If something fails, a red line says what to do. **Stop** also works after you closed and reopened the window. After a map change the bots come back by themselves.

**Changing the map:** press **Choose map...** in step 3. It lists every map you have installed or subscribed to on the Workshop, with pictures and a search box. If the game is already running, it offers to change the map right away (in the console: `gmai_map <name>`).

API keys go into `~/.config/gmai/keys.env`, one `NAME=value` per line (for example `GROQ_API_KEY=...`).

### Without the window

The manual way (full guide in [docs/SETUP.md](docs/SETUP.md)):

```sh
ln -s "$PWD/addon/gmod_agents" "<gmod>/garrysmod/addons/gmod_agents"
python3 -m daemon check
python3 -m daemon run --log-file data/daemon.log
```

Steam launch options for Garry's Mod: `-allowlocalhttp -condebug`. Start a multiplayer game on `gm_construct`, open the console and type:

```
gmai_status
gmai_add alex
```

Then say `alex follow me` in chat. In the shipped config `alex` uses Groq (with Gemini and the `claude` CLI as backups) and the other bots use the offline `mock` provider. Add `--force-provider mock` to run without any keys, or `--force-provider NAME` to put every bot on one provider (its backups are then not used).

## Providers

Set per bot in [config/gmai.json](config/gmai.json). API keys are never stored in the config: `api_key_env` names an environment variable.

| `type` | What | Notes |
|---|---|---|
| `openai` | Any OpenAI-compatible chat completions API with tool calling (hosted APIs, gateways, llama.cpp `--jinja`, ...) | `base_url`, `model`, `api_key_env`. Fastest and cheapest per decision with a small model. |
| `opencode` | Runs the `opencode` CLI once per decision | No API key in this project; uses the CLI's login. Slow (seconds per decision). |
| `claude` | Runs Claude Code in print mode (`claude -p`, its tools disabled) once per decision | Uses your Claude account/subscription. Slow; every decision counts against your usage. |
| `mock` | Keyword-scripted fake brain | Offline, free. For testing. |
| `external` | No brain | Drive a bot yourself with MCP (`python3 -m daemon mcp --bot <id>`), `python3 -m daemon ctl act ...` or `gmai_do`. |

## Configuration

- `config/gmai.json`: providers, bots (name, personality, player model and colour, typing speed, temper, chattiness, aim skill), rate limits and an hourly token budget per bot.
- `config/personalities/*.md`: base rules plus one file per personality. See [docs/PERSONALITY.md](docs/PERSONALITY.md).
- `config/blocklist.txt`: regexes that outgoing bot chat may never match.
- In game: `gmai_*` convars and admin commands (`gmai_add`, `gmai_remove`, `gmai_killswitch`, ...). See [docs/SETUP.md](docs/SETUP.md).

Bots are friendly by default. They only swear at or roast a player who insulted them first, until that player apologises or some time passes. Insulting lines while calm are blocked in code, and slurs/hate are forbidden in every personality.

## Known limits

- **Multiplayer only.** `player.CreateNextBot` does not work in single player; max players must be above 1.
- **Proton (Linux):** GMod under Proton refuses Lua HTTP to `127.0.0.1` even with `-allowlocalhttp`. Run the daemon on a LAN or VPN address of the same machine (`--host <addr>`) and put `http://<addr>:27099` in `garrysmod/data/gmai_daemon_url.txt`. Set a token when the daemon listens on anything but loopback.
- **CLI providers** start a process per decision: expect several seconds of latency and real usage on the account behind the CLI. Use them with a slow `think_interval`.
- Bots show up as bots on the scoreboard (ping 0, `BOT`).
- Some visual details (aim smoothness, prop alignment in templates, gestures on clients) are still being checked; see [docs/LUA_UNCERTAINTIES.md](docs/LUA_UNCERTAINTIES.md).

## Troubleshooting

Start with `gmai_status` in the GMod console and `python3 -m daemon ctl health`. Symptoms and fixes: [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md). All docs: [docs/README.md](docs/README.md).

## Tests

```sh
python3 -m pytest
luajit tests/lua/run_tests.lua addon/gmod_agents/lua   # optional, needs LuaJIT
```

## License

MIT, see [LICENSE](LICENSE).
