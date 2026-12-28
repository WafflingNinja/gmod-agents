-- Minimal fake GMod API, just enough to load the addon and run pure logic under LuaJIT.
-- This does NOT prove in-game behaviour; it catches syntax, load-order and nil-call bugs.
local calls = {}
STUB_CALLS = calls

local stubmt = {}
local function stub(name)
	return setmetatable({ __name = name }, stubmt)
end
stubmt.__index = function(t, k) return stub(t.__name .. "." .. tostring(k)) end
stubmt.__call = function(t, ...) calls[#calls + 1] = t.__name return nil end

-- Vector / Angle (only what the tested code needs)
local V = {}
V.__index = V
function Vector(x, y, z) return setmetatable({ x = x or 0, y = y or 0, z = z or 0 }, V) end
V.__add = function(a, b) return Vector(a.x + b.x, a.y + b.y, a.z + b.z) end
V.__sub = function(a, b) return Vector(a.x - b.x, a.y - b.y, a.z - b.z) end
V.__mul = function(a, b)
	if type(a) == "number" then a, b = b, a end
	return Vector(a.x * b, a.y * b, a.z * b)
end
V.__eq = function(a, b) return a.x == b.x and a.y == b.y and a.z == b.z end
function V:Length() return math.sqrt(self.x ^ 2 + self.y ^ 2 + self.z ^ 2) end
function V:Length2D() return math.sqrt(self.x ^ 2 + self.y ^ 2) end
function V:Distance(o) return (self - o):Length() end
function V:DistToSqr(o) local d = self - o return d.x ^ 2 + d.y ^ 2 + d.z ^ 2 end
function LerpVector(f, a, b) return a + (b - a) * f end
vector_origin = Vector(0, 0, 0)
function Angle(p, y, r) return { p = p or 0, y = y or 0, r = r or 0 } end
function Color(r, g, b) return { r = r, g = g, b = b } end
color_white = Color(255, 255, 255)

function IsValid(x) return x ~= nil and x ~= false and (type(x) ~= "table" or x.valid ~= false) end
function isstring(x) return type(x) == "string" end
function CurTime() return os.clock() end
function FrameTime() return 0.015 end
function CreateConVar(name, default)
	return { GetBool = function() return default ~= "0" and default ~= "" end,
		GetInt = function() return tonumber(default) or 0 end,
		GetFloat = function() return tonumber(default) or 0 end,
		GetString = function() return default end,
		SetString = function(_, v) default = v end }
end
function MsgC(...) end
function include(path) dofile(ADDON_LUA .. "/" .. path) end
function AddCSLuaFile() end
SERVER, CLIENT = true, false
FCVAR_ARCHIVE, FCVAR_PROTECTED = 128, 32

string.Trim = function(s) return (s:gsub("^%s+", ""):gsub("%s+$", "")) end
string.TrimRight = function(s, c) return (s:gsub("/+$", "")) end
table.Count = function(t) local n = 0 for _ in pairs(t) do n = n + 1 end return n end
table.GetKeys = function(t) local k = {} for key in pairs(t) do k[#k + 1] = key end return k end
math.Clamp = function(v, lo, hi) return math.max(lo, math.min(hi, v)) end
math.Rand = function(a, b) return a + (b - a) * math.random() end

hook = { list = {} }
function hook.Add(ev, name, fn) hook.list[ev] = hook.list[ev] or {} hook.list[ev][name] = fn end
function hook.Remove(ev, name) if hook.list[ev] then hook.list[ev][name] = nil end end
function hook.Run() return nil end

timer = { created = {} }
function timer.Create(name, delay, reps, fn) timer.created[name] = fn end
function timer.Simple() end
function timer.Adjust() end
cvars = { AddChangeCallback = function() end }
concommand = { cmds = {} }
function concommand.Add(name, fn) concommand.cmds[name] = fn end
util = stub("util")
file = { Read = function() return nil end }
navmesh = {}

-- everything else (net, player, ents, constraint, undo, ...) is a recording stub
setmetatable(_G, { __index = function(_, k) return stub(k) end })
