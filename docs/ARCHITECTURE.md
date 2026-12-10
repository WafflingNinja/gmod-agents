# Architecture

```
 Garry's Mod server (listen or dedicated, Proton/Wine or native)          Linux host
 ┌──────────────────────────────────────────────────────────┐            ┌───────────────────────────────────────────┐
 │ addon/gmod_agents (Lua, server side)                      │            │ daemon (Python 3, stdlib only)            │
 │                                                           │  HTTP      │                                           │
 │  sv_bots     player.CreateNextBot, gmai_* commands        │  POST      │  server.py   ThreadingHTTPServer, routing │
 │  sv_control  StartCommand hook: every tick sets view      │ /v1/sync   │  brain.py    one thread per bot:          │
 │              angles, move, buttons (smooth aim, idle)     │ ─────────> │               events -> prompt -> LLM ->  │
 │  sv_nav      navmesh A*, path following, stuck recovery   │ <───────── │               validated actions (outbox)  │
 │  sv_combat   weapons, aim error, strafing, reload         │  actions   │  summary.py  JSON state -> compact text   │
 │  sv_build    GMODSpawnProp, structures, weld/rope/freeze  │            │  persona.py  provoked state machine,      │
 │  sv_actions  action -> task dispatcher, results           │            │              output guard                 │
 │  sv_state    state snapshot + PlayerSay/Death/... events  │            │  pacing.py   typing delay, rate limits    │
 │  sv_bridge   HTTP() short-poll client, kill switch        │            │  memory.py   per-bot JSON memory          │
 │  cl_gesture  client: play gestures for bots               │            │  providers   openai | opencode | claude | │
 │  cl_status   client: overhead status label                │            │              mock | external              │
 └──────────────────────────────────────────────────────────┘            │                                           │
                                                                          │  mcp_server  stdio MCP -> control API     │
                                                                          └───────────────┬───────────────────────────┘
                                                                                          │ HTTPS (per bot provider)
                                                                                          v
                                                                          LLM APIs (gateway / DeepSeek / local llama) or opencode / claude CLI
```

## Two speeds

- **Tick rate (Lua, ~66 Hz):** movement, aim smoothing, path following, jumping over obstacles, stuck recovery, combat aiming/firing, building pace, idle glances. This is what makes motion look human and it never waits on the network.
- **Decision rate (daemon, every 1-10 s per bot):** the LLM picks high-level goals (follow Bob, build a tower, say something, attack). One call per decision, stateless prompt (system prompt + one compact user message), so light/cheap models work.

## Data flow for one chat message

1. Human types `alex follow me`. Lua `PlayerSay` hook queues a `chat` event.
2. Next poll (<=0.3 s) sends it in `/v1/sync`. The daemon routes it to every bot.
3. In bot `alex`: the message names it, so it is "directed". The mood engine checks for insults/apologies. The bot schedules an urgent think 0.2-0.9 s later (reading time).
4. The brain thread builds the prompt (`summary.build_user_message`) and calls the provider with the tool list. The mock returns `follow(Human)` + `say("ok coming")`.
5. `follow` goes into the outbox immediately. `say` passes the toxicity guard, is split into short lines, and each line gets a release time = now + typing delay (reaction time minus the time already spent thinking, plus length / typing speed, plus jitter). A `typing` action is queued immediately.
6. The next sync response carries `typing` + `follow`; Lua starts following and the bot looks at the speaker. A few syncs later the `say` is due, Lua calls `ply:Say()`.
7. Lua reports results (`following Human`, later `arrived`/`stuck`); final results wake the brain early.

## Daemon internals

- `Daemon.sync()` is called on HTTP threads; each `Bot` has an `RLock`. Brain threads poll `should_think()` every 50 ms and are also woken by each sync.
- `should_think`: never when the bot is not in game, is backing off after an error, or within `min_think_gap`; yes when an urgent wake time has passed (directed chat, hurt, spawned, final result, join); otherwise when there are new events and `think_interval` passed, or `idle_interval` passed with nothing happening. `wait` suppresses non-urgent thinking.
- Events consumed by a think are exactly the ones in the prompt; anything that arrived during the LLM call stays for the next turn.
- Cost guards: per-bot sliding-window `max_calls_per_minute`, a daemon-wide `global_calls_per_minute`, `max_tokens` per call, rolling `max_tokens_per_hour` per bot (using provider-reported usage). Provider errors back off 2-30 s.
- Memory is saved every 30 s and on shutdown (atomic write).

## Lua internals

- `ply.gmai` holds everything about a bot: `task`, `move` (nav state), `build`, `aim` (smoothed view angles), `props` (id -> entity), timers for jump/crouch/use/typing, `lookOverride`.
- `StartCommand` (wrapped in `pcall`, errors rate-limited in the log): clear the command, run the task (combat/follow/build), run path steering, choose a look target (combat aim > look_at > build point > person being answered > path ahead > idle glances), smooth the view angles (exponential approach, capped turn speed, tiny hand drift), convert the desired world direction to forward/side move relative to the view, add buttons.
- Path following: A* over `CNavArea`s (max 5000 expansions, step-up limit 58, drop limit 400, penalties for water/crouch/avoid), entry points lerped toward area centres, cheap string pulling via hull traces. Without a navmesh it walks straight. Stuck detection every 0.5 s: jump, crouch-jump, strafe, repath, then give up with a `stuck` result.
- Everything coming from the daemon goes through `GMAI.Dispatch` (type checks, `pcall`, dead-bot check, unknown tools rejected).

## Files

| Path | What |
|---|---|
| `addon/gmod_agents/lua/autorun/gmai_autorun.lua` | entry point, include order |
| `addon/gmod_agents/lua/gmai/sv_*.lua`, `cl_gesture.lua`, `cl_status.lua` | addon modules (see above) |
| `daemon/` | Python package, run with `python3 -m daemon` |
| `config/gmai.json` | bots, providers, limits |
| `config/personalities/*.md` | base rules + one file per personality |
| `config/blocklist.txt` | outgoing chat regex blocklist |
| `data/<bot>.json` | per-bot memory (created at runtime) |
| `tests/` | pytest suite, `sim_gmod.py` protocol simulator, `lua/` stubbed Lua tests |
