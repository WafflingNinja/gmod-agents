# Lua: what is verified and what must be checked in game

The Lua addon is checked four ways:
1. Every file compiles under LuaJIT (GMod's Lua version).
2. `tests/lua/run_tests.lua` loads the whole addon against a stubbed GMod API (load order, hooks, commands, every action handler present) and runs the navmesh A* on a fake grid (walls, ledges, no-navmesh case).
3. API details were checked against the gamemode/lib Lua source shipped with GMod (read-only).
4. Live sessions on a Linux (Proton) listen server on `gm_construct`, driven through the daemon (see [LIVE_TESTING.md](LIVE_TESTING.md)).

## Verified on live GMod

Evidence is from the daemon log of those sessions (`hello`, events and action results coming back from the addon).

| Item | Notes |
|---|---|
| Lua `HTTP()` to the daemon, hello + sync loop | Works with a non-loopback address. **Under Proton, 127.0.0.1 is refused even with `-allowlocalhttp`**; hence `--host` and `garrysmod/data/gmai_daemon_url.txt`. |
| `player.CreateNextBot` (capital B) spawns bot players | The lowercase `CreateNextbot` does not exist. Needs a multiplayer game. |
| `ply:Say()` on a bot shows in chat and fires `PlayerSay` | Bot lines come back as `chat` events with `from_bot: true`. |
| `walk_to` / `follow` path following, `arrived` and `stuck` results | |
| `build` templates complete (`built ...: N props, M welds`), `spawn_prop` via `GMODSpawnProp` | Visual alignment still to be judged, see below. |
| `equip`, `attack` until `target is down`, `hurt` / `death` events | |
| `gesture` (`wave`, `dance`, ...) dispatch without "unknown gesture" | |
| `noclip on=true` | |
| Dead bots come back | The addon's status timer (`sv_bots.lua`) calls `ply:Spawn()` after ~3 s instead of relying on the base gamemode's `PlayerDeathThink`. |
| NPCs as targets | The state report lists NPCs by class name, so `ResolveTarget` accepts `npc_<class>` as well as `npc`. |
| Decorated player names | `FindPlayer` also matches with non-alphanumeric decoration stripped. |

## Verified against the GMod Lua source

| Item | Where |
|---|---|
| `GMODSpawnProp(ply, model, iSkin, strBody, tr)` exists as a global, calls `PlayerSpawnProp` (limit check via `LimitReachedProcess`), `PlayerSpawnedProp` (which does `ply:AddCount("props", e)`), the spawn effect, `undo` and `ply:AddCleanup("props", e)`; `DoPlayerEntitySpawn` only reads `tr.HitPos` / `tr.HitNormal` | `gamemodes/sandbox/gamemode/commands.lua` |
| `constraint.Weld(Ent1, Ent2, Bone1, Bone2, forcelimit, nocollide, deleteonbreak)` and `constraint.Rope(Ent1, Ent2, Bone1, Bone2, LPos1, LPos2, length, addLength, forcelimit, width, material, rigid, color)` signatures | `lua/includes/modules/constraint.lua` |
| HL2 weapons are registered in `list "Weapon"` with `Spawnable = true` | `lua/autorun/game_hl2.lua` |
| Sandbox `PlayerNoClip` returns `sbox_noclip > 0` | `gamemodes/sandbox/gamemode/shared.lua` |
| `gm_construct.nav` ships with the game | `garrysmod/maps/` |
| All 22 prop model file names exist in the game's VPK directories | `*_dir.vpk` |
| There is no Lua handler for `PLAYERANIMEVENT_CUSTOM_GESTURE` in base `GM:DoAnimationEvent`, which is why gestures use our own net message | `gamemodes/base/gamemode/animations.lua` |

## Still to check in game (visual / not covered by logs)

1. **Aim smoothness** (`sv_control.lua`). We call `cmd:SetViewAngles(ang)` and also `ply:SetEyeAngles(ang)` every tick. Check: bot turns smoothly, no jitter/snapping. If the view jitters, try removing the `ply:SetEyeAngles` line.
2. **Prop placement with an explicit angle** (`Build.SpawnProp`). Check that structures line up (towers straight, wall plates upright and side by side). Wall plates use `Angle(90, yaw, 0)`; ramp pitch `-25` should make it rise away from the bot (if it slopes into the ground, flip to `25` in `PLANS.ramp`).
3. **Navmesh height sign** (`sv_nav.lua`): `ComputeAdjacentConnectionHeightChange` positive = going up is assumed. Symptom of a sign error: bots refuse stairs/ramps but happily path off ledges.
4. **Gestures on clients** (`cl_gesture.lua`): the action succeeds server-side; check the animation is actually visible. `ACT_GMOD_GESTURE_TAUNT_ZOMBIE`, `ACT_GMOD_TAUNT_ROBOT`, `ACT_GMOD_GESTURE_BOW`, `ACT_GMOD_GESTURE_BECON`, `ACT_GMOD_TAUNT_MUSCLE` are from memory; a missing one returns "unknown gesture".
5. **Combat details** (`sv_combat.lua`): semi-auto weapons need the attack button released between shots (we toggle every tick); reload via `IN_RELOAD`. Check that the bot does not spin and reloads.
6. **Model/colour on spawn** (`sv_bots.lua`): first look is applied by a 0.1 s timer, on respawn by `PlayerSpawn` + `timer.Simple(0)`. Check bots wear the configured model/colour.
7. **Bot name collisions:** if a human already uses a bot's name, GMod may rename the bot (e.g. `alex(1)`). The daemon identifies its own chat by the configured name; avoid name clashes.
8. **Noclip flight** looks smooth (the action itself works).
9. **`HTTPRequest.headers`** with a token set (only matters when `GMAI_TOKEN` is used): a 401 means the header was not sent.
10. **Scoreboard:** nextbots show ping 0 / SteamID BOT; not hidden (would need a client scoreboard override).
11. **`constraint.HasConstraints`, `phys:IsMotionEnabled`** in the state report: harmless if wrong (only the "frozen/welded" flags).
