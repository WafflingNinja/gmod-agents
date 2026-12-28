# Setup

Paths below use `<repo>` for this project folder and `<gmod>` for the Garry's Mod install folder (usually `<steam library>/steamapps/common/GarrysMod`).

The easiest route is the setup GUI in the repo root (`python3 setup_gui.py`): it installs the addon, picks the address, lets you pick a provider, starts/stops the daemon and adds the bots. The steps below are the manual way and explain what the GUI does.

## 1. Requirements

- Python 3.10+ (stdlib only at runtime). For tests: `pip install -r requirements.txt` (just pytest). LuaJIT is optional (used by the Lua smoke tests).
- Garry's Mod, sandbox gamemode, a map with a navmesh (gm_construct ships `gm_construct.nav`). Bots still walk without a navmesh, just in straight lines.
- A **multiplayer** game: listen server with max players >= 2 (better 8) or a dedicated server. `player.CreateNextBot` does not work in single player.

## 2. Install the addon (symlink)

```sh
ln -s <repo>/addon/gmod_agents "<gmod>/garrysmod/addons/gmod_agents"
ls "<gmod>/garrysmod/addons/gmod_agents/lua/autorun/gmai_autorun.lua"   # must exist
```
No `addon.json` is needed for a folder addon. If GMod under Proton does not pick up the symlink (see TROUBLESHOOTING), copy instead: `cp -r <repo>/addon/gmod_agents "<gmod>/garrysmod/addons/"` (re-copy after every change).

Uninstall: `rm "<gmod>/garrysmod/addons/gmod_agents"` (removes only the link).

## 3. Launch options (Steam -> Garry's Mod -> Properties -> Launch options)

```
-allowlocalhttp -condebug
```
- `-allowlocalhttp` is required: GMod blocks Lua `HTTP()` requests to local/private addresses (127.0.0.1) unless the server was started with it. Under Proton that is not enough, see section 8.
- `-condebug` writes the console to `<gmod>/garrysmod/console.log` (useful for debugging, safe to leave on).
- Optional, to boot straight into a map: `-allowlocalhttp -condebug +maxplayers 8 +map gm_construct`. Otherwise start a game from the menu and set the player count to 8 or more.
- Proton: plain arguments work as-is. If you also set environment variables, the form is `VAR=value %command% -allowlocalhttp -condebug`.

Dedicated server: add `-allowlocalhttp` to the `srcds` command line. If srcds runs in another machine/container, point `gmai_daemon_url` at the daemon and set a token (step 6).

## 4. Configure bots and providers

Edit `<repo>/config/gmai.json`:
- `providers`: each has a `type`:
  - `openai`: any OpenAI-compatible chat completions API with tool calling. Fields: `base_url` (ending in `/v1`), `model`, `api_key_env` (the **name** of an environment variable, never the key itself; `null` for a local server without auth), `timeout`, optional `extra_headers`.
  - `opencode`: runs `opencode run -m <model>` per decision. Needs the `opencode` CLI installed and logged in. Fields: `model`, `timeout`.
  - `claude`: runs Claude Code in print mode (`claude -p --model <model>`, no tools, no session saved). Needs the `claude` CLI installed and logged in. Fields: `model`, optional `effort`, `timeout`.
  - `mock`: scripted keyword brain, no network. `external`: no brain (drive the bot via MCP, `ctl act` or `gmai_do`).
  - CLI providers start one process per decision in an empty temp dir. Expect several seconds per decision and usage billed to that CLI's account; use a high `timeout` (30-60 s) and a slow `think_interval`.
- `bots`: `id` (lowercase, used in commands), `name` (in-game name), `personality` file, `provider`, `player_model`, `player_color`, and the knobs in PERSONALITY.md.
- `failover` (optional, per bot): a list of provider names to try when the first one fails. The first one gets another chance after 5 minutes. Not used with `--force-provider`.
- In the shipped config `alex` uses `groq` with `gemini` and `haiku_cli` as backups; the other bots use the offline `mock` provider. It also defines `haiku` (gateway placeholder URL; set your gateway's base URL and model id, then point a bot's `provider` at it), `deepseek`, and `local` (llama-server on 127.0.0.1:8080), plus the CLI examples `hy4` (opencode) and `haiku_cli` (claude). For tool calling with llama.cpp's server, start it with `--jinja`.

Check it:
```sh
cd <repo>
python3 -m daemon check                           # shows each bot, provider and whether its key env var is set
python3 -m daemon check --force-provider mock     # config check without keys
```

## 5. Run the daemon

```sh
cd <repo>
python3 -m daemon run --force-provider mock --log-file data/daemon.log      # no keys, no network
export DEEPSEEK_API_KEY=...; export GATEWAY_API_KEY=...
python3 -m daemon run --log-file data/daemon.log                            # real providers
```
Options: `--config PATH` (default `config/gmai.json`), `--host ADDR` (listen address, overrides `server.host`; see section 8), `--port N`, `--seed N` (reproducible mock), `--force-provider external` (no brain at all; drive bots with `gmai_do`, curl or MCP), `-v` (debug: logs every prompt). Stop with Ctrl+C (memory is saved).

Health: `curl -s localhost:27099/v1/health | python3 -m json.tool`

## 6. Optional shared token

```sh
export GMAI_TOKEN=gmai_$(python3 -c "import secrets; print(secrets.token_hex(16))")
python3 -m daemon run ...
```
then write the same value into `garrysmod/data/gmai_token.txt`. Keep the `gmai_` prefix: GMod reads some hex strings (`12e34...`) as numbers and breaks them. The `gmai_token` convar still works, but GMod may print it to the console. Only needed if other local users/processes could reach the port, or the daemon listens on a non-loopback address.

## 7. In game

Open the console (`~`). Listen-server host and superadmins may run these:

| Command | What |
|---|---|
| `gmai_status` | daemon URL, connected?, paused?, last error, navmesh loaded? |
| `gmai_add [id\|all]` | add a bot from the roster (no id = next free one) |
| `gmai_remove <id\|all>` | kick a bot and delete its props |
| `gmai_list` | bots, hp, task, prop count |
| `gmai_do <id> <tool> key=value ...` | run one tool directly, no LLM (e.g. `gmai_do alex walk_to target=random run=true`) |
| `gmai_stopall` | stop every bot's task |
| `gmai_cleanup [id]` | delete bot props |
| `gmai_killswitch` | emergency stop = `gmai_enabled 0` (bots freeze, daemon paused) |
| `gmai_enable` | undo the kill switch = `gmai_enabled 1` |
| `gmai_fakechat <name> <text>` | testing: bots hear a chat line as if player <name> typed it (shown to humans as "(test) ...") |
| `gmai_map <name>` | change to an installed map; the bots come back |
| `gmai_reconnect` | re-send hello (reload roster after editing config + restarting daemon) |

Convars (server, archived):

| Convar | Default | |
|---|---|---|
| `gmai_enabled` | 1 | kill switch; 0 freezes bots, pauses the daemon, sends no bot state (polls every 2 s only for admin commands) |
| `gmai_daemon_url` | `http://127.0.0.1:27099` | overridden by `garrysmod/data/gmai_daemon_url.txt` if present |
| `gmai_token` | empty | sent as `X-GMAI-Token` |
| `gmai_poll_interval` | 0.3 | seconds between syncs |
| `gmai_max_props` | 40 | per bot, on top of `sbox_maxprops` |
| `gmai_allow_build` / `gmai_allow_combat` / `gmai_allow_noclip` | 1 | feature switches |
| `gmai_sense_radius` | 2500 | how far bots notice players/NPCs |
| `gmai_autoadd` | empty | comma list of ids to add automatically when the daemon connects (e.g. `alex,mira`) |
| `gmai_debug` | 0 | 1 verbose log, 2 also draw paths (`developer 1` needed for debugoverlay) |

### Running commands from outside the game

The daemon can queue these commands for the addon to run on its next sync (server-console rights), so scripts or a test agent can drive the game without the console:
```sh
curl -s -X POST localhost:27099/v1/control/command -H 'Content-Type: application/json' -d '{"command":"add","args":["alex"]}'
```
Same thing with the bundled helper (`<repo>`, any shell):
```sh
python3 -m daemon ctl health                                   # daemon + bot status
python3 -m daemon ctl cmd add alex                             # queue gmai_add alex
python3 -m daemon ctl cmd do alex walk_to target=random        # queue gmai_do (Lua direct, no daemon checks)
python3 -m daemon ctl act alex say "text=hey guys"             # as if the brain decided it (guard + typing delay)
python3 -m daemon ctl act alex weld a=#1 b=#2                  # prop ids need the '#' (a bare 3 becomes a number)
python3 -m daemon ctl state alex                               # what the bot's brain would see now
python3 -m daemon ctl pause on|off
```
Allowed: `add remove list status do stopall cleanup fakechat killswitch enable map` (same arguments as the console commands, as a list of strings). Output goes to the GMod console / `console.log`.

## 8. Firewall / Proton notes

- By default the daemon binds to 127.0.0.1 only. Loopback traffic is not filtered by ufw by default, so no rule is needed.
- **Proton:** on live tests GMod under Proton refused `HTTP()` to 127.0.0.1 even with `-allowlocalhttp`. Workaround: run the daemon on a non-loopback address of the same machine (LAN or VPN interface), and tell the addon about it with a file:
  ```sh
  python3 -m daemon run --host <addr> --log-file data/daemon.log
  echo "http://<addr>:27099" > "<gmod>/garrysmod/data/gmai_daemon_url.txt"
  ```
  The addon reads `garrysmod/data/gmai_daemon_url.txt` (and `gmai_token.txt` for the token) every time it connects; the files win over the convars. `ctl` and `mcp` find the running daemon by themselves (`data/daemon.json`); use `--url` for another one. Your firewall may need to allow port 27099 on that interface.
- The daemon refuses to start on a non-loopback address without a token (anyone who can reach the port could make the bots act). Set `server.token_env` in the config, export that variable (e.g. `GMAI_TOKEN`) and write the same value into `gmai_token.txt`. See Security below.

## Security

- A token is required for any non-loopback bind: the daemon refuses to start otherwise (exit code 2). Loopback-only (the default) works without one. The HTTP API also rejects requests that carry an `Origin` header or a foreign `Host` header, and POSTs must be `application/json`.
- The token travels in plain HTTP (no TLS). Only use a non-loopback bind on a LAN you trust or over Tailscale/WireGuard, never over the open internet.
- `-v` logs full prompts, including all player chat and names. Don't share those logs blindly.
- The `opencode` provider is an agentic CLI that runs with your user's rights. The daemon starts it in an empty folder, denies its tools and hides unrelated API keys from it, but still only use it on private servers where you trust the players.
- Chat is untrusted input and the bots have combat and build tools. A player can try to talk a model into attacking or spamming props. Disable those tools on public servers with the convars `gmai_allow_combat 0` and `gmai_allow_build 0`.

## 9. Use from Claude Code (MCP, optional)

Give one bot `"provider": "external"` (or run with `--force-provider external`), start the daemon, then register:
```sh
claude mcp add gmod-bot -- bash -c "cd <repo> && python3 -m daemon mcp --bot alex"
```
The agent gets `get_state` plus every tool in TOOLS.md.
