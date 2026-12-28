-- Run with: luajit tests/lua/run_tests.lua <path to addon/gmod_agents/lua>
ADDON_LUA = arg[1]
dofile(arg[0]:gsub("run_tests%.lua$", "stub_gmod.lua"))

local failures, passed = 0, 0
local function check(name, cond, detail)
	if cond then passed = passed + 1 else failures = failures + 1 print("FAIL " .. name .. " " .. tostring(detail or "")) end
end

-- 1. whole addon loads in the right order
local ok, err = pcall(dofile, ADDON_LUA .. "/autorun/gmai_autorun.lua")
check("addon loads", ok, err)

-- 2. expected hooks, commands, timer exist
for _, ev in ipairs({ "StartCommand", "PlayerSay", "PlayerDeath", "EntityTakeDamage", "PlayerSpawn", "PlayerDisconnected", "PlayerInitialSpawn" }) do
	check("hook " .. ev, hook.list[ev] and next(hook.list[ev]) ~= nil)
end
for _, c in ipairs({ "gmai_add", "gmai_remove", "gmai_list", "gmai_status", "gmai_do", "gmai_killswitch", "gmai_cleanup", "gmai_stopall", "gmai_reconnect", "gmai_enable", "gmai_fakechat" }) do
	check("command " .. c, concommand.cmds[c] ~= nil)
end
check("sync timer", timer.created["gmai_sync"] ~= nil)

-- 3. every daemon tool that reaches Lua has a handler
local daemonTools = { "walk_to", "follow", "stop", "look_at", "jump", "crouch", "say", "gesture", "spawn_prop", "build",
	"weld", "rope", "freeze", "remove_prop", "equip", "attack", "flee", "use", "noclip", "typing" }
for _, t in ipairs(daemonTools) do check("action " .. t, type(GMAI.Actions[t]) == "function") end

-- 4. pure helpers
local v = GMAI.ParseVec("10, -20.5, 30")
check("ParseVec", v and v.x == 10 and v.y == -20.5 and v.z == 30)
check("ParseVec rejects", GMAI.ParseVec("bob") == nil)
check("prop table", GMAI.PROPS.crate and GMAI.PROP_SHORT[string.lower(GMAI.PROPS.crate)] == "crate")
check("weapon table", GMAI.WEAPONS.smg == "weapon_smg1" and GMAI.WEAPON_SHORT.weapon_smg1 == "smg")

-- 5. A* on a fake 6x6 grid navmesh with a wall and a too-high ledge
local SIZE, areas = 100, {}
local function key(x, y) return x .. ":" .. y end
local A = {}
A.__index = A
local nextId = 1
for x = 0, 5 do
	for y = 0, 5 do
		local a = setmetatable({ x = x, y = y, z = 0, id = nextId }, A)
		nextId = nextId + 1
		areas[key(x, y)] = a
	end
end
-- wall: column x=3 blocked except y=5
for y = 0, 4 do areas[key(3, y)] = nil end
-- ledge: area (1,0) is 100 units up -> unreachable from below
areas[key(1, 0)].z = 100
function A:GetCenter() return Vector(self.x * SIZE + 50, self.y * SIZE + 50, self.z) end
function A:GetID() return self.id end
function A:IsUnderwater() return false end
function A:HasAttributes() return false end
function A:GetClosestPointOnArea(p)
	local c = self:GetCenter()
	return Vector(math.Clamp(p.x, c.x - 50, c.x + 50), math.Clamp(p.y, c.y - 50, c.y + 50), self.z)
end
function A:GetAdjacentAreas()
	local out = {}
	for _, d in ipairs({ { 1, 0 }, { -1, 0 }, { 0, 1 }, { 0, -1 } }) do
		local n = areas[key(self.x + d[1], self.y + d[2])]
		if n then out[#out + 1] = n end
	end
	return out
end
function A:ComputeAdjacentConnectionHeightChange(o) return o.z - self.z end
navmesh.IsLoaded = function() return true end
navmesh.GetNavAreaCount = function() return 35 end
navmesh.GetNearestNavArea = function(pos)
	return areas[key(math.floor(pos.x / SIZE), math.floor(pos.y / SIZE))]
end

local path, why = GMAI.Nav.FindPath(Vector(50, 50, 0), Vector(550, 50, 0))
check("path found", path ~= nil, why)
if path then
	local crossedGap, touchedLedge = false, false
	for _, wp in ipairs(path) do
		local gx, gy = math.floor(wp.pos.x / SIZE), math.floor(wp.pos.y / SIZE)
		if gx == 3 then crossedGap = crossedGap or gy == 5 end
		if gx == 3 and gy ~= 5 then check("path avoids wall", false, gx .. "," .. gy) end
		if gx == 1 and gy == 0 then touchedLedge = true end
	end
	check("path goes through the gap", crossedGap)
	check("path avoids the ledge", not touchedLedge)
	check("path ends at goal", path[#path].pos == Vector(550, 50, 0))
end
local _, why2 = GMAI.Nav.FindPath(Vector(50, 50, 0), Vector(150, 50, 100))
check("unreachable ledge has no path", why2 == "no path", why2)
navmesh.IsLoaded = function() return false end
local p3, why3 = GMAI.Nav.FindPath(Vector(0, 0, 0), Vector(1, 1, 1))
check("no navmesh reported", p3 == nil and why3 == "no navmesh")

-- 6. every daemon admin command maps to a Lua command
for _, c in ipairs({ "add", "remove", "list", "status", "do", "stopall", "cleanup", "fakechat", "killswitch", "enable", "map" }) do
	check("daemon command " .. c, type(GMAI.Commands[c]) == "function")
end
ok = pcall(GMAI.RunCommand, "nope", { 1, "x" })
check("unknown daemon command is harmless", ok)

-- 7. dispatcher survives garbage
ok = pcall(GMAI.Dispatch, "nope")
check("dispatch garbage string", ok)
ok = pcall(GMAI.Dispatch, { tool = "walk_to", bot = "ghost" })
check("dispatch unknown bot", ok)

-- 8. shared token: read from the data file, never pushed through a convar (GMod reads some hex as numbers)
local files = { ["gmai_token.txt"] = "gmai_abc\n", ["gmai_daemon_url.txt"] = "http://192.0.2.7:27099\n" }
file.Read = function(name) return files[name] end
GMAI.ReadFiles()
check("token from file", GMAI.Token() == "gmai_abc", GMAI.Token())
check("token not in convar", GMAI.cv.token:GetString() == "")
check("url from file", GMAI.cv.url:GetString() == "http://192.0.2.7:27099")
files["gmai_token.txt"] = "gmai_new"

-- 9. hello re-reads the files and says whether the addon was just loaded; failed syncs keep results
local sent
HTTP = function(req) sent = req return true end
util.TableToJSON = function(t) return t end
util.JSONToTable = function(t) return t end
game = { GetMap = function() return "m" end, MaxPlayers = function() return 8 end, SinglePlayer = function() return false end }
player = { GetAll = function() return {} end }
GetHostName = function() return "h" end
GMAI.Bridge.Hello()
check("hello uses the new token", sent.headers["X-GMAI-Token"] == "gmai_new")
check("first hello is fresh", sent.body.fresh == true)
sent.failed("down")
GMAI.Bridge.Hello()
check("still fresh after a failed hello", sent.body.fresh == true)
sent.success(200, { ok = true, roster = {} })
GMAI.Bridge.Hello()
check("later hello is not fresh", sent.body.fresh == false)
sent.success(200, { ok = true, roster = {} })
GMAI.pendingResults = { { id = "a1" } }
GMAI.Bridge.Sync()
check("sync reports kill switch state", sent.body.enabled == true)
sent.failed("down")
check("results survive a failed sync", #GMAI.pendingResults == 1 and GMAI.pendingResults[1].id == "a1")

-- 10. following survives a respawn, other tasks do not
local friend = { valid = true }
local ply = { gmai = { id = "alex", task = { type = "follow", ent = friend } } }
hook.list.PlayerSpawn.gmai_spawn(ply)
check("follow survives respawn", ply.gmai.task.type == "follow")
ply.gmai.task = { type = "walk_to" }
hook.list.PlayerSpawn.gmai_spawn(ply)
check("walk_to ends on respawn", ply.gmai.task.type == "idle")

-- 11. chat: the string that is checked is the string that is sent
local said
local speaker = { gmai = {}, Say = function(_, t) said = t end }
for _, t in ipairs({ "\1!kick bob", " /ban bob", "\n\t!x", " " }) do
	said = nil
	local okSay = GMAI.Actions.say(speaker, speaker.gmai, {}, { text = t })
	check("chat command refused", okSay == false and said == nil, said)
end
GMAI.Actions.say(speaker, speaker.gmai, {}, { text = " hey\nyou " })
check("chat is cleaned", said == "hey you", said)

-- 12. map change: only installed maps, nothing else reaches the console
local ran = {}
game.ConsoleCommand = function(c) ran[#ran + 1] = c end
file.Exists = function(p) return p == "maps/gm_ok.bsp" end
GMAI.RunCommand("map", { "gm_ok; quit" })
GMAI.RunCommand("map", { "gm_missing" })
GMAI.RunCommand("map", {})
check("bad maps refused", #ran == 0, ran[1])
GMAI.RunCommand("map", { "gm_ok" })
check("map changes", #ran == 1 and ran[1] == "changelevel gm_ok\n", ran[1])

-- 13. free designs: written by a model, so bad parts are skipped and numbers clamped
local steps, skipped = GMAI.Build.ParseDesign("block_big 0 0 0 0 0 0 red; cone 0, 0, 47; nonsense 1 2 3; block x 0 0; sphere 99999 nan 5 0 0 0 blue;")
check("design keeps good parts", #steps == 3 and skipped == 2, #steps .. "/" .. skipped)
check("design colors", steps[1].color ~= nil and steps[2].color == nil and steps[3].color ~= nil)
check("design clamps", steps[3].off.x == 600 and steps[3].off.y == 0, steps[3].off.x)
check("design junk", #GMAI.Build.ParseDesign(nil) == 0)
check("design part limit", #GMAI.Build.ParseDesign(string.rep("block 0 0 0;", 500)) == 100)

-- 14. a running build is not thrown away by the next idea
local id = "builder"
local builder = { gmai = { id = id, task = { type = "build" }, build = { steps = {}, i = 1 } },
	Alive = function() return true end, Nick = function() return id end }
GMAI.bots[id] = builder
local before = builder.gmai.task
GMAI.Dispatch({ id = "b1", bot = id, tool = "follow", args = { player = "nobody" } })
local r = GMAI.pendingResults[#GMAI.pendingResults]
check("follow waits for the build", r and r.ok == false and string.find(r.msg, "still building") ~= nil and builder.gmai.task == before, r and r.msg)
GMAI.bots[id] = nil

print(string.format("lua tests: %d passed, %d failed", passed, failures))
os.exit(failures == 0 and 0 or 1)
