-- Per-tick control of every AI bot via the StartCommand hook:
-- movement, smooth human-like aim, jumping/crouching, idle behaviour.
local Nav = GMAI.Nav

function GMAI.SetTask(ply, task)
	local b = ply.gmai
	local old = b.task
	if old and old.action and not old.finished and old ~= task then
		old.finished = true
		GMAI.Result(ply, old.action, true, "interrupted by " .. tostring(task.type), false)
	end
	if task.type ~= "build" then b.build = nil end
	Nav.Stop(b)
	b.task = task
end

function GMAI.FinishTask(ply, ok, msg)
	local b = ply.gmai
	local t = b.task
	if t and t.action and not t.finished then
		t.finished = true
		GMAI.Result(ply, t.action, ok, msg, true)
	end
	b.task = { type = "idle" }
	Nav.Stop(b)
end

-- ---------------------------------------------------------------- aim
local function smoothAim(ply, b, targetPos, rate)
	local cur = b.aim or ply:EyeAngles()
	local want
	if targetPos then
		want = (targetPos - ply:EyePos()):Angle()
	else
		want = Angle(0, cur.y, 0)
	end
	-- tiny hand drift so the view is never perfectly still
	local t = CurTime() + (b.seed or 0)
	want.p = want.p + math.sin(t * 0.9) * 0.6
	want.y = want.y + math.sin(t * 0.63) * 0.9

	local dt = FrameTime()
	local f = 1 - math.exp(-rate * dt)
	local maxStep = 600 * dt
	local dp = math.Clamp(math.AngleDifference(want.p, cur.p) * f, -maxStep, maxStep)
	local dy = math.Clamp(math.AngleDifference(want.y, cur.y) * f, -maxStep, maxStep)
	b.aim = Angle(math.Clamp(cur.p + dp, -89, 89), math.NormalizeAngle(cur.y + dy), 0)
end

local function closestVisiblePlayer(ply, maxDist)
	local best, bestD = nil, maxDist * maxDist
	for _, p in ipairs(player.GetAll()) do
		if p ~= ply and p:Alive() then
			local d = p:GetPos():DistToSqr(ply:GetPos())
			if d < bestD and GMAI.CanSee(ply, p) then best, bestD = p, d end
		end
	end
	return best
end

local function idleLook(ply, b, now)
	if now > (b.idleNext or 0) then
		b.idleNext = now + math.Rand(1.5, 5)
		local r = math.random()
		local near = closestVisiblePlayer(ply, 700)
		if near and r < 0.6 then
			b.idleLook = { ent = near }
		elseif r < 0.9 then
			local ang = Angle(math.Rand(-12, 18), (b.aim and b.aim.y or 0) + math.Rand(-110, 110), 0)
			b.idleLook = { pos = ply:EyePos() + ang:Forward() * 400 }
		end
		if math.random() < 0.07 then
			b.shuffleUntil = now + math.Rand(0.15, 0.4)
			b.shuffleDir = math.random() < 0.5 and -1 or 1
		end
	end
	local l = b.idleLook
	if l then
		if l.ent then
			if IsValid(l.ent) then return l.ent:EyePos() end
			b.idleLook = nil
		else
			return l.pos
		end
	end
end

-- ---------------------------------------------------------------- tasks
local function followTick(ply, b, task)
	local t = task.ent
	if not IsValid(t) or not t:IsPlayer() then
		GMAI.FinishTask(ply, false, "lost the player")
		return
	end
	local d = t:GetPos():Distance(ply:GetPos())
	if d > task.distance + 60 or (b.move and d > task.distance) then
		if not b.move then
			Nav.MoveTo(b, t:GetPos(), { run = d > 450, tolerance = task.distance, dynamic = true })
		end
		Nav.UpdateGoal(b, t:GetPos())
		b.move.run = d > 450 or t:KeyDown(IN_SPEED)
		task.status = "following"
	else
		Nav.Stop(b)
		task.status = "next to them"
	end
	if not t:Alive() then task.status = "waiting (they are dead)" end
	if d < task.distance + 200 then return t:EyePos() end
end

local function noclipSteer(ply, b, cmd)
	local m = b.move
	local to = m.goal + Vector(0, 0, 40) - ply:GetPos()
	if to:Length() < m.tolerance then return "arrived" end
	return "moving", m.goal + Vector(0, 0, 60)
end

-- ---------------------------------------------------------------- main tick
local function tick(ply, cmd)
	local b = ply.gmai
	cmd:ClearMovement()
	cmd:ClearButtons()
	if not GMAI.Enabled() then
		if b.aim then cmd:SetViewAngles(b.aim) end
		return
	end
	if not ply:Alive() then return end -- the gmai_status timer (sv_bots.lua) respawns dead bots

	local now = CurTime()
	local task = b.task or { type = "idle" }
	local dir, aimPos, buttons, flags = nil, nil, 0, {}
	local rate = 6

	if task.type == "attack" then
		local d, ap, bt, fl = GMAI.Combat.Tick(ply, b, task)
		dir, aimPos, buttons, flags = d, ap, bt or 0, fl or {}
		rate = 6 + 14 * (b.aim_skill or 0.5)
	elseif task.type == "follow" then
		aimPos = followTick(ply, b, task)
	elseif task.type == "walk_to" then
		if IsValid(task.ent) then Nav.UpdateGoal(b, task.ent:GetPos()) end
	elseif task.type == "flee" then
		if now > task.deadline then GMAI.FinishTask(ply, true, "got away") end
	elseif task.type == "build" then
		aimPos = GMAI.Build.Tick(ply, b)
		rate = 5
	end
	task = b.task

	-- path following
	local lookAhead
	if not dir and b.move then
		if ply:GetMoveType() == MOVETYPE_NOCLIP then
			local status, la = noclipSteer(ply, b, cmd)
			if status == "arrived" then
				Nav.Stop(b)
				if task.type == "walk_to" then GMAI.FinishTask(ply, true, "arrived") end
			else
				lookAhead = la
				local spd = b.move.run and 1000 or 400
				cmd:SetForwardMove(spd)
				aimPos = aimPos or la
			end
		else
			local d, fl, status, wp = Nav.Steer(ply, b)
			if status == "arrived" then
				Nav.Stop(b)
				if task.type == "walk_to" or task.type == "flee" then GMAI.FinishTask(ply, true, "arrived") end
			elseif status == "stuck" then
				Nav.Stop(b)
				if task.type ~= "idle" then GMAI.FinishTask(ply, false, "stuck, can't get there") end
			else
				dir = d
				for k, v in pairs(fl) do flags[k] = flags[k] or v end
				if wp then lookAhead = wp + Vector(0, 0, 60) end
			end
		end
	end

	-- where to look
	local ov = b.lookOverride
	if ov and now > ov.untilT then b.lookOverride, ov = nil, nil end
	if not aimPos and ov then
		aimPos = IsValid(ov.ent) and (ov.ent.EyePos and ov.ent:EyePos() or ov.ent:WorldSpaceCenter()) or ov.pos
	end
	local typing = now < (b.typingUntil or 0)
	if not aimPos and typing and IsValid(b.lastSpeaker) and b.lastSpeaker:GetPos():DistToSqr(ply:GetPos()) < 900 * 900 then
		aimPos = b.lastSpeaker:EyePos()
	end
	if not aimPos and lookAhead then aimPos = lookAhead end
	if not aimPos and task.type == "idle" then aimPos = idleLook(ply, b, now) end
	smoothAim(ply, b, aimPos, rate)

	-- people stop to type
	if typing and task.type == "idle" then dir = nil end
	if not dir and task.type == "idle" and now < (b.shuffleUntil or 0) then
		local right = Angle(0, b.aim.y, 0):Right()
		dir = right * (b.shuffleDir or 1)
		flags.slow = true
	end

	-- movement
	if dir then
		local speed = flags.run and ply:GetRunSpeed() or ply:GetWalkSpeed()
		if flags.slow then speed = speed * 0.4 end
		if flags.run then buttons = bit.bor(buttons, IN_SPEED) end
		local yaw = Angle(0, b.aim.y, 0)
		cmd:SetForwardMove(dir:Dot(yaw:Forward()) * speed)
		cmd:SetSideMove(dir:Dot(yaw:Right()) * speed)
		if ply:WaterLevel() >= 2 then buttons = bit.bor(buttons, IN_JUMP) end
	end

	-- jump / crouch / use
	local onGround = ply:IsOnGround()
	if onGround and now > (b.nextJump or 0) then
		if flags.jump or (b.jumpQueue or 0) > 0 then
			buttons = bit.bor(buttons, IN_JUMP)
			b.nextJump = now + math.Rand(0.45, 0.7)
			if (b.jumpQueue or 0) > 0 and not flags.jump then b.jumpQueue = b.jumpQueue - 1 end
			b.airCrouch = flags.crouch
		end
	end
	if flags.crouch or now < (b.crouchUntil or 0) or (b.airCrouch and not onGround) then
		buttons = bit.bor(buttons, IN_DUCK)
	end
	if onGround and now > (b.nextJump or 0) - 0.3 then b.airCrouch = nil end
	if now < (b.useUntil or 0) then buttons = bit.bor(buttons, IN_USE) end

	cmd:SetViewAngles(b.aim)
	ply:SetEyeAngles(b.aim)
	cmd:SetButtons(bit.bor(cmd:GetButtons(), buttons))
end

hook.Add("StartCommand", "gmai_control", function(ply, cmd)
	if not ply.gmai then return end
	local ok, err = pcall(tick, ply, cmd)
	if not ok then
		ply.gmai.errCount = (ply.gmai.errCount or 0) + 1
		if ply.gmai.errCount % 200 == 1 then GMAI.Log("control error for %s: %s", ply:Nick(), tostring(err)) end
	end
end)
