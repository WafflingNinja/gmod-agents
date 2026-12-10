-- Weapons and fighting.
GMAI.Combat = GMAI.Combat or {}
local Combat = GMAI.Combat
local cv = GMAI.cv

local SEMI_AUTO = { weapon_pistol = true, weapon_357 = true, weapon_shotgun = true, weapon_crossbow = true, weapon_rpg = true }
local MELEE = { weapon_crowbar = true, weapon_stunstick = true, weapon_fists = true }
local PREFERENCE = { "weapon_ar2", "weapon_smg1", "weapon_shotgun", "weapon_357", "weapon_pistol", "weapon_crossbow", "weapon_crowbar", "weapon_stunstick", "weapon_fists" }

function Combat.IsAlive(ent)
	if not IsValid(ent) then return false end
	if ent:IsPlayer() then return ent:Alive() end
	return ent:Health() > 0
end

-- Give + select a weapon the way sandbox's spawn menu would (respects PlayerGiveSWEP).
function Combat.Equip(ply, short)
	local class = GMAI.WEAPONS[short] or short
	if not isstring(class) then return false, "unknown weapon" end
	if not ply:HasWeapon(class) then
		local swep = list.Get("Weapon")[class]
		if not swep then return false, "weapon not available: " .. tostring(short) end
		if (not swep.Spawnable or swep.AdminOnly) and not ply:IsAdmin() then return false, "weapon is admin-only" end
		if hook.Run("PlayerGiveSWEP", ply, class, swep) == false then return false, "server does not allow that weapon" end
		ply:Give(class)
		if not ply:HasWeapon(class) then return false, "could not get " .. tostring(short) end
	end
	local ammo = GMAI.AMMO[class]
	if ammo and ply:GetAmmoCount(ammo[1]) < ammo[2] / 2 then ply:GiveAmmo(ammo[2], ammo[1], true) end
	ply:SelectWeapon(class)
	return true, "equipped " .. short
end

local function hasUsableWeapon(ply)
	for _, class in ipairs(PREFERENCE) do
		local w = ply:GetWeapon(class)
		if IsValid(w) and (MELEE[class] or w:Clip1() > 0 or ply:GetAmmoCount(w:GetPrimaryAmmoType()) > 0) then
			return class
		end
	end
end

function Combat.Start(ply, b, target, seconds, action)
	if not cv.combat:GetBool() then return false, "combat is disabled on this server" end
	local tgt = GMAI.ResolveTarget(ply, target)
	if not tgt or not IsValid(tgt.ent) or not (tgt.ent:IsPlayer() or tgt.ent:IsNPC() or tgt.ent:IsNextBot()) then
		return false, "no such player/npc: " .. tostring(target)
	end
	if tgt.ent == ply then return false, "can't attack yourself" end
	local wep = ply:GetActiveWeapon()
	local cls = IsValid(wep) and wep:GetClass() or ""
	if not GMAI.WEAPON_RANGE[cls] then
		local best = hasUsableWeapon(ply)
		if best then ply:SelectWeapon(best) else Combat.Equip(ply, "crowbar") end
	end
	GMAI.SetTask(ply, { type = "attack", target = tgt.ent:IsPlayer() and tgt.ent:Nick() or tgt.ent:GetClass(),
		ent = tgt.ent, deadline = CurTime() + (seconds or 15), action = action, status = "fighting" })
	return true
end

-- Per tick. Returns moveDir (or nil), aimPos, buttons, flags
function Combat.Tick(ply, b, task)
	local t = task.ent
	if not Combat.IsAlive(t) then
		GMAI.FinishTask(ply, true, "target is down")
		return
	end
	if CurTime() > task.deadline then
		GMAI.FinishTask(ply, true, "stopped fighting")
		return
	end
	local wep = ply:GetActiveWeapon()
	local cls = IsValid(wep) and wep:GetClass() or ""
	local range = GMAI.WEAPON_RANGE[cls] or 400
	local skill = b.aim_skill or 0.5
	local tpos = t:GetPos()
	local dist = tpos:Distance(ply:GetPos())
	local visible = GMAI.CanSee(ply, t)
	local buttons = 0
	local dir

	-- approach / keep distance
	if dist > range * 1.15 or not visible then
		if not b.move then GMAI.Nav.MoveTo(b, tpos, { run = true, tolerance = math.max(40, range * 0.6), dynamic = true }) end
		GMAI.Nav.UpdateGoal(b, tpos)
		b.move.run = true
	else
		GMAI.Nav.Stop(b)
		local away = ply:GetPos() - tpos
		away.z = 0
		away:Normalize()
		if not MELEE[cls] and dist < range * 0.4 then dir = away end
		-- strafe like a human
		if CurTime() > (b.strafeSwitch or 0) then
			b.strafeSwitch = CurTime() + math.Rand(0.35, 1.2)
			b.strafeSide = math.random() < 0.5 and -1 or 1
			if math.random() < 0.08 then buttons = bit.bor(buttons, IN_JUMP) end
		end
		local side = away:Angle():Right() * (b.strafeSide or 1)
		dir = dir and (dir + side * 0.6) or side * (MELEE[cls] and 0.3 or 0.8)
		if MELEE[cls] then dir = dir - away end
		dir:Normalize()
	end

	-- aim point with skill-based error that drifts every 0.3 s
	if CurTime() > (b.aimErrAt or 0) then
		b.aimErrAt = CurTime() + 0.3
		local spread = (1 - skill) * math.Clamp(dist * 0.07, 6, 60)
		b.aimErr = VectorRand() * spread
		b.wantHead = math.random() < skill * 0.6
	end
	local aimPos = (b.wantHead and t.EyePos and t:EyePos() or t:WorldSpaceCenter()) + (b.aimErr or vector_origin)
	if cls == "weapon_rpg" or cls == "weapon_frag" then aimPos = t:GetPos() + Vector(0, 0, 10) end

	-- fire when roughly on target
	local want = (aimPos - ply:EyePos()):Angle()
	local cur = ply:EyeAngles()
	local off = math.abs(math.AngleDifference(want.y, cur.y)) + math.abs(math.AngleDifference(want.p, cur.p))
	local tolerance = 4 + (1 - skill) * 8 + (MELEE[cls] and 25 or 0)
	if visible and off < tolerance and (not MELEE[cls] or dist < 80) then
		if SEMI_AUTO[cls] then
			b.fireToggle = not b.fireToggle
			if b.fireToggle then buttons = bit.bor(buttons, IN_ATTACK) end
		else
			buttons = bit.bor(buttons, IN_ATTACK)
		end
	end
	if IsValid(wep) and not MELEE[cls] and wep:Clip1() == 0 then
		if ply:GetAmmoCount(wep:GetPrimaryAmmoType()) > 0 then
			buttons = bit.bor(buttons, IN_RELOAD)
		elseif CurTime() > (b.ammoAt or 0) then
			b.ammoAt = CurTime() + 15
			local ammo = GMAI.AMMO[cls]
			if ammo then ply:GiveAmmo(ammo[2], ammo[1], true) else ply:SelectWeapon("weapon_crowbar") end
		end
	end
	return dir, aimPos, buttons, { run = true }
end

function Combat.StartFlee(ply, b, from, seconds, action)
	local tgt = GMAI.ResolveTarget(ply, from)
	local threat = tgt and tgt.pos or ply:GetPos() + ply:GetForward() * 100
	local best, bestD = nil, 0
	local areas = navmesh.Find(ply:GetPos(), 1500, 200, 200)
	for _ = 1, 12 do
		local spot
		if areas and #areas > 0 then
			local a = areas[math.random(#areas)]
			if IsValid(a) then spot = a:GetRandomPoint() end
		else
			spot = GMAI.RandomSpot(ply, 1200)
		end
		if spot then
			local d = spot:DistToSqr(threat) - spot:DistToSqr(ply:GetPos()) * 0.3
			if d > bestD then best, bestD = spot, d end
		end
	end
	if not best then return false, "nowhere to run" end
	GMAI.SetTask(ply, { type = "flee", target = tgt and tgt.ent and tgt.ent:IsPlayer() and tgt.ent:Nick() or from,
		deadline = CurTime() + (seconds or 6), action = action, status = "running away" })
	GMAI.Nav.MoveTo(b, best, { run = true, tolerance = 80 })
	return true
end
