-- Shared server state, convars and helpers.
GMAI = GMAI or {}
GMAI.VERSION = "0.2.0"
GMAI.bots = GMAI.bots or {}       -- bot id -> Player
GMAI.roster = GMAI.roster or {}   -- bot id -> {id,name,model,color,aim_skill} from daemon

local cv = {}
GMAI.cv = cv
cv.enabled    = CreateConVar("gmai_enabled", "1", FCVAR_ARCHIVE, "Kill switch. 0 = all AI bots freeze and stop acting; the daemon is paused (polled every 2 s only for admin commands).", 0, 1)
cv.url        = CreateConVar("gmai_daemon_url", "http://127.0.0.1:27099", FCVAR_ARCHIVE + FCVAR_PROTECTED, "Base URL of the gmod-agents daemon.")
cv.token      = CreateConVar("gmai_token", "", FCVAR_ARCHIVE + FCVAR_PROTECTED, "Shared secret sent as X-GMAI-Token (must match the daemon's token env var). Empty = none.")
cv.poll       = CreateConVar("gmai_poll_interval", "0.3", FCVAR_ARCHIVE, "Seconds between syncs with the daemon.", 0.1, 5)
cv.max_props  = CreateConVar("gmai_max_props", "40", FCVAR_ARCHIVE, "Max props each AI bot may own (on top of sbox_maxprops).", 0, 300)
cv.build      = CreateConVar("gmai_allow_build", "1", FCVAR_ARCHIVE, "Allow AI bots to spawn props / weld / rope.", 0, 1)
cv.combat     = CreateConVar("gmai_allow_combat", "1", FCVAR_ARCHIVE, "Allow AI bots to attack players / NPCs.", 0, 1)
cv.noclip     = CreateConVar("gmai_allow_noclip", "1", FCVAR_ARCHIVE, "Allow AI bots to noclip (still needs sbox_noclip).", 0, 1)
cv.radius     = CreateConVar("gmai_sense_radius", "2500", FCVAR_ARCHIVE, "How far bots 'see' players/NPCs for the state report.", 200, 20000)
cv.autoadd    = CreateConVar("gmai_autoadd", "", FCVAR_ARCHIVE, "Comma-separated bot ids to add automatically once the daemon answers.")

local function readData(name)
	local s = string.Trim(file.Read(name, "DATA") or "")
	return s ~= "" and s or nil
end

-- data/gmai_daemon_url.txt and gmai_token.txt are written by the setup GUI. They win over the convars and are
-- read again before every hello, so a new address or token works without a map change.
-- The token stays out of its convar: GMod parses values like "12e34..." as numbers, clamps them and prints them.
local fileToken
function GMAI.ReadFiles()
	local url = readData("gmai_daemon_url.txt")
	if url and url ~= cv.url:GetString() then cv.url:SetString(url) end
	fileToken = readData("gmai_token.txt")
	if fileToken and cv.token:GetString() ~= "" then cv.token:SetString("") end -- drop a copy saved by 0.1.0
end

function GMAI.Token()
	return fileToken or cv.token:GetString()
end
GMAI.ReadFiles()
cv.debug      = CreateConVar("gmai_debug", "0", FCVAR_ARCHIVE, "1 = verbose logging, 2 = also draw paths with debugoverlay.", 0, 2)

function GMAI.Enabled()
	return cv.enabled:GetBool()
end

function GMAI.Log(fmt, ...)
	MsgC(Color(120, 220, 120), "[gmai] ", color_white, string.format(fmt, ...) .. "\n")
end

function GMAI.Debug(fmt, ...)
	if cv.debug:GetInt() > 0 then GMAI.Log(fmt, ...) end
end

function GMAI.IsBot(ply)
	return IsValid(ply) and ply.gmai ~= nil
end

function GMAI.IsAdmin(ply)
	if not IsValid(ply) then return true end -- server console
	return ply:IsSuperAdmin() or ply:IsListenServerHost()
end

-- ---------------------------------------------------------------- names
GMAI.WEAPONS = {
	physgun = "weapon_physgun", toolgun = "gmod_tool", camera = "gmod_camera",
	crowbar = "weapon_crowbar", stunstick = "weapon_stunstick", pistol = "weapon_pistol",
	["357"] = "weapon_357", smg = "weapon_smg1", ar2 = "weapon_ar2", shotgun = "weapon_shotgun",
	crossbow = "weapon_crossbow", rpg = "weapon_rpg", grenade = "weapon_frag", slam = "weapon_slam",
	fists = "weapon_fists", gravgun = "weapon_physcannon", ak47 = "m9k_ak47",
}
GMAI.WEAPON_SHORT = {}
for k, v in pairs(GMAI.WEAPONS) do GMAI.WEAPON_SHORT[v] = k end

GMAI.AMMO = {
	weapon_pistol = { "Pistol", 72 }, weapon_357 = { "357", 18 }, weapon_smg1 = { "SMG1", 135 },
	weapon_ar2 = { "AR2", 90 }, weapon_shotgun = { "Buckshot", 30 }, weapon_crossbow = { "XBowBolt", 10 },
	weapon_rpg = { "RPG_Round", 3 }, weapon_frag = { "Grenade", 3 }, weapon_slam = { "slam", 3 },
	m9k_ak47 = { "ar2", 120 },
}

-- melee range or preferred fighting distance per weapon
GMAI.WEAPON_RANGE = {
	weapon_crowbar = 60, weapon_stunstick = 60, weapon_fists = 50,
	weapon_shotgun = 250, weapon_pistol = 500, weapon_357 = 700, weapon_smg1 = 450,
	weapon_ar2 = 650, weapon_crossbow = 1200, weapon_rpg = 900, weapon_frag = 500, m9k_ak47 = 650,
}

GMAI.PROPS = {
	crate = "models/props_junk/wood_crate001a.mdl",
	barrel = "models/props_c17/oildrum001.mdl",
	blue_barrel = "models/props_borealis/bluebarrel001.mdl",
	chair = "models/props_c17/FurnitureChair001a.mdl",
	table = "models/props_c17/FurnitureTable002a.mdl",
	couch = "models/props_c17/FurnitureCouch002a.mdl",
	fridge = "models/props_c17/FurnitureFridge001a.mdl",
	door = "models/props_c17/door01_left.mdl",
	melon = "models/props_junk/watermelon01.mdl",
	tire = "models/props_vehicles/carparts_tire01a.mdl",
	plate_small = "models/hunter/plates/plate1x1.mdl",
	plate = "models/hunter/plates/plate2x2.mdl",
	plate_big = "models/hunter/plates/plate4x4.mdl",
	plate_long = "models/hunter/plates/plate1x4.mdl",
	block = "models/hunter/blocks/cube05x05x05.mdl",
	block_big = "models/hunter/blocks/cube1x1x1.mdl",
	wedge = "models/hunter/triangles/1x1x1.mdl",
	pipe = "models/props_canal/mattpipe.mdl",
	lamp = "models/props_c17/lamp001a.mdl",
	bathtub = "models/props_interiors/BathTub01a.mdl",
	dumpster = "models/props_junk/TrashDumpster01a.mdl",
	car = "models/props_vehicles/car002a_physics.mdl",
	tnt = "models/dynamite/dynamite.mdl",
	cube_tiny = "models/hunter/blocks/cube025x025x025.mdl",
	beam = "models/hunter/blocks/cube025x2x025.mdl",
	slab = "models/hunter/blocks/cube1x2x1.mdl",
	sphere = "models/hunter/misc/sphere1x1.mdl",
	cone = "models/hunter/misc/cone1x1.mdl",
	disc = "models/hunter/tubes/circle2x2.mdl",
	tube = "models/hunter/tubes/tube1x1x2.mdl",
}
GMAI.PROP_SHORT = {}
for k, v in pairs(GMAI.PROPS) do GMAI.PROP_SHORT[string.lower(v)] = k end

function GMAI.PropKind(ent)
	if not IsValid(ent) then return "?" end
	local mdl = string.lower(ent:GetModel() or "")
	return GMAI.PROP_SHORT[mdl] or string.match(mdl, "([^/]+)%.mdl$") or ent:GetClass()
end

-- ---------------------------------------------------------------- lookups
-- Names may contain decoration ("~*Bob*~"): also match with everything but letters/digits stripped.
local function plain(s) return string.lower((string.gsub(s, "[^%w]", ""))) end

function GMAI.FindPlayer(name)
	if not isstring(name) or name == "" then return nil end
	local q, pq = string.lower(name), plain(name)
	local prefix, sub, pprefix, psub
	for _, p in ipairs(player.GetAll()) do
		local n = string.lower(p:Nick())
		if n == q then return p end
		if not prefix and string.sub(n, 1, #q) == q then prefix = p end
		if not sub and string.find(n, q, 1, true) then sub = p end
		if pq ~= "" then
			local pn = plain(p:Nick())
			if pn == pq then pprefix = pprefix or p end
			if not psub and string.find(pn, pq, 1, true) then psub = p end
		end
	end
	return prefix or sub or pprefix or psub
end

function GMAI.ParseVec(s)
	if not isstring(s) then return nil end
	local x, y, z = string.match(s, "^%s*(%-?[%d%.]+)%s*[, ]%s*(%-?[%d%.]+)%s*[, ]%s*(%-?[%d%.]+)%s*$")
	if not x then return nil end
	return Vector(tonumber(x), tonumber(y), tonumber(z))
end

function GMAI.NearestNPC(ply, radius)
	local best, bestD = nil, (radius or 3000) ^ 2
	for _, e in ipairs(ents.FindInSphere(ply:GetPos(), radius or 3000)) do
		if IsValid(e) and e:IsNPC() and e:Health() > 0 then
			local d = e:GetPos():DistToSqr(ply:GetPos())
			if d < bestD then best, bestD = e, d end
		end
	end
	return best
end

-- A random reachable spot near the bot (navmesh if present).
function GMAI.RandomSpot(ply, radius)
	radius = radius or 900
	local areas = navmesh.Find(ply:GetPos(), radius, 120, 120)
	if areas and #areas > 0 then
		for _ = 1, 6 do
			local a = areas[math.random(#areas)]
			if IsValid(a) and not a:IsUnderwater() then return a:GetRandomPoint() end
		end
	end
	local dir = Angle(0, math.random(0, 359), 0):Forward()
	local tr = util.TraceLine({ start = ply:EyePos(), endpos = ply:EyePos() + dir * math.random(200, radius), filter = ply })
	return tr.HitPos - dir * 40
end

-- Resolve a target string from the model into {pos, ent, kind}.
function GMAI.ResolveTarget(ply, target)
	if not isstring(target) then return nil end
	local t = string.Trim(target)
	local lower = string.lower(t)
	if lower == "random" or lower == "somewhere" or lower == "wander" then
		return { pos = GMAI.RandomSpot(ply), kind = "pos" }
	end
	if lower == "looking" or lower == "there" then
		local tr = ply:GetEyeTrace()
		return { pos = tr.HitPos, ent = IsValid(tr.Entity) and tr.Entity or nil, kind = "pos" }
	end
	if lower == "npc" then
		local npc = GMAI.NearestNPC(ply)
		if npc then return { pos = npc:GetPos(), ent = npc, kind = "npc" } end
		return nil
	end
	if string.sub(lower, 1, 4) == "npc_" then -- the state view lists NPCs by class name
		local best, bestD = nil, math.huge
		for _, e in ipairs(ents.FindByClass(lower)) do
			if IsValid(e) and e:Health() > 0 then
				local d = e:GetPos():DistToSqr(ply:GetPos())
				if d < bestD then best, bestD = e, d end
			end
		end
		if best then return { pos = best:GetPos(), ent = best, kind = "npc" } end
		return nil
	end
	local pid = string.match(lower, "^#?(%d+)$")
	if pid then
		local ent = GMAI.GetProp(ply, tonumber(pid))
		if IsValid(ent) then return { pos = ent:GetPos(), ent = ent, kind = "prop" } end
		return nil
	end
	local v = GMAI.ParseVec(t)
	if v then return { pos = v, kind = "pos" } end
	local p = GMAI.FindPlayer(t)
	if IsValid(p) then return { pos = p:GetPos(), ent = p, kind = "player" } end
	return nil
end

-- "ahead", "ahead-left", "left", ... relative to the bot's view yaw.
local DIRS = { "ahead", "ahead-left", "left", "behind-left", "behind", "behind-right", "right", "ahead-right" }
function GMAI.Bearing(ply, pos)
	local d = pos - ply:GetPos()
	local yaw = math.NormalizeAngle(d:Angle().y - ply:EyeAngles().y)
	local idx = math.floor(((yaw + 360 + 22.5) % 360) / 45) + 1
	return DIRS[idx] or "ahead"
end

function GMAI.CanSee(ply, ent)
	if not IsValid(ent) then return false end
	local tr = util.TraceLine({
		start = ply:EyePos(),
		endpos = ent.EyePos and ent:EyePos() or ent:WorldSpaceCenter(),
		filter = { ply, ent },
		mask = MASK_VISIBLE_AND_NPCS,
	})
	return not tr.Hit
end

-- ---------------------------------------------------------------- results back to daemon
GMAI.pendingResults = GMAI.pendingResults or {}
GMAI.pendingEvents = GMAI.pendingEvents or {}

function GMAI.Result(ply, action, ok, msg, final)
	if not GMAI.IsBot(ply) then return end
	local r = { bot = ply.gmai.id, id = action and action.id or "", tool = action and action.tool or "?",
		ok = ok and true or false, msg = msg or "", final = final and true or false }
	if r.final then ply.gmai.lastRes = { ok = r.ok, msg = string.sub(r.msg, 1, 40), t = CurTime() } end
	table.insert(GMAI.pendingResults, r)
	if #GMAI.pendingResults > 200 then table.remove(GMAI.pendingResults, 1) end
	GMAI.Debug("%s %s -> %s %s", ply:Nick(), r.tool, r.ok and "ok" or "FAIL", r.msg)
end

function GMAI.Event(ev)
	table.insert(GMAI.pendingEvents, ev)
	if #GMAI.pendingEvents > 300 then table.remove(GMAI.pendingEvents, 1) end
end
