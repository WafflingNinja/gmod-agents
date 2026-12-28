# Troubleshooting

Started from the setup window? Read its last red line first, it names the step that failed. Otherwise start with: `gmai_status` in the GMod console, `curl -s localhost:27099/v1/health`, and the daemon log (`data/daemon.log` if started with `--log-file`). GMod console output goes to `<gmod>/garrysmod/console.log` when the game runs with `-condebug`. All addon lines start with `[gmai]`.

| Symptom | Likely cause | Fix |
|---|---|---|
| No `[gmai] gmod-agents ... loaded` line at map start | addon not found | Check the symlink: `ls <gmod>/garrysmod/addons/gmod_agents/lua/autorun/`. If the link exists but GMod (Proton) ignores it, copy the folder instead. Changing map reloads Lua. |
| `daemon unreachable ... (unsuccessful)` / `connected=false` | daemon not running, or GMod blocks local HTTP | Start the daemon; launch GMod with `-allowlocalhttp`; `gmai_status` shows the URL in use. Under Proton loopback stays blocked: run the daemon with `--host <LAN/VPN addr>` and put `http://<addr>:27099` in `garrysmod/data/gmai_daemon_url.txt` (SETUP section 8). The addon reads the file again on its next try |
| Daemon `--host` fails with `Cannot assign requested address` | address is not on this machine | Use an address shown by `ip addr` / `ipconfig` |
| Bot label stuck on "thinking..." / CLI provider very slow | `opencode`/`claude` providers start a process per decision (several seconds) | Raise the provider `timeout` and `think_interval`; check `last_error` in `/v1/health`; run the same CLI by hand to check it is logged in |
| `provider error: ... cannot run CLI` | `opencode` / `claude` not on the daemon's PATH | Install it or start the daemon from a shell where it is on PATH |
| Bot dead and never comes back | respawn timer not running (addon error) | The addon respawns dead bots after ~3 s; check console.log for `[gmai]`/Lua errors |
| `HTTP 401` | token mismatch | Press Start in the setup window (it restarts the daemon and shares the token), or put the value of `GMAI_TOKEN` into `garrysmod/data/gmai_token.txt` |
| `gmai_token ... is infinite, clamping value` | a token like `12e34...` was read as a number | Use a token that starts with `gmai_`, in `gmai_token.txt` |
| `Free usage limit reached` / `hit your limit` | the AI account is out of quota | Pick another brain; bots with a `failover` list switch by themselves |
| Daemon exits: `refusing to listen on ... without a token` | non-loopback `--host`/`server.host` with no token (or `token_env` names an empty variable) | Export the token variable named by `server.token_env`, or bind to 127.0.0.1 |
| `HTTP 403` / `HTTP 415` from the daemon | `Origin` or foreign `Host` header, or POST without `Content-Type: application/json` | Browsers/proxies are blocked on purpose; use the addon, `ctl` or `mcp` clients, and point `--url` at the address the daemon listens on |
| `gmai_add`: "no roster yet" | hello not done | `gmai_status`, then `gmai_reconnect` |
| `gmai_add`: "bots need a multiplayer game" | single player | Start a game with max players >= 2 (`+maxplayers 8`) |
| `gmai_add`: "server is full" | slots used | More max players |
| Bot spawns but never moves | `gmai_enabled 0`, daemon paused, or the brain decided to wait | `gmai_enabled 1`; `curl -X POST localhost:27099/v1/control/pause -d '{"paused":false}'`; test movement directly with `gmai_do <id> walk_to target=random` |
| Bot walks into walls / stuck forever | no navmesh, or target off-mesh | `gmai_status` shows `navmesh=false` -> `nav_generate` in console (slow, needs `sv_cheats 1`, saves a .nav). Bots give up after ~4 s stuck and report it. |
| Bot jitters / spins | aim smoothing vs `SetEyeAngles` (LUA_UNCERTAINTIES "still to check" #1) | Report it; try removing `ply:SetEyeAngles(b.aim)` in `sv_control.lua` |
| Bot never talks | provider errors, rate limit, all says blocked | `/v1/health` -> `stats.errors`, `last_error`, `blocked_says`, `rate_limited`. `python3 -m daemon check` for missing key env vars. |
| `provider error: env var X is not set` | key missing | `export X=...` in the shell that starts the daemon |
| `HTTP 400/404 from <provider>` | wrong `base_url` or `model` | `base_url` must end in `/v1` (the daemon appends `/chat/completions`) |
| Model answers in prose instead of tools | model lacks tool calling | Use a tool-capable model; for llama.cpp start the server with `--jinja`. The daemon also parses JSON tool calls written in the content, and with `text_as_say` (default) turns short plain text into a chat line. |
| Replies are very slow | slow model or `min_think_gap`/rate limits | Lower `think_interval`, use a faster model, check `rate_limited` |
| Bots spam / talk to each other forever | high `reply_to_bots` or `chattiness` | Lower them; bot chat never forces an immediate reply unless the bot is named and the `reply_to_bots` roll succeeds |
| Bot swears while calm | it can't: guard drops insulting lines while calm | If plain swearing (not insults) bothers you, add patterns to `config/blocklist.txt` |
| Props don't spawn: "spawn refused" | `sbox_maxprops`, prop protection addon, `gmai_allow_build 0`, `gmai_max_props` | Raise limits / allow |
| "model not installed" | prop model missing | Check the model in `GMAI.PROPS` (`sv_core.lua`) |
| Structures crooked / ramp into the ground | placement guesses (LUA_UNCERTAINTIES "still to check" #2) | Report with a screenshot; flip ramp pitch sign in `PLANS.ramp` |
| Daemon: `OSError: [Errno 98] Address already in use` | another daemon still running | Stop it (Ctrl+C in its terminal) or use `--port` and set `gmai_daemon_url` |
| Lua error spam `control error for ...` | bug in the tick | Logged once per 200 errors; copy the first message from console.log |

Logs to read:
- Daemon INFO lines: `event {...}` (everything from GMod), `[bot] decided in 1.2s: follow{...}, say{...}`, `-> bot tool args` (what was sent to GMod), `result {...}` (failures and final results), `blocked say`, `provider error`. Add `-v` to see every prompt.
- GMod: `[gmai]` lines, `gmai_debug 1` logs every action result, `gmai_debug 2` + `developer 1` draws bot paths.
