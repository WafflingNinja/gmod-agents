# Live test runbook

A step-by-step checklist for testing gmod-agents against a real Garry's Mod. It is written so that a person, or a coding agent working with the person at the keyboard ("the owner"), can follow it without knowing how the project was built. Background docs: `OVERVIEW.md`, `docs/SETUP.md`, `docs/PROTOCOL.md`, `docs/TOOLS.md`, `docs/LUA_UNCERTAINTIES.md`, `docs/TROUBLESHOOTING.md`.

Paths:
- `<repo>` = this project folder
- `<gmod>` = the Garry's Mod install folder (e.g. `<steam library>/steamapps/common/GarrysMod`)
- GMod console log = `<gmod>/garrysmod/console.log` (only written when the game runs with `-condebug`)
- Daemon log = `<repo>/data/daemon.log`

## 0. Ground rules (read twice)

1. **Ask the owner before launching, restarting or closing Garry's Mod.** They may be playing. Never close it yourself.
2. **Never kill processes by guessing PIDs and never use `pkill -f`.** The only process you may stop is the daemon you started, using the PID you saved when you started it.
3. Do not write anything into `<gmod>` except the one symlink in step 2, and only after the owner says OK. Reading files there (console.log) is fine. Do not edit Steam config files; launch options are set by the owner in the Steam UI.
4. Do not modify the project code while testing. Record failures with evidence (log lines, what the owner saw). If a fix is obvious, describe it in the report; do not apply it unless the owner asks.
5. No API keys until Phase C. Never print or log key values.
6. Run everything from `<repo>` (`cd <repo>`).
7. You cannot see the game screen or type into the GMod console. You drive the game through the daemon (`python3 -m daemon ctl ...`, which queues console commands for the addon), read `console.log` and `data/daemon.log`, and ask the owner to look at the screen or type chat lines when a step says **[OWNER]**.

## 1. Offline checks (no game needed)

| # | Command | Expected |
|---|---|---|
| 1.1 | `python3 -m pytest` | all passed (no network used) |
| 1.2 | `luajit tests/lua/run_tests.lua addon/gmod_agents/lua` | `lua tests: N passed, 0 failed` (skip if luajit is missing) |
| 1.3 | `python3 -m daemon check --force-provider mock` | `config OK: 4 bots ...`, exit code 0 |
| 1.4 | `python3 -m daemon check` | lists bots; real providers show `MISSING` key env vars (expected now), exit code 1 |

If 1.1 fails, stop and report: the Python side is supposed to be green.

## 2. Install the addon (ask the owner first)

Ask: "May I create a symlink in the GMod addons folder? It only adds `garrysmod/addons/gmod_agents` pointing at <repo>/addon/gmod_agents." After a yes:
```
ln -s <repo>/addon/gmod_agents <gmod>/garrysmod/addons/gmod_agents
ls <gmod>/garrysmod/addons/gmod_agents/lua/autorun/gmai_autorun.lua
```
The `ls` must print the file. If a folder with that name already exists, stop and ask.

## 3. Launch options **[OWNER]**

Ask the owner to open Steam -> Library -> Garry's Mod -> Properties -> General -> Launch Options and set:
```
-allowlocalhttp -condebug +maxplayers 8 +map gm_construct
```
Notes to pass on:
- `-allowlocalhttp` is mandatory (GMod blocks Lua HTTP to 127.0.0.1 without it).
- `-condebug` makes the game write `garrysmod/console.log`.
- `+maxplayers 8 +map gm_construct` boots straight into a multiplayer listen server (bots do not work in single player). Alternative: leave those two out and in the main menu use Start New Game -> gm_construct -> player count 8+.
- On Linux under Proton, plain arguments like the above work as-is. Only if they also use environment variables does the line need the form `VAR=1 %command% -allowlocalhttp ...`.
- Under Proton, GMod refuses HTTP to 127.0.0.1 even with `-allowlocalhttp`. There, start the daemon with `--host <LAN or VPN address>` and write `http://<that address>:27099` into `<gmod>/garrysmod/data/gmai_daemon_url.txt` (see SETUP.md). Use a token when doing this.
- Launch options only apply on a fresh game start. If the game is already running, it must be restarted (owner's decision).

## 4. Start the daemon (Phase A: external mode = no brain)

Phase A tests only the Lua mechanics. `external` means the daemon never calls a model; bots move only when you tell them to.
```
cd <repo> && mkdir -p data && (python3 -m daemon run --force-provider external --log-file data/daemon.log > data/daemon.out 2>&1 & echo $! > data/daemon.pid)
sleep 1; python3 -m daemon ctl health
```
Expected: JSON with `"ok": true`, `"gmod_connected": false`, bots alex/mira/dez/toby with `"provider": "external"`.

To stop this daemon later: `kill -INT $(cat data/daemon.pid)` (that is your own process; memory is saved on SIGINT). Check it is gone with `python3 -m daemon ctl health` (should say unreachable).

## 5. Start the game **[OWNER]**

Ask: "Can you start Garry's Mod now (or restart it so the launch options apply)?" If they agree and want you to start it, you may run `steam steam://rungameid/4000`; otherwise they start it. Wait until they say they are in gm_construct.

Then check:
```
grep -a "\[gmai\]" <gmod>/garrysmod/console.log | tail -20
python3 -m daemon ctl health
```
Expected in console.log: `[gmai] gmod-agents 0.1.0 loaded (server)` and `[gmai] connected to daemon 0.1.0, roster: ...`. Expected in health: `"gmod_connected": true`, `world.online` contains the owner's in-game name. **Write down that name, it is `<ME>` below.**

If `loaded` is missing: the symlink is not being picked up (TROUBLESHOOTING row 1; under Proton try a copy instead, ask first). If `loaded` but `daemon unreachable`: `-allowlocalhttp` missing, or (Proton) loopback blocked; use the non-loopback address from step 3 (risk R1).

## 6. Risky spots to check first

These are the unverified parts (details in `docs/LUA_UNCERTAINTIES.md`). Phase A covers them in this order:

| Risk | What could be wrong | Covered by |
|---|---|---|
| R1 | Lua `HTTP()` to 127.0.0.1 blocked / Proton networking | step 5 |
| R2 | `StartCommand` view/move control of nextbot players: bot does not turn, jitters, or slides | A3-A7 |
| R3 | `ply:Say()` on a bot not shown or not firing `PlayerSay` | A10 |
| R4 | Player model/colour not applied | A2 |
| R5 | Prop placement with angles (towers, upright wall plates, ramp slope sign) | A14 |
| R6 | Navmesh height-change sign / path quality | A4, A9 |
| R7 | Combat: firing semi-auto weapons, reload, aim | A17 |
| R8 | Gestures (net message + client gesture, ACT enums) | A12 |
| R9 | Weapon give/select timing | A16 |
| R10 | Noclip flight | A19 |

## 7. Phase A checklist (external mode)

How to run actions:
- `python3 -m daemon ctl cmd <command> [args]` queues a GMod console command (`gmai_<command>`) that runs on the next sync (<0.5 s). Its output goes to console.log.
- `python3 -m daemon ctl act <bot> <tool> key=value ...` queues a tool call exactly as a model would (validation, chat guard and typing delay apply). Failures and final results are logged in `data/daemon.log` as `result {...}`.
- `python3 -m daemon ctl state <bot>` prints what the bot's brain would see (position, task, nearby, props, Results).
- Show the console tail: `grep -a "\[gmai\]" <gmod>/garrysmod/console.log | tail -15`. Daemon tail: `tail -20 data/daemon.log`.
- Optional: ask the owner to type `gmai_debug 1` in the GMod console so every action result is also printed to console.log (results are in daemon.log either way).

For each step record PASS / FAIL / PARTIAL in the results table (section 10) with the evidence.

| # | Feature | Command(s) | Expected observable result | Where to look |
|---|---|---|---|---|
| A1 | Spawn bot | `python3 -m daemon ctl cmd add alex` | console: `[gmai] added bot alex (alex)`; health: alex `"in_game": true`; **[OWNER]** sees player "alex" appear (scoreboard / in world) | console.log, `ctl health` |
| A2 | Model + colour (R4) | **[OWNER]** look at alex | Male07 citizen model with blue player colour (not Kleiner, not error model) | owner |
| A3 | Walk (R2) | `python3 -m daemon ctl act alex walk_to target=random` | Bot turns smoothly toward the path and walks with walking animation; `ctl state alex` shows `Doing: walk_to random [walking]`, later daemon.log `result ... "msg": "arrived", "final": true`. **[OWNER]**: smooth, no jitter, no sliding sideways, legs animate | owner, daemon.log |
| A4 | Walk to player (R6) | `python3 -m daemon ctl act alex walk_to target=<ME> run=true` | Bot runs to the owner, stops ~90 units away, result `arrived`. **[OWNER]** move behind a wall first: the bot should path around it | owner, daemon.log |
| A5 | Jump | `python3 -m daemon ctl act alex jump times=3` | 3 visible jumps, ~0.5 s apart | owner |
| A6 | Crouch | `python3 -m daemon ctl act alex crouch seconds=3` | Crouches 3 s | owner |
| A7 | Look (R2) | `python3 -m daemon ctl act alex look_at target=<ME> seconds=6` | Bot turns its head/body to face the owner with an eased turn, holds ~6 s, then goes back to idle glances | owner |
| A8 | Follow + stop | `python3 -m daemon ctl act alex follow player=<ME>`, **[OWNER]** walks/runs around for 30 s incl. stairs; then `python3 -m daemon ctl act alex stop` | Bot keeps ~120 units behind, runs when the owner is far/running, looks at the owner when close, climbs stairs. After stop: stands still, result `stopped` | owner, `ctl state alex` |
| A9 | Stuck recovery (R6) | `python3 -m daemon ctl act alex walk_to target=looking` while it faces a wall, or ask owner to block it in a corner with props | Bot tries jump / crouch-jump / strafe, then gives up: daemon.log `result ... "stuck, can't get there"` within ~5 s | daemon.log |
| A10 | Chat out + typing delay (R3) | `python3 -m daemon ctl act alex say "text=hey whats up"` | The ctl reply shows `"delay": ~2-3`; the line appears in game chat as `alex: hey whats up` after that delay; bot stands still and looks at the last speaker while "typing". daemon.log has `event {"type": "chat", "from": "alex", ... "from_bot": true}` (proves PlayerSay fired for the bot) | owner, daemon.log |
| A11 | Calm guard | `python3 -m daemon ctl act alex say "text=you're trash lol"` | ctl reply `"ok": false ... "blocked: toxic while calm"`; nothing appears in chat; daemon.log `blocked say` | ctl output, daemon.log |
| A12 | Gesture (R8) | `python3 -m daemon ctl act alex gesture name=wave`, then `name=dance`, `name=salute` | Visible wave / dance / salute animation | owner |
| A13 | Spawn prop | `python3 -m daemon ctl act alex spawn_prop kind=crate`, then `kind=melon freeze=true` | Crate drops in front of the bot with the spawn effect; result `spawned #1 crate`; `ctl state alex` lists `#1 crate` | owner, daemon.log |
| A14 | Build (R5) | `python3 -m daemon ctl act alex build structure=tower`, wait ~6 s; then `structure=wall`, `structure=ramp`, `structure=fort` (move the bot between builds with walk_to random) | Props appear one by one (0.5-1 s apart) while the bot looks at each spot; result `built tower: 4 props, 3 welds`. **[OWNER]** check: tower straight & frozen; wall plates upright side by side facing the bot; ramp rises away from the bot (if it dips into the ground = ramp pitch sign wrong); fort has 4 sides and a gap | owner (ask for a screenshot description), daemon.log |
| A15 | Weld / rope / freeze / remove | `python3 -m daemon ctl act alex spawn_prop kind=plate` twice, then `ctl state alex` for the ids, then `python3 -m daemon ctl act alex weld a=#N b=#M`, `rope a=#N b=#M`, `freeze prop=all frozen=false`, `remove_prop prop=#N` | Each returns ok; bot switches to the toolgun and glances at the prop; welded props move together when the owner physguns one; rope visible; unfreeze makes props fall; removed prop disappears | owner, daemon.log |
| A16 | Equip (R9) | `python3 -m daemon ctl act alex equip weapon=smg`, then `weapon=crowbar` | Bot holds the SMG, then the crowbar; result `equipped smg` | owner, `ctl state alex` (holding ...) |
| A17 | Combat (R7) | `python3 -m daemon ctl cmd add mira`, then `python3 -m daemon ctl act alex equip weapon=pistol`, `python3 -m daemon ctl act alex attack target=mira seconds=20` | alex approaches to pistol range, strafes, fires repeated single shots, reloads, hits sometimes; mira takes damage / dies; result `target is down` or `stopped fighting`; daemon.log `event {"type": "hurt", "bot": "mira" ...}` and `death` | owner, daemon.log |
| A18 | Flee | `python3 -m daemon ctl act mira flee from=alex seconds=6` | mira runs away from alex, result `arrived` or `got away` | owner, daemon.log |
| A19 | Noclip (R10) | `python3 -m daemon ctl act alex noclip on=true`, `python3 -m daemon ctl act alex walk_to target=<ME>`, then `noclip on=false` | Bot flies to the owner (needs `sbox_noclip 1`); falls back to walking after off | owner |
| A20 | Use | Point alex at a door/button with `look_at`, then `python3 -m daemon ctl act alex use` | Result says `used <thing>`; door opens if it is usable | daemon.log |
| A21 | Kill switch | `python3 -m daemon ctl cmd killswitch` (or **[OWNER]** types `gmai_killswitch`) while alex follows someone | Bots freeze immediately; console `KILL SWITCH`; daemon.log `daemon PAUSED`; health `"paused": true`, bots `"in_game": false`; new `ctl act` calls are dropped. Then `python3 -m daemon ctl cmd enable` (arrives within ~2 s): bots move again, daemon.log `daemon resumed` | console.log, daemon.log, health |
| A22 | Remove + cleanup | `python3 -m daemon ctl cmd remove all` | Both bots leave the server; all their props disappear; health `in_game: false` | owner, health |

## 8. Phase B checklist (mock brain)

Stop the external daemon and start the mock one (bots in game stay; they reconnect automatically):
```
kill -INT $(cat data/daemon.pid); sleep 1
(python3 -m daemon run --force-provider mock --seed 1 --log-file data/daemon.log > data/daemon.out 2>&1 & echo $! > data/daemon.pid)
sleep 1; python3 -m daemon ctl health
```
The mock "model" is keyword-scripted. It reacts only to NEW chat lines, ignores lines that name a different online player, and otherwise wanders or waits. Keywords (checked in this order): provoked -> roast; `sorry`/`my bad` -> "ok fine, we're cool"; `follow` -> follow + "ok coming"; `come here` -> run to you + "omw"; `stop`; `jump`; `look at me`; `weld` (#1 to #2); `wall|tower|ramp|platform|fort|stairs|bridge` -> build; `spawn`/`prop` -> crate; `attack|kill|fight <name>` (`me` = the speaker) -> crowbar + attack; `run away` -> flee; `hi|hey|hello|yo|sup` -> greeting; a `?` -> "idk lol" etc. When hurt with no chat, it attacks the attacker.

Chat input: the best test is the owner typing in normal chat **[OWNER]**. If the owner is busy, inject a line with `python3 -m daemon ctl cmd fakechat <ME> alex follow me` (bots hear it as if `<ME>` said it; humans see it as `(test) ...`). Always use the owner's real name `<ME>` so follow/come here have a real target.

| # | Feature | Input | Expected | Where to look |
|---|---|---|---|---|
| B1 | Brain loop + idle | `python3 -m daemon ctl cmd add alex`, wait 30 s | daemon.log `[alex] decided in 0.0s: ...` lines every ~9 s (wander or wait); bot sometimes walks somewhere random, otherwise idles with natural glances (looks at nearby players, small turns, rare tiny side steps) | daemon.log, owner |
| B2 | Chat in -> move + reply | **[OWNER]** types `alex follow me` | Within ~1 s alex starts following; after a typing delay (~1-3 s) `alex: ok coming` appears in chat; daemon.log shows `event {"type": "chat" ...}`, `[alex] decided ...: follow{...}, say{...}`, `-> alex typing`, `-> alex follow`, later `-> alex say` | owner, daemon.log |
| B3 | Greeting / question | `hey alex`, then `alex what are you doing?` | Short casual reply each time after a delay | owner |
| B4 | Provoked flow | **[OWNER]** types `alex you're trash` | alex answers with a roast naming the owner (e.g. "cry about it <ME>, absolute potato"). `python3 -m daemon ctl state alex` shows `Attitude: <me>: ANNOYED (1/3) ...` | owner, ctl state |
| B5 | Escalation | `alex stfu` | Attitude goes up to PROVOKED (2/3) in `ctl state alex` (alex has temper 0.8); roasts continue | ctl state |
| B6 | Apology | `sorry alex` | `alex: ok fine, we're cool`; `ctl state alex` shows `apologised Ns ago` and no PROVOKED line; ctl act test: `python3 -m daemon ctl act alex say "text=you're trash"` is blocked again | owner, ctl |
| B7 | Calm-down by time | Insult again (`alex you suck`), do not apologise, wait `provoke_cooldown` (180 s for alex) | `ctl state alex` shows the anger decreasing (`Calms in ~Ns`), then `friendly to everyone` | ctl state |
| B8 | Multi-bot routing | `python3 -m daemon ctl cmd add mira`, then `mira build a tower` | Only mira builds (alex ignores a line naming mira); mira says "building a tower" | owner, daemon.log |
| B9 | Multi-bot personalities | `python3 -m daemon ctl cmd add all` (alex, mira, Dez, toby); wait 1 min | All 4 have different models/colours, act independently, no chat spam loop between bots | owner, daemon.log |
| B10 | Reaction to damage | **[OWNER]** hits alex with the crowbar a few times | alex fights back (`attack <ME>`), daemon.log `event {"type": "hurt" ...}` | owner, daemon.log |
| B11 | Death event + memory | Kill alex twice **[OWNER]** | daemon.log `death` events; after stopping the daemon (`kill -INT $(cat data/daemon.pid)`), `data/alex.json` shows `killed_me`, `insults`, `apologies` counters for the owner | data/alex.json |
| B12 | Join/leave | ask the owner if a second human can join (optional) | daemon.log `join` event, bots may greet | daemon.log |
| B13 | Kill switch with brain | `python3 -m daemon ctl cmd killswitch`, owner types `alex follow me` | nothing happens while disabled; after `python3 -m daemon ctl cmd enable` bots resume | owner, daemon.log |
| B14 | Cost guard stats | `python3 -m daemon ctl health` | per bot `stats.calls`, `tokens`, `rate_limited`, `blocked_says`, `errors: 0` | ctl health |

## 9. Phase C: switch to a real provider

Only after Phase A/B are mostly PASS, and only with the owner's go-ahead (this costs money).

1. The owner exports the key(s) in the shell that starts the daemon, e.g. `export DEEPSEEK_API_KEY=...` (never paste keys into files or logs). For the Claude gateway, set `providers.haiku.base_url` and `model` in `config/gmai.json` to what the gateway documents and export `GATEWAY_API_KEY`. For the local llama server, start it with tool calling enabled (`--jinja`) on 127.0.0.1:8080.
2. `python3 -m daemon check` -> the providers you will use must show `set`.
3. Restart the daemon without `--force-provider`: `kill -INT $(cat data/daemon.pid); sleep 1; (python3 -m daemon run --log-file data/daemon.log > data/daemon.out 2>&1 & echo $! > data/daemon.pid)`. To test one provider at a time: `--force-provider deepseek` (every bot uses it).
4. Repeat B2-B10 with free-form chat. Watch `decided in X.Xs` latency, `provider error` lines and `stats.tokens` in health. Note anything that sounds robotic, too long, or breaks the attitude rules (toxic while calm, slurs, toxic at the wrong person).

## 10. Results template

Copy into your report and fill in.

| # | Result (PASS/FAIL/PARTIAL/SKIP) | Evidence (log line / what owner saw) | Notes |
|---|---|---|---|
| 1.1 pytest | | | |
| 1.2 lua tests | | | |
| 1.3/1.4 check | | | |
| 5 addon loaded + connected (R1) | | | |
| A1 spawn | | | |
| A2 model/colour | | | |
| A3 walk | | | |
| A4 walk to player | | | |
| A5 jump | | | |
| A6 crouch | | | |
| A7 look | | | |
| A8 follow/stop | | | |
| A9 stuck recovery | | | |
| A10 chat out + delay | | | |
| A11 calm guard | | | |
| A12 gestures | | | |
| A13 spawn prop | | | |
| A14 build | | | |
| A15 weld/rope/freeze/remove | | | |
| A16 equip | | | |
| A17 combat | | | |
| A18 flee | | | |
| A19 noclip | | | |
| A20 use | | | |
| A21 kill switch | | | |
| A22 remove/cleanup | | | |
| B1-B14 | (one row each) | | |
| C (provider name) | | | |

## 11. What to report back

- The filled table.
- For every FAIL/PARTIAL: the exact command, the relevant 5-20 lines from `console.log` (`grep -a "\[gmai\]\|Lua Error\|gmai/" console.log`) and `data/daemon.log`, and what the owner saw.
- Any Lua errors in console.log (search for `[ERROR]`, `lua/gmai/`), with the first occurrence in full.
- Which of R1-R10 are confirmed OK and which are broken.
- Subjective notes from the owner: does the movement/aim look human? chat timing? anything uncanny?
- Phase C: provider used, typical `decided in` latency, tokens per minute per bot (from health), quality of chat.

## 12. Reading the logs

- **console.log** (`<gmod>/garrysmod/console.log`, needs `-condebug`): append-only, grows across sessions. Useful: `grep -a "\[gmai\]" console.log | tail -50`; Lua errors: `grep -a -n "lua/gmai\|\[ERROR\]" console.log | tail`. `gmai_debug 1` (typed in console by the owner) logs every action result; `gmai_debug 2` plus `developer 1` draws bot paths in the world.
- **data/daemon.log**: `event {...}` = what GMod sent; `[bot] decided in Ns: tool{args}, ...` = model decisions; `-> bot tool {args}` = action delivered to GMod; `-> command ...` = admin commands delivered; `result {...}` = failures and final results from Lua; `blocked say` = toxicity guard; `provider error` = API problems; `daemon PAUSED/resumed`. Start the daemon with `-v` to also log every prompt (verbose).
- **ctl helpers**: `python3 -m daemon ctl health` (connection, per-bot stats, last_error), `python3 -m daemon ctl state <bot>` (exactly what the brain sees, including Attitude and Results).

## 13. Clean up at the end

- `python3 -m daemon ctl cmd remove all` (bots and their props leave).
- Stop the daemon: `kill -INT $(cat data/daemon.pid)`.
- Ask the owner whether to keep the symlink and launch options. To remove the addon: `rm <gmod>/garrysmod/addons/gmod_agents` (removes only the link; ask first).
- Do not close the game; tell the owner you are done.
