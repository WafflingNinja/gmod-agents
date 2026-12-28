# Tools the model can call

The same tool list is used by every provider (OpenAI-compatible APIs get it as `tools`, the `opencode`/`claude` CLI providers get it written into the prompt and must answer with a JSON list of calls, the mock provider gets it too, and the MCP server exposes it plus `get_state`). Source of truth: `daemon/tools.py`. A test (`tests/test_lua.py`) fails if the Python tool list and the Lua handlers in `sv_actions.lua` drift apart.

`*` = required. "Runs in" says whether the tool is handled by the GMod addon (Lua) or inside the daemon.

| Tool | Runs in | Arguments | What it does |
|---|---|---|---|
| `walk_to` | Lua | `target`* string<br>`run` boolean | Walk (or run) to a target and stop there. |
| `follow` | Lua | `player`* string<br>`distance` number (40..800) | Keep following a player until told otherwise. |
| `stop` | Lua | - | Stop moving/following/attacking/building. Stand still. |
| `look_at` | Lua | `target`* string<br>`seconds` number (0.5..30) | Turn to look at a target for a few seconds. |
| `jump` | Lua | `times` integer (1..5) | Jump (optionally several times). |
| `crouch` | Lua | `seconds` number (0.2..10) | Crouch for some seconds. |
| `say` | Lua | `text`* string<br>`team` boolean | Type a message in the in-game text chat. Short, casual, like a real player. |
| `gesture` | Lua | `name`* one of: wave, agree, disagree, laugh, salute, cheer, dance, bow, becon, robot, zombie, muscle | Play an emote / taunt animation. |
| `spawn_prop` | Lua | `kind`* one of: crate, barrel, blue_barrel, chair, table, couch, fridge, door, melon, tire, plate_small, plate, plate_big, plate_long, block, block_big, wedge, pipe, lamp, bathtub, dumpster, car<br>`near` string<br>`freeze` boolean | Spawn one prop where you are looking (or near a target). |
| `build_design` | Lua | `name`* string<br>`parts`* `kind x y z pitch yaw roll color; ...` | Build anything the model designs itself, up to 100 welded, draggable parts (limited by `gmai_max_props`). |
| `build` | Lua | `structure`* one of: wall, tower, ramp, platform, fort, stairs, bridge, tnt_box<br>`size` integer (1..4) | Build a small structure in front of you, prop by prop (takes a few seconds). |
| `weld` | Lua | `a`* string<br>`b`* string | Weld two of your props together ('#A', '#B'). `b` may be `world`. |
| `rope` | Lua | `a`* string<br>`b`* string<br>`slack` number (0..300) | Tie a rope between two of your props. |
| `freeze` | Lua | `prop`* string<br>`frozen` boolean | Freeze (or unfreeze) one of your props, or 'all'. |
| `remove_prop` | Lua | `prop`* string | Remove one of your props ('#N') or 'all' of them. |
| `equip` | Lua | `weapon`* one of: physgun, toolgun, camera, crowbar, stunstick, pistol, 357, smg, ar2, shotgun, crossbow, rpg, grenade, slam, fists, gravgun | Switch to a weapon (spawns it for you if you don't have it). |
| `attack` | Lua | `target`* string<br>`seconds` number (1..60) | Fight a player or NPC with your current weapon for a while. `target`: player name, `npc`, or an NPC class like `npc_zombie`. |
| `flee` | Lua | `from`* string<br>`seconds` number (1..30) | Run away from someone. |
| `use` | Lua | - | Press USE (E) on what you are looking at (buttons, doors, seats). |
| `noclip` | Lua | `on`* boolean | Toggle noclip flying (if the server allows it). |
| `wait` | daemon | `seconds` number (1..60) | Do nothing new for a few seconds (keep current activity). |
| `remember` | daemon | `note`* string<br>`player` string | Save a short note to your long-term memory (about a player or event). |
| `set_attitude` | daemon | `player`* string<br>`attitude`* one of: calm, provoked | Record how you feel about a player. |

MCP only: `get_state` (no args) returns the same text report the LLM brains get, and consumes the "NEW since last look" events.

Internal (daemon -> Lua, never offered to the model):
- `typing {seconds}` - sent the moment a `say` is decided, so the bot stops and looks at whoever it is answering while "typing".
- `thinking {on}` - sent before and after each LLM call; shows "thinking..." in the overhead label (capped at 30 s in Lua).

The overhead label (`cl_status.lua`) shows each bot's task on the first line and thinking/typing or the last final result (`[ok] ...` / `[fail] ...`, 8 s) on the second.

## Target strings

`walk_to.target`, `look_at.target`, `spawn_prop.near`, `attack.target`, `flee.from` accept:

| Form | Meaning |
|---|---|
| `Bob`, `bo` | Player by name: exact, then prefix, then substring match (case-insensitive); then the same with decoration symbols stripped (`bob` finds `~*Bob*~`) |
| `#3` or `3` | One of the bot's own props (ids come from the "Your props" line) |
| `120,-340,64` | World coordinates |
| `looking` / `there` | Whatever the bot is aiming at |
| `random` / `wander` | A random reachable spot within ~900 units (navmesh) |
| `npc` | Nearest living NPC (attack / look_at / walk_to) |
| `npc_zombie` | Nearest living NPC of that class (the state report lists NPCs by class name) |

## Semantics

**Validation.** The daemon validates every call before it reaches Lua (`daemon/tools.py: validate`): missing required args and bad enum values are rejected and reported back to the model in the next turn as `Results: tool -> FAILED: ...`. Numbers are clamped to their range, numeric strings and `"true"/"false"` are coerced, unknown extra args are dropped (light models invent them). At most 5 tool calls per turn are used.

**Results.** Lua reports results for each action: `ok`, `msg`, and `final`. Long-running actions (`walk_to`, `follow`, `attack`, `flee`, `build`) first report a non-final "started" result, then a final one (`arrived`, `stuck, can't get there`, `target is down`, `built tower: 4 props, 3 welds`...). A final result wakes the bot's brain early so it can pick the next thing to do, except successful one-shots that need no follow-up (`say`, `look_at`, `gesture`, `jump`, `crouch`, `equip`, `freeze`; `QUIET_TOOLS` in `daemon/brain.py`). Starting a new movement task interrupts the old one (`interrupted by ...`).

**Tasks.** A bot has one main task at a time: idle, walk_to, follow, attack, flee, build. `look_at`, `jump`, `crouch`, `use`, `gesture`, `say`, `equip` and prop edits are one-shots that do not cancel the main task. `stop` cancels everything.

**say.** Text goes through the toxicity guard (blocked if it is insulting while the bot is calm toward everyone, or if it matches `config/blocklist.txt`), is split into at most 3 short lines (<=110 chars), and each line is released after a human typing delay. A bot that spoke less than 12 s ago may not speak again unless a human has said something since (`SAY_GAP`); the model is told "you just spoke". Lua also rate-limits chat to 3 lines per 5 s per bot.

**Props.** Spawning goes through sandbox's own `GMODSpawnProp`, so `sbox_maxprops`, prop-protection hooks, undo, cleanup and the spawn effect behave exactly like a human player. On top of that each bot is capped by `gmai_max_props`. Bots can only weld/rope/freeze/remove their own props.

**build.** Structures are built one prop every 0.45-1.0 s while the bot looks at each placement point; at the end the pieces are welded and frozen. Sizes: `tower` (2+size blocks), `wall` (size+1 plates wide), `ramp`, `platform` (size x size on 4 legs), `stairs`, `fort` (4 walls with a door gap), `bridge`.

**attack.** Picks/keeps a real weapon (switches away from physgun/toolgun, gives a crowbar if it has nothing), approaches to the weapon's range on the navmesh, strafes, aims with skill-based error (`aim_skill` per bot), fires only when roughly on target and in line of sight, reloads. Refused when `gmai_allow_combat 0`.

**equip.** Gives the weapon like the spawn menu would (respects `PlayerGiveSWEP` and admin-only flags) plus a bit of ammo.

**noclip.** Needs `gmai_allow_noclip 1` and whatever the gamemode's `PlayerNoClip` hook says (sandbox: `sbox_noclip`). While noclipping, `walk_to` flies straight at the target.

**wait / remember / set_attitude.** Never reach Lua. `wait` suppresses non-urgent thinking for N seconds (chat to the bot still wakes it). `remember` stores a note in `data/<bot>.json`. `set_attitude` lets the model correct the provoked state (see PERSONALITY.md).
