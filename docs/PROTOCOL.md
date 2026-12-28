# HTTP protocol (GMod addon <-> daemon)

- Transport: plain HTTP/1.1, JSON bodies, `Content-Type: application/json`.
- The daemon listens on `127.0.0.1:27099` by default (`server.host` / `server.port` in config, `--host` / `--port` on the CLI). The addon's base URL is the `gmai_daemon_url` convar, or the contents of `garrysmod/data/gmai_daemon_url.txt` if that file exists (needed under Proton, where GMod refuses loopback HTTP).
- The GMod side is always the client (GMod Lua `HTTP()`); it short-polls `/v1/sync` every `gmai_poll_interval` seconds (default 0.3) with at most one request in flight.
- Auth (optional): if the daemon config sets `server.token_env` and that env var is non-empty, every request must carry `X-GMAI-Token: <token>`. GMod sends the content of `garrysmod/data/gmai_token.txt`, or the `gmai_token` convar if there is no such file. Missing/wrong token: `401`.
- GMod's `util.TableToJSON({})` produces `[]`, so the daemon accepts `[]` anywhere an empty object is expected, and an empty body.
- Errors: `400 {"ok": false, "error": "..."}` (bad JSON / bad shape / unknown bot), `401`, `404 {"ok":false,"error":"not found"}`, `500 {"ok":false,"error":"<ExceptionName>"}`. The daemon never crashes on bad input; the handler thread logs the traceback.
- Body limit: 1 MB. At most 200 events per sync are processed.

## Endpoints

| Method | Path | Used by |
|---|---|---|
| GET | `/v1/health` | humans, tests, tester |
| POST | `/v1/hello` | addon, once after connect / reconnect |
| POST | `/v1/sync` | addon, every poll |
| POST | `/v1/control/pause` | addon kill switch, humans |
| POST | `/v1/control/command` | humans / test agents: queue an admin command for the addon |
| POST | `/v1/control/<bot_id>/act` | MCP server, humans (curl), tests |
| GET | `/v1/control/<bot_id>/state` | MCP server, humans |

---

### POST /v1/hello

Request:
```json
{"map": "gm_construct", "server": "my server", "addon_version": "0.2.0", "max_players": 8, "fresh": true}
```
`fresh` is true until the first successful hello after the addon was loaded. If bots were in the game less than 5 minutes ago, the daemon then queues `add` for them (map change).

Response:
```json
{
  "ok": true,
  "daemon_version": "0.2.0",
  "poll_interval": 0.3,
  "roster": [
    {"id": "alex", "name": "alex", "model": "male07", "color": [0.2, 0.55, 1.0], "aim_skill": 0.45}
  ]
}
```
`roster` is what `gmai_add` can spawn. `model` is a player_manager name (`male07`, `female04`, `kleiner`...). `color` is the player colour (0..1 floats). `aim_skill` 0..1 drives aim error and turn speed in combat.

---

### POST /v1/sync

Request (everything the addon knows since the previous sync):
```json
{
  "map": "gm_construct",
  "time": 1234.5,
  "enabled": true,
  "players": [
    {"name": "Human", "bot": false, "alive": true},
    {"name": "alex", "bot": true, "alive": true}
  ],
  "bots": {
    "alex": {
      "name": "alex", "alive": true, "hp": 100, "armor": 0,
      "pos": [512, -300, -80], "yaw": 90,
      "weapon": "physgun", "clip": 5, "ammo": 40,
      "weapons": ["physgun", "toolgun", "camera"],
      "crouch": true, "noclip": true, "in_water": true,
      "task": {"type": "follow", "target": "Human", "status": "following", "detail": "2/4 props"},
      "looking_at": {"what": "crate", "prop": "#3", "dist": 120},
      "nearby": [
        {"name": "Human", "kind": "player", "dist": 180, "dir": "ahead-left", "hp": 100,
         "weapon": "crowbar", "visible": true, "facing_me": true, "bot": false}
      ],
      "props": [{"id": "#3", "kind": "crate", "dist": 120, "frozen": true, "welded": false}],
      "prop_count": 1, "prop_max": 40
    }
  },
  "events": [
    {"type": "chat", "from": "Human", "text": "alex follow me", "team": false, "from_bot": false},
    {"type": "death", "victim": "alex", "attacker": "Human", "weapon": "crowbar"},
    {"type": "hurt", "bot": "alex", "attacker": "Human", "damage": 25},
    {"type": "join", "name": "Friend"},
    {"type": "leave", "name": "Friend"},
    {"type": "spawned", "bot": "alex"}
  ],
  "results": [
    {"bot": "alex", "id": "a17", "tool": "walk_to", "ok": true, "final": true, "msg": "arrived"}
  ]
}
```
Field notes:
- `enabled` is the `gmai_enabled` convar (kill switch); missing means true.
- `bots` only contains AI bots that are currently in the game. A bot that disappears from `bots` is treated as having left (its queued actions are dropped).
- Flags (`crouch`, `noclip`, `in_water`, `clip`, `ammo`, `looking_at`) are omitted when false/absent. A dead bot sends only `{name, alive: false}`.
- `dir` is relative to where the bot faces: `ahead`, `ahead-left`, `left`, `behind-left`, `behind`, `behind-right`, `right`, `ahead-right`.
- `nearby` is the 8 closest players/NPCs within `gmai_sense_radius`; `props` is the first 12 of the bot's own props (`prop_count` is the full count).
- Events with a `bot` field go only to that bot; all others go to every bot. `from_bot` is true when an AI bot said it (its own lines come back this way too).
- `results.final`: false = "started"/"interrupted", true = the action is finished (wakes the brain).

Response:
```json
{
  "ok": true,
  "paused": false,
  "commands": [],
  "actions": [
    {"id": "a18", "bot": "alex", "tool": "typing", "args": {"seconds": 2.4}},
    {"id": "a19", "bot": "alex", "tool": "follow", "args": {"player": "Human"}},
    {"id": "a20", "bot": "alex", "tool": "say", "args": {"text": "ok coming", "team": false}}
  ]
}
```
- `actions` contains only actions whose release time has passed (chat lines are held back for the typing delay). `typing` is always ordered first within one response.
- `tool`/`args` are exactly the validated tool calls from TOOLS.md, plus two internal ones: `typing {seconds}` and `thinking {on}` (sent around each LLM call; drives the overhead status label).
- When `paused` is true the list is always empty and queued actions are discarded.
- `commands` (always present, usually `[]`): admin commands queued with `/v1/control/command`, e.g. `[{"command": "add", "args": ["alex"]}]`. Delivered once, executed even while paused (so `enable` works after a kill switch).
- The addon executes at most 64 actions per response.

---

### POST /v1/control/pause

Request `{"paused": true}` or `{"paused": false}`. Response `{"ok": true, "paused": true}`. Pausing clears every bot's outbox and stops all LLM calls until resumed. The addon calls this automatically when `gmai_enabled` changes.

---

### POST /v1/control/command

Queue an admin command for the addon (runs as `gmai_<command>` with server-console rights on the next sync).

Request: `{"command": "do", "args": ["alex", "walk_to", "target=random", "run=true"]}` -> `{"ok": true, "queued": 1}`.
Allowed commands: `add remove list status do stopall cleanup fakechat killswitch enable`. `args` must be a list of at most 20 strings (<=300 chars each). Unknown command / bad args: 400. Queue limit 50 (400 when full, e.g. GMod not connected).

While `gmai_enabled 0` the addon only polls every 2 s and sends no bot state, so commands still arrive.

---

### POST /v1/control/<bot_id>/act

Queue one tool call for a bot, exactly as if its brain had decided it (validation, toxicity guard and typing delay all apply). Works for any provider; meant for `external` bots driven over MCP.

Request: `{"tool": "follow", "args": {"player": "Human"}}`

Response:
```json
{"ok": true, "in_game": true,
 "result": {"tool": "say", "ok": true, "action_ids": ["a21"], "delay": 1.8}}
```
On validation failure: `{"ok": false, "result": {"tool": "equip", "ok": false, "error": "equip.weapon must be one of [...]"}}` (HTTP 200). Unknown bot: HTTP 400.

Example: `curl -s -X POST localhost:27099/v1/control/alex/act -H 'Content-Type: application/json' -d '{"tool":"jump","args":{"times":3}}'`

---

### GET /v1/control/<bot_id>/state

```json
{"ok": true, "bot": "alex", "in_game": true,
 "summary": "Map gm_construct. Online: alex, Human.\nYou: hp 100, holding physgun ...\nNEW since last look:\nHuman: yo",
 "system_prompt": "...", "state": { "...raw bot state from the last sync..." }}
```
For `external` bots reading the state consumes the NEW events (so an MCP agent sees each chat line once). For LLM-driven bots it is read-only.

---

### GET /v1/health

```json
{"ok": true, "version": "0.2.0", "paused": false, "gmod_connected": true, "game_enabled": true, "max_players": 8,
 "world": {"map": "gm_construct", "online": ["Human", "alex"]},
 "bots": {"alex": {"name": "alex", "in_game": true, "provider": "haiku", "active_provider": "haiku",
          "stats": {"calls": 12, "errors": 0, "tokens": 9500, "blocked_says": 0, "rate_limited": 0},
          "last_error": null, "tokens_last_hour": 9500}}}
```
`gmod_connected` is true if a sync arrived in the last 5 s.

## MCP (stdio)

`python3 -m daemon mcp --bot <id> [--url http://127.0.0.1:27099] [--token-env NAME]` speaks newline-delimited JSON-RPC 2.0 (MCP protocol `2024-11-05`, echoes the client's version). Supported: `initialize`, `ping`, `tools/list`, `tools/call`; notifications are ignored. Tool calls are forwarded to `/v1/control/<bot>/act`, `get_state` to `/v1/control/<bot>/state`. Errors come back as `isError: true` text content.
