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
for _, c in ipairs({ "add", "remove", "list", "status", "do", "stopall", "cleanup", "fakechat", "killswitch", "enable" }) do
	check("daemon command " .. c, type(GMAI.Commands[c]) == "function")
end
ok = pcall(GMAI.RunCommand, "nope", { 1, "x" })
check("unknown daemon command is harmless", ok)

-- 7. dispatcher survives garbage
ok = pcall(GMAI.Dispatch, "nope")
check("dispatch garbage string", ok)
ok = pcall(GMAI.Dispatch, { tool = "walk_to", bot = "ghost" })
check("dispatch unknown bot", ok)

print(string.format("lua tests: %d passed, %d failed", passed, failures))
os.exit(failures == 0 and 0 or 1)
