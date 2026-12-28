-- Props: spawning (through sandbox's own spawn path), structures, weld/rope/freeze/remove.
GMAI.Build = GMAI.Build or {}
local Build = GMAI.Build
local cv = GMAI.cv

local PLATE = "models/hunter/plates/plate2x2.mdl"
local BLOCK = "models/hunter/blocks/cube1x1x1.mdl"

-- ---------------------------------------------------------------- ownership
function GMAI.GetProp(ply, pid)
	local b = ply.gmai
	if not b or not pid then return nil end
	local e = b.props[pid]
	if IsValid(e) then return e end
	b.props[pid] = nil
	return nil
end

function GMAI.PropIdOf(ply, ent)
	for pid, e in pairs(ply.gmai.props) do
		if e == ent then return pid end
	end
end

function GMAI.CountProps(ply)
	local n = 0
	for pid, e in pairs(ply.gmai.props) do
		if IsValid(e) then n = n + 1 else ply.gmai.props[pid] = nil end
	end
	return n
end

local function register(ply, ent)
	local b = ply.gmai
	local pid = b.nextPid
	b.nextPid = pid + 1
	b.props[pid] = ent
	b.lastProp = pid
	ent.gmaiOwner = ply
	if ent.CPPISetOwner then pcall(ent.CPPISetOwner, ent, ply) end
	return pid
end

function Build.CanBuild(ply)
	if not cv.build:GetBool() then return false, "building is disabled on this server" end
	if GMAI.CountProps(ply) >= cv.max_props:GetInt() then return false, "prop limit reached, remove some props first" end
	return true
end

-- Spawn one prop the way a real player does (limits, undo, cleanup, hooks, spawn effect).
-- pos = point on a surface where the prop should rest. ang optional.
function Build.SpawnProp(ply, model, pos, ang, freeze)
	if not util.IsValidModel(model) then return nil, "model not installed: " .. model end
	local ok, why = Build.CanBuild(ply)
	if not ok then return nil, why end

	local ent
	if GMODSpawnProp then
		local captured
		hook.Add("PlayerSpawnedProp", "gmai_capture", function(p, _, e)
			if p == ply then captured = e end
		end)
		local tr = { Hit = true, HitPos = pos, HitNormal = Vector(0, 0, 1), Entity = game.GetWorld(), Fraction = 0.5 }
		local okc, err = pcall(GMODSpawnProp, ply, model, 0, "", tr)
		hook.Remove("PlayerSpawnedProp", "gmai_capture")
		if not okc then return nil, "spawn error: " .. tostring(err) end
		ent = captured
		if not IsValid(ent) then return nil, "spawn refused (limit or prop protection)" end
	else
		-- non-sandbox gamemode fallback
		if hook.Run("PlayerSpawnProp", ply, model) == false then return nil, "spawn refused by server" end
		ent = ents.Create("prop_physics")
		if not IsValid(ent) then return nil, "could not create prop" end
		ent:SetModel(model)
		ent:SetPos(pos + Vector(0, 0, 4))
		ent:SetAngles(Angle(0, ply:EyeAngles().y + 180, 0))
		ent:SetCreator(ply)
		ent:Spawn()
		ent:Activate()
		undo.Create("prop_physics")
		undo.SetPlayer(ply)
		undo.AddEntity(ent)
		undo.Finish()
		ply:AddCleanup("props", ent)
		hook.Run("PlayerSpawnedProp", ply, model, ent)
	end

	if ang then
		-- place exactly: rest the rotated bounding box on pos
		ent:SetAngles(ang)
		local mn, mx = ent:WorldSpaceAABB()
		local c = (mn + mx) * 0.5
		ent:SetPos(ent:GetPos() + Vector(pos.x - c.x, pos.y - c.y, pos.z - mn.z))
	end
	local phys = ent:GetPhysicsObject()
	if IsValid(phys) then
		if freeze then phys:EnableMotion(false) else phys:Wake() end
	end
	return ent, register(ply, ent)
end

-- Ground point roughly `dist` units in front of the bot.
function Build.SpotInFront(ply, dist)
	local yaw = Angle(0, ply:EyeAngles().y, 0)
	local eye = ply:EyePos()
	local fwd = util.TraceLine({ start = eye, endpos = eye + yaw:Forward() * dist, filter = ply, mask = MASK_SOLID })
	local p = fwd.HitPos - yaw:Forward() * (fwd.Hit and 30 or 0)
	local down = util.TraceLine({ start = p, endpos = p - Vector(0, 0, 400), filter = ply, mask = MASK_SOLID })
	return down.HitPos
end

-- Surface point at/near a resolved target (on top of props, beside players).
function Build.SpotNear(ply, tgt)
	local p = tgt.pos
	if tgt.kind == "player" or tgt.kind == "npc" then
		local away = (ply:GetPos() - p)
		away.z = 0
		away:Normalize()
		p = p + away * 70
	end
	local down = util.TraceLine({ start = p + Vector(0, 0, 200), endpos = p - Vector(0, 0, 400), filter = { ply }, mask = MASK_SOLID })
	return down.HitPos
end

-- ---------------------------------------------------------------- structures
-- Each step: {model, off = Vector(forward, left, up_bottom), ang = Angle relative to yaw, weld = index or nil}
local PLANS = {}

PLANS.tower = function(n)
	local steps = {}
	for i = 0, n + 1 do
		steps[#steps + 1] = { model = BLOCK, off = Vector(0, 0, i * 47.45), ang = Angle(0, 0, 0), weld = i > 0 and i or nil }
	end
	return steps
end

PLANS.wall = function(n)
	local steps, w = {}, n + 1
	for i = 0, w - 1 do
		local y = (i - (w - 1) / 2) * 94.9
		steps[#steps + 1] = { model = PLATE, off = Vector(0, y, 0), ang = Angle(90, 0, 0), weld = i > 0 and i or nil }
	end
	return steps
end

PLANS.ramp = function(n)
	local steps = {}
	local rise, run = math.sin(math.rad(25)) * 94.9, math.cos(math.rad(25)) * 94.9
	for i = 0, n do
		steps[#steps + 1] = { model = PLATE, off = Vector(i * run, 0, i * rise - 2), ang = Angle(-25, 0, 0), weld = i > 0 and i or nil }
	end
	return steps
end

PLANS.platform = function(n)
	local steps, g = {}, math.max(1, n)
	local half = (g - 1) / 2 * 94.9
	for _, c in ipairs({ { -1, -1 }, { -1, 1 }, { 1, -1 }, { 1, 1 } }) do
		steps[#steps + 1] = { model = BLOCK, off = Vector(c[1] * (half + 23), c[2] * (half + 23), 0), ang = Angle(0, 0, 0) }
	end
	local first
	for x = 0, g - 1 do
		for y = 0, g - 1 do
			steps[#steps + 1] = { model = PLATE, off = Vector(x * 94.9 - half, y * 94.9 - half, 47.45), ang = Angle(0, 0, 0), weld = first }
			first = first or #steps
		end
	end
	return steps
end

PLANS.stairs = function(n)
	local steps = {}
	for i = 0, 3 + n * 2 do
		steps[#steps + 1] = { model = BLOCK, off = Vector(i * 24, 0, i * 18 - 29.45), ang = Angle(0, 0, 0) }
	end
	return steps
end

PLANS.fort = function(n)
	local steps, w = {}, n + 1
	local half = w * 94.9 / 2
	local sides = {
		{ Vector(0, 1, 0), Vector(half, 0, 0), 0 },    -- front (door gap at i == 0)
		{ Vector(0, 1, 0), Vector(-half, 0, 0), 0 },   -- back
		{ Vector(1, 0, 0), Vector(0, half, 0), 90 },   -- left
		{ Vector(1, 0, 0), Vector(0, -half, 0), 90 },  -- right
	}
	for s, side in ipairs(sides) do
		for i = 0, w - 1 do
			if not (s == 1 and i == 0) then
				local along = (i - (w - 1) / 2) * 94.9
				steps[#steps + 1] = { model = PLATE, off = side[2] + side[1] * along, ang = Angle(90, side[3], 0) }
			end
		end
	end
	-- centre the fort a bit further away so the bot is outside
	for _, st in ipairs(steps) do st.off = st.off + Vector(half + 40, 0, 0) end
	return steps
end

PLANS.bridge = function(n)
	local steps = {}
	for i = 0, n + 1 do
		steps[#steps + 1] = { model = PLATE, off = Vector(i * 94.9, 0, 0), ang = Angle(0, 0, 0), weld = i > 0 and i or nil }
	end
	return steps
end

-- Cube of plates filled with live TNT (see explodeTnt), lid leaning open at the back.
PLANS.tnt_box = function()
	local h, delay = 94.9 / 2, 0.25
	local steps = {
		{ model = PLATE, off = Vector(0, 0, 0), ang = Angle(0, 0, 0), delay = delay },
		{ model = PLATE, off = Vector(h, 0, 0), ang = Angle(90, 0, 0), delay = delay },
		{ model = PLATE, off = Vector(-h, 0, 0), ang = Angle(90, 0, 0), delay = delay },
		{ model = PLATE, off = Vector(0, h, 0), ang = Angle(90, 90, 0), delay = delay },
		{ model = PLATE, off = Vector(0, -h, 0), ang = Angle(90, 90, 0), delay = delay },
	}
	for z = 0, 1 do
		for x = -1, 1 do
			for y = -1, 1 do
				steps[#steps + 1] = { model = GMAI.PROPS.tnt, off = Vector(x * 28, y * 28, 4 + z * 41.5),
					ang = Angle(0, 0, 0), scale = 2, delay = delay }
			end
		end
	end
	steps[#steps + 1] = { model = PLATE, off = Vector(h + 16, 0, 95), ang = Angle(-70, 0, 0), delay = delay, lid = true }
	steps.movable = true
	return steps
end

-- ---------------------------------------------------------------- free designs ("kind x y z pitch yaw roll color; ...")
local MAX_PARTS = 100
local COLORS = {
	red = Color(200, 40, 40), orange = Color(235, 130, 30), yellow = Color(240, 215, 50), green = Color(60, 165, 70),
	blue = Color(50, 95, 210), purple = Color(130, 60, 180), pink = Color(240, 130, 180), brown = Color(115, 75, 40),
	black = Color(25, 25, 25), gray = Color(125, 125, 125), white = Color(240, 240, 240), cyan = Color(60, 200, 215),
}
COLORS.grey = COLORS.gray

-- The text is written by a language model: skip what cannot be read, clamp the rest.
function Build.ParseDesign(text)
	local steps, skipped = {}, 0
	for part in string.gmatch(isstring(text) and text or "", "[^;\n]+") do
		local w = {}
		for s in string.gmatch(string.lower(part), "[^%s,]+") do w[#w + 1] = s end
		if #w > 0 then
			local n, ok = {}, GMAI.PROPS[w[1]] ~= nil and #steps < MAX_PARTS
			local color = w[#w] and COLORS[w[#w]]
			for i = 1, 6 do
				local v = tonumber(w[i + 1])
				if i <= 3 and not v then ok = false end
				if not v or v ~= v then v = 0 end
				n[i] = i <= 2 and math.Clamp(v, -600, 600) or i == 3 and math.Clamp(v, -20, 1000) or math.Clamp(v, -360, 360)
			end
			if ok then
				steps[#steps + 1] = { model = GMAI.PROPS[w[1]], off = Vector(n[1], n[2], n[3]), ang = Angle(n[4], n[5], n[6]), color = color }
			else
				skipped = skipped + 1
			end
		end
	end
	local delay = math.Clamp(20 / math.max(1, #steps), 0.12, 0.6)
	for _, st in ipairs(steps) do st.delay = delay end
	steps.movable = true
	return steps, skipped
end

-- Far enough that the nearest part does not land on the bot.
function Build.DesignDistance(steps)
	local nearest = 0
	for _, st in ipairs(steps) do nearest = math.min(nearest, st.off.x) end
	return math.Clamp(130 - nearest, 130, 730)
end

function Build.Start(ply, b, structure, size, action)
	local plan = PLANS[structure]
	if not plan then return false, "unknown structure " .. tostring(structure) end
	return Build.StartSteps(ply, b, structure, plan(math.Clamp(size or 1, 1, 4)), structure == "fort" and 80 or 130, action)
end

function Build.StartSteps(ply, b, structure, steps, dist, action)
	local ok, why = Build.CanBuild(ply)
	if not ok then return false, why end
	if #steps + GMAI.CountProps(ply) > cv.max_props:GetInt() then
		return false, "not enough prop budget for that (" .. #steps .. " props)"
	end
	local yaw = ply:EyeAngles().y
	local origin = Build.SpotInFront(ply, dist)
	b.build = { structure = structure, steps = steps, i = 1, nextAt = CurTime() + 0.6, yaw = yaw,
		origin = origin, spawned = {}, action = action, aimed = false }
	if ply:HasWeapon("weapon_physgun") then ply:SelectWeapon("weapon_physgun") end
	return true
end

local function stepWorld(bld, st)
	local yawAng = Angle(0, bld.yaw, 0)
	local p = bld.origin + yawAng:Forward() * st.off.x + yawAng:Right() * -st.off.y + Vector(0, 0, st.off.z)
	local a = Angle(st.ang.p, bld.yaw + st.ang.y, st.ang.r)
	return p, a
end

-- TNT that a bot spawned goes off when shot, burned or blown up, and sets off the TNT around it.
local TNT_RADIUS, TNT_DAMAGE, TNT_CHAIN = 280, 80, 130

local function isTnt(e)
	return IsValid(e) and e.gmaiOwner ~= nil and string.lower(e:GetModel() or "") == GMAI.PROPS.tnt
end

local function explodeTnt(ent, attacker, delay)
	if ent.gmaiLit then return end
	ent.gmaiLit = true
	timer.Simple(delay, function()
		if not IsValid(ent) then return end
		local pos = ent:WorldSpaceCenter()
		local by = IsValid(attacker) and attacker or game.GetWorld()
		ent:Remove()
		local fx = EffectData()
		fx:SetOrigin(pos)
		util.Effect("Explosion", fx, true, true)
		for _, e in ipairs(ents.FindInSphere(pos, TNT_RADIUS)) do
			if e ~= ent and isTnt(e) then
				if e:WorldSpaceCenter():Distance(pos) < TNT_CHAIN then explodeTnt(e, attacker, math.Rand(0.03, 0.25)) end
			elseif IsValid(e) and e.gmaiOwner ~= nil then -- tear the build apart
				constraint.RemoveAll(e)
				local phys = e:GetPhysicsObject()
				if IsValid(phys) then
					phys:EnableMotion(true)
					phys:ApplyForceCenter(((e:WorldSpaceCenter() - pos):GetNormalized() + Vector(0, 0, 0.6)) * phys:GetMass() * 350)
				end
			end
		end
		util.BlastDamage(by, by, pos, TNT_RADIUS, TNT_DAMAGE)
	end)
end

hook.Add("EntityTakeDamage", "gmai_tnt", function(ent, dmg)
	if not isTnt(ent) or dmg:GetDamage() <= 0 or dmg:IsDamageType(DMG_CRUSH) then return end -- dragging it around is safe
	explodeTnt(ent, dmg:GetAttacker(), 0.05)
end)

-- Parts of one movable build overlap: they must not push each other apart.
hook.Add("ShouldCollide", "gmai_build_parts", function(a, b)
	if a.gmaiGroup and a.gmaiGroup == b.gmaiGroup then return false end
end)

-- The lid turns around the top edge of the wall next to it; an invisible rope stops it from falling open further.
local function hingeLid(ply, bld, lid, wall, side)
	local yaw = Angle(0, bld.yaw, 0)
	local edge = bld.origin + yaw:Forward() * (94.9 / 2) + Vector(0, 0, 96)
	local lp, wp, sp = lid:GetPhysicsObject(), wall:GetPhysicsObject(), side:GetPhysicsObject()
	if not (IsValid(lp) and IsValid(wp) and IsValid(sp)) then return end
	local axis = constraint.Axis(lid, wall, 0, 0, lp:WorldToLocal(edge), wp:WorldToLocal(edge + yaw:Right() * 10), 0, 0, 2, 1)
	local onLid = lid:LocalToWorld(lid:OBBCenter()) - yaw:Right() * 45
	local onSide = edge - yaw:Forward() * 60 - yaw:Right() * 45
	local rope = constraint.Rope(lid, side, 0, 0, lid:WorldToLocal(onLid), side:WorldToLocal(onSide), onLid:Distance(onSide), 3, 0, 0, "cable/rope", false)
	for _, c in ipairs({ axis, rope }) do if IsValid(c) then ply:AddCleanup("constraints", c) end end
end

-- Weld everything to the first part and let it move, so it can be dragged as one thing.
local function makeMovable(ply, bld)
	local hub
	for i = 1, #bld.steps do hub = hub or (IsValid(bld.spawned[i]) and bld.spawned[i]) end
	if not hub then return 0 end
	local welds, parts = 0, {}
	for i, st in ipairs(bld.steps) do
		local e = bld.spawned[i]
		if IsValid(e) then
			parts[#parts + 1] = e
			if st.lid then
				if IsValid(bld.spawned[2]) and IsValid(bld.spawned[4]) then hingeLid(ply, bld, e, bld.spawned[2], bld.spawned[4]) end
			else
				e.gmaiGroup = hub
				e:SetCustomCollisionCheck(true)
				e:CollisionRulesChanged()
				local c = e ~= hub and constraint.Weld(e, hub, 0, 0, 0, true, false)
				if c then
					welds = welds + 1
					ply:AddCleanup("constraints", c)
				end
			end
		end
	end
	for _, e in ipairs(parts) do
		local phys = e:GetPhysicsObject()
		if IsValid(phys) then
			phys:EnableMotion(true)
			phys:Wake()
		end
	end
	return welds
end

-- Returns a world position to look at while building, or nil when done.
function Build.Tick(ply, b)
	local bld = b.build
	if not bld then return nil end
	local st = bld.steps[bld.i]
	if not st then
		-- finish: weld chain + freeze everything
		local welds = 0
		for idx, s in ipairs(bld.steps) do
			local e = bld.spawned[idx]
			if IsValid(e) and s.weld and IsValid(bld.spawned[s.weld]) then
				local c = constraint.Weld(e, bld.spawned[s.weld], 0, 0, 0, true, false)
				if c then
					welds = welds + 1
					ply:AddCleanup("constraints", c)
				end
			end
		end
		if bld.steps.movable then welds = makeMovable(ply, bld) end
		local n = 0
		for _, e in pairs(bld.spawned) do if IsValid(e) then n = n + 1 end end
		b.build = nil
		GMAI.FinishTask(ply, n > 0, string.format("built %s: %d props, %d welds", bld.structure, n, welds))
		return nil
	end
	local pos, ang = stepWorld(bld, st)
	if CurTime() >= bld.nextAt then
		local ent, pidOrErr = Build.SpawnProp(ply, st.model, pos, ang, true)
		if not ent then
			local n = table.Count(bld.spawned)
			b.build = nil
			GMAI.FinishTask(ply, n > 0, "stopped after " .. n .. " props: " .. tostring(pidOrErr))
			return nil
		end
		if st.color then
			ent:SetMaterial("models/debug/debugwhite")
			ent:SetColor(st.color)
		end
		if st.scale then -- keep it resting on pos after it grows around its origin
			local mn, c = ent:OBBMins(), ent:OBBCenter()
			local shift = Vector(c.x, c.y, mn.z) * st.scale
			shift:Rotate(ang)
			ent:SetModelScale(st.scale, 0)
			ent:SetPos(pos - shift)
		end
		bld.spawned[bld.i] = ent
		bld.i = bld.i + 1
		bld.nextAt = CurTime() + (st.delay or math.Rand(0.45, 1.0))
	end
	return pos + Vector(0, 0, 20)
end

-- ---------------------------------------------------------------- constraints / edits
local function propArg(ply, s)
	if not isstring(s) then return nil, "missing prop" end
	local l = string.lower(s)
	if l == "last" then return GMAI.GetProp(ply, ply.gmai.lastProp) end
	if l == "looking" then
		local e = ply:GetEyeTrace().Entity
		if IsValid(e) and e.gmaiOwner == ply then return e end
		return nil, "not looking at one of my props"
	end
	local pid = tonumber(string.match(l, "^#?(%d+)$") or "")
	local e = GMAI.GetProp(ply, pid)
	if not e then return nil, "no prop " .. s .. " (use ids like #3 from 'Your props')" end
	return e
end

local function inReach(ply, e)
	return e:GetPos():DistToSqr(ply:GetPos()) < 2500 * 2500
end

function Build.Weld(ply, a, bName)
	local e1, err = propArg(ply, a)
	if not e1 then return false, err end
	local e2
	if string.lower(bName or "") == "world" then
		e2 = game.GetWorld()
	else
		e2, err = propArg(ply, bName)
		if not e2 then return false, err end
		if e1 == e2 then return false, "can't weld a prop to itself" end
	end
	if not inReach(ply, e1) then return false, "too far away, walk closer" end
	local c = constraint.Weld(e1, e2, 0, 0, 0, false, false)
	if not c then return false, "weld failed" end
	undo.Create("Weld")
	undo.AddEntity(c)
	undo.SetPlayer(ply)
	undo.Finish()
	ply:AddCleanup("constraints", c)
	return true, "welded", e1:GetPos()
end

function Build.Rope(ply, a, bName, slack)
	local e1, err = propArg(ply, a)
	if not e1 then return false, err end
	local e2, err2 = propArg(ply, bName)
	if not e2 then return false, err2 end
	if e1 == e2 then return false, "need two different props" end
	if not inReach(ply, e1) then return false, "too far away, walk closer" end
	local len = e1:GetPos():Distance(e2:GetPos())
	local c, rope = constraint.Rope(e1, e2, 0, 0, Vector(0, 0, 0), Vector(0, 0, 0), len, slack or 20, 0, 1.5, "cable/rope", false, Color(255, 255, 255))
	if not c then return false, "rope failed" end
	undo.Create("Rope")
	undo.AddEntity(c)
	if IsValid(rope) then undo.AddEntity(rope) end
	undo.SetPlayer(ply)
	undo.Finish()
	ply:AddCleanup("ropeconstraints", c)
	return true, "roped", e1:GetPos()
end

function Build.Freeze(ply, which, frozen)
	local list = {}
	if string.lower(which or "") == "all" then
		for _, e in pairs(ply.gmai.props) do if IsValid(e) then list[#list + 1] = e end end
	else
		local e, err = propArg(ply, which)
		if not e then return false, err end
		list[1] = e
	end
	for _, e in ipairs(list) do
		local phys = e:GetPhysicsObject()
		if IsValid(phys) then
			phys:EnableMotion(not frozen)
			phys:Wake()
		end
	end
	return true, (frozen and "froze " or "unfroze ") .. #list .. " prop(s)", list[1] and list[1]:GetPos()
end

function Build.Remove(ply, which)
	if string.lower(which or "") == "all" then
		local n = 0
		for pid, e in pairs(ply.gmai.props) do
			if IsValid(e) then e:Remove() n = n + 1 end
			ply.gmai.props[pid] = nil
		end
		return true, "removed " .. n .. " props"
	end
	local e, err = propArg(ply, which)
	if not e then return false, err end
	local pos = e:GetPos()
	e:Remove()
	return true, "removed", pos
end
