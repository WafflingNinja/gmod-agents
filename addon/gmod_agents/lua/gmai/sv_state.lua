-- Builds the compact per-bot state sent to the daemon, and turns game hooks into events.
local cv = GMAI.cv

local function round(x) return math.floor(x + 0.5) end

local function weaponName(w)
	if not IsValid(w) then return nil end
	local c = w:GetClass()
	return GMAI.WEAPON_SHORT[c] or c
end

local function entName(e)
	if not IsValid(e) then return nil end
	if e:IsPlayer() then return e:Nick() end
	if e:IsNPC() or e:IsNextBot() then return e:GetClass() end
	return GMAI.PropKind(e)
end

local function nearby(ply)
	local out = {}
	local radius = cv.radius:GetFloat()
	local myPos = ply:GetPos()
	local cands = {}
	for _, p in ipairs(player.GetAll()) do
		if p ~= ply and p:Alive() then cands[#cands + 1] = p end
	end
	for _, e in ipairs(ents.FindInSphere(myPos, math.min(radius, 1500))) do
		if IsValid(e) and (e:IsNPC() or e:IsNextBot()) and e:Health() > 0 then cands[#cands + 1] = e end
	end
	for _, e in ipairs(cands) do
		local d = e:GetPos():Distance(myPos)
		if d <= radius then
			local facing = false
			if e:IsPlayer() then
				local to = (ply:EyePos() - e:EyePos()):GetNormalized()
				facing = e:GetAimVector():Dot(to) > 0.93
			end
			out[#out + 1] = {
				name = entName(e), kind = e:IsPlayer() and "player" or "npc", dist = round(d),
				dir = GMAI.Bearing(ply, e:GetPos()), hp = e:Health(),
				weapon = e:IsPlayer() and weaponName(e:GetActiveWeapon()) or nil,
				visible = GMAI.CanSee(ply, e), facing_me = facing, bot = e:IsPlayer() and e:IsBot() or nil,
			}
		end
	end
	table.sort(out, function(x, y) return x.dist < y.dist end)
	while #out > 8 do table.remove(out) end
	return out
end

local function props(ply)
	local out, n = {}, 0
	local myPos = ply:GetPos()
	local ids = {}
	for pid, e in pairs(ply.gmai.props) do
		if IsValid(e) then ids[#ids + 1] = pid else ply.gmai.props[pid] = nil end
	end
	table.sort(ids)
	for _, pid in ipairs(ids) do
		local e = ply.gmai.props[pid]
		n = n + 1
		if #out < 12 then
			local phys = e:GetPhysicsObject()
			out[#out + 1] = {
				id = "#" .. pid, kind = GMAI.PropKind(e), dist = round(e:GetPos():Distance(myPos)),
				frozen = IsValid(phys) and not phys:IsMotionEnabled() or false,
				welded = constraint.HasConstraints(e) or false,
			}
		end
	end
	return out, n
end

function GMAI.BuildState(ply)
	local b = ply.gmai
	local st = { name = ply:Nick(), alive = ply:Alive() }
	if not ply:Alive() then return st end
	local pos = ply:GetPos()
	local w = ply:GetActiveWeapon()
	st.hp, st.armor = ply:Health(), ply:Armor()
	st.pos = { round(pos.x), round(pos.y), round(pos.z) }
	st.yaw = round(ply:EyeAngles().y)
	st.weapon = weaponName(w)
	if IsValid(w) and w:Clip1() >= 0 then
		st.clip = w:Clip1()
		st.ammo = ply:GetAmmoCount(w:GetPrimaryAmmoType())
	end
	st.weapons = {}
	for _, wep in ipairs(ply:GetWeapons()) do st.weapons[#st.weapons + 1] = weaponName(wep) end
	st.crouch = ply:Crouching() or nil
	st.noclip = ply:GetMoveType() == MOVETYPE_NOCLIP or nil
	st.in_water = ply:WaterLevel() >= 2 or nil
	local t = b.task or { type = "idle" }
	st.task = { type = t.type, target = t.target, status = t.status }
	if t.type == "build" and b.build then
		st.task.detail = string.format("%d/%d props", b.build.i - 1, #b.build.steps)
	end
	local tr = ply:GetEyeTrace()
	if IsValid(tr.Entity) and tr.HitPos:Distance(ply:EyePos()) < 1500 then
		local pid = GMAI.PropIdOf(ply, tr.Entity)
		st.looking_at = { what = entName(tr.Entity), prop = pid and ("#" .. pid) or nil, dist = round(tr.HitPos:Distance(ply:EyePos())) }
	end
	st.nearby = nearby(ply)
	st.props, st.prop_count = props(ply)
	st.prop_max = cv.max_props:GetInt()
	return st
end

function GMAI.BuildPlayers()
	local out = {}
	for _, p in ipairs(player.GetAll()) do
		out[#out + 1] = { name = p:Nick(), bot = p:IsBot(), alive = p:Alive() }
	end
	return out
end

-- ---------------------------------------------------------------- events
hook.Add("PlayerSay", "gmai_chat", function(ply, text, team)
	if not IsValid(ply) or not isstring(text) or text == "" then return end
	GMAI.Event({ type = "chat", from = ply:Nick(), text = string.sub(text, 1, 200), team = team and true or false,
		from_bot = GMAI.IsBot(ply) })
	if not GMAI.IsBot(ply) then
		for _, bot in pairs(GMAI.bots) do
			if IsValid(bot) and bot.gmai then bot.gmai.lastSpeaker = ply end
		end
	end
end)

hook.Add("PlayerDeath", "gmai_death", function(victim, inflictor, attacker)
	if not IsValid(victim) then return end
	local wep
	if IsValid(attacker) and attacker:IsPlayer() then wep = weaponName(attacker:GetActiveWeapon()) end
	GMAI.Event({ type = "death", victim = victim:Nick(), attacker = entName(attacker) or "world", weapon = wep })
	if GMAI.IsBot(victim) then
		local b = victim.gmai
		if b.task and b.task.type ~= "follow" then GMAI.FinishTask(victim, false, "you died") end
		GMAI.Nav.Stop(b)
	end
end)

hook.Add("EntityTakeDamage", "gmai_hurt", function(target, dmg)
	if not GMAI.IsBot(target) then return end
	local b = target.gmai
	b.hurtAcc = (b.hurtAcc or 0) + dmg:GetDamage()
	local att = dmg:GetAttacker()
	if IsValid(att) and att ~= target then b.hurtBy = entName(att) end
	if CurTime() > (b.hurtNext or 0) then
		b.hurtNext = CurTime() + 1.5
		timer.Simple(0.5, function()
			if not IsValid(target) or not target.gmai then return end
			local bb = target.gmai
			if (bb.hurtAcc or 0) > 0 then
				GMAI.Event({ type = "hurt", bot = bb.id, attacker = bb.hurtBy, damage = math.floor(bb.hurtAcc) })
				bb.hurtAcc = 0
			end
		end)
	end
end)

hook.Add("PlayerInitialSpawn", "gmai_join", function(ply)
	if ply:IsBot() then return end
	GMAI.Event({ type = "join", name = ply:Nick() })
end)

hook.Add("PlayerDisconnected", "gmai_leave", function(ply)
	if GMAI.IsBot(ply) then return end
	GMAI.Event({ type = "leave", name = ply:Nick() })
end)
