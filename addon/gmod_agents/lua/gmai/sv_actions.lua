-- Turns daemon actions ({id, bot, tool, args}) into bot behaviour.
-- Each handler returns ok, msg, final  (or nothing = no result to report).
local Nav, Build, Combat = GMAI.Nav, GMAI.Build, GMAI.Combat
local A = {}
GMAI.Actions = A

util.AddNetworkString("gmai_gesture")

local GESTURES = {
	wave = ACT_GMOD_GESTURE_WAVE, agree = ACT_GMOD_GESTURE_AGREE, disagree = ACT_GMOD_GESTURE_DISAGREE,
	laugh = ACT_GMOD_TAUNT_LAUGH, salute = ACT_GMOD_TAUNT_SALUTE, cheer = ACT_GMOD_TAUNT_CHEER,
	dance = ACT_GMOD_TAUNT_DANCE, bow = ACT_GMOD_GESTURE_BOW, becon = ACT_GMOD_GESTURE_BECON,
	robot = ACT_GMOD_TAUNT_ROBOT, zombie = ACT_GMOD_GESTURE_TAUNT_ZOMBIE, muscle = ACT_GMOD_TAUNT_MUSCLE,
}

local function num(v, default, lo, hi)
	v = tonumber(v) or default
	return math.Clamp(v, lo, hi)
end

local function glance(b, pos, seconds)
	if pos then b.lookOverride = { pos = pos, untilT = CurTime() + (seconds or 1) } end
end

local function holdTool(ply)
	if ply:HasWeapon("gmod_tool") then ply:SelectWeapon("gmod_tool") end
end

function A.walk_to(ply, b, a, args)
	local tgt = GMAI.ResolveTarget(ply, args.target)
	if not tgt then return false, "can't find " .. tostring(args.target), true end
	if tgt.ent == ply then return false, "that's you", true end
	local isPly = tgt.kind == "player" or tgt.kind == "npc"
	GMAI.SetTask(ply, { type = "walk_to", target = tostring(args.target), ent = isPly and tgt.ent or nil,
		action = a, status = "walking" })
	Nav.MoveTo(b, tgt.pos, { run = args.run == true, tolerance = isPly and 90 or 50, dynamic = isPly })
	return true, "walking", false
end

function A.follow(ply, b, a, args)
	local p = GMAI.FindPlayer(args.player)
	if not IsValid(p) then return false, "no player called " .. tostring(args.player), true end
	if p == ply then return false, "can't follow yourself", true end
	GMAI.SetTask(ply, { type = "follow", target = p:Nick(), ent = p, distance = num(args.distance, 120, 40, 800),
		action = a, status = "following" })
	return true, "following " .. p:Nick(), false
end

function A.stop(ply, b, a)
	GMAI.SetTask(ply, { type = "idle" })
	b.lookOverride, b.jumpQueue, b.crouchUntil = nil, 0, 0
	return true, "stopped", true
end

function A.look_at(ply, b, a, args)
	local tgt = GMAI.ResolveTarget(ply, args.target)
	if not tgt then return false, "can't find " .. tostring(args.target), true end
	b.lookOverride = { ent = tgt.ent, pos = tgt.pos, untilT = CurTime() + num(args.seconds, 3, 0.5, 30) }
	return true, "looking", true
end

function A.jump(ply, b, a, args)
	b.jumpQueue = num(args.times, 1, 1, 5)
	return true, "jumped", true
end

function A.crouch(ply, b, a, args)
	b.crouchUntil = CurTime() + num(args.seconds, 1.5, 0.2, 10)
	return true, "crouching", true
end

function A.thinking(ply, b, a, args)
	b.thinkingUntil = args.on and CurTime() + 30 or 0 -- 30 s cap in case the 'off' never arrives
end

function A.typing(ply, b, a, args)
	b.typingUntil = CurTime() + num(args.seconds, 2, 0, 15)
end

function A.say(ply, b, a, args)
	if not isstring(args.text) then return false, "empty message", true end
	-- clean first, then check exactly the string that is sent
	local text = string.Trim((string.gsub(args.text, "[%c]", " ")))
	text = string.Trim(string.sub(text, 1, 126))
	if text == "" then return false, "empty message", true end
	-- chat-command addons (ULX, DarkRP...) would run "!cmd" / "/cmd" as a command
	if string.find(text, "^[!/]") then return false, "messages must not start with ! or /", true end
	local now = CurTime()
	b.sayTimes = b.sayTimes or {}
	while b.sayTimes[1] and now - b.sayTimes[1] > 5 do table.remove(b.sayTimes, 1) end
	if #b.sayTimes >= 3 then return false, "chat rate limit (3 per 5 s)", true end
	table.insert(b.sayTimes, now)
	ply:Say(text, args.team == true)
	b.typingUntil = 0
end

function A.gesture(ply, b, a, args)
	local act = GESTURES[args.name]
	if not act then return false, "unknown gesture", true end
	net.Start("gmai_gesture")
	net.WriteEntity(ply)
	net.WriteUInt(act, 16)
	net.Broadcast()
	return true, args.name, true
end

function A.spawn_prop(ply, b, a, args)
	local model = GMAI.PROPS[args.kind]
	if not model then return false, "unknown prop kind", true end
	local spot
	if isstring(args.near) and args.near ~= "" then
		local tgt = GMAI.ResolveTarget(ply, args.near)
		if not tgt then return false, "can't find " .. args.near, true end
		spot = Build.SpotNear(ply, tgt)
	else
		spot = Build.SpotInFront(ply, math.Rand(110, 170))
	end
	local ent, pid = Build.SpawnProp(ply, model, spot, nil, args.freeze == true)
	if not ent then return false, pid, true end
	glance(b, spot, 1.2)
	return true, "spawned #" .. pid .. " " .. args.kind, true
end

function A.build(ply, b, a, args)
	GMAI.SetTask(ply, { type = "build", target = args.structure, action = a, status = "building" })
	local ok, why = Build.Start(ply, b, args.structure, num(args.size, 1, 1, 4), a)
	if not ok then
		b.task = { type = "idle" }
		return false, why, true
	end
	return true, "started building " .. args.structure, false
end

function A.build_design(ply, b, a, args)
	local steps, skipped = Build.ParseDesign(args.parts)
	if #steps == 0 then return false, "no usable parts; format: kind x y z pitch yaw roll color; ...", true end
	local name = string.sub(tostring(args.name or "design"), 1, 40)
	GMAI.SetTask(ply, { type = "build", target = name, action = a, status = "building" })
	local ok, why = Build.StartSteps(ply, b, name, steps, Build.DesignDistance(steps), a)
	if not ok then
		b.task = { type = "idle" }
		return false, why, true
	end
	return true, string.format("started building %s: %d parts%s", name, #steps, skipped > 0 and (", " .. skipped .. " bad parts skipped") or ""), false
end

local function edit(fn)
	return function(ply, b, a, ...)
		local ok, msg, pos = fn(ply, ...)
		if ok then
			holdTool(ply)
			glance(b, pos, 1.0)
		end
		return ok, msg, true
	end
end

A.weld = function(ply, b, a, args) return edit(Build.Weld)(ply, b, a, args.a, args.b) end
A.rope = function(ply, b, a, args) return edit(Build.Rope)(ply, b, a, args.a, args.b, tonumber(args.slack)) end
A.freeze = function(ply, b, a, args)
	return edit(Build.Freeze)(ply, b, a, args.prop, args.frozen ~= false)
end
A.remove_prop = function(ply, b, a, args) return edit(Build.Remove)(ply, b, a, args.prop) end

function A.equip(ply, b, a, args)
	local ok, msg = Combat.Equip(ply, args.weapon)
	return ok, msg, true
end

function A.attack(ply, b, a, args)
	local ok, why = Combat.Start(ply, b, args.target, num(args.seconds, 15, 1, 60), a)
	if not ok then return false, why, true end
	return true, "fighting " .. tostring(args.target), false
end

function A.flee(ply, b, a, args)
	local ok, why = Combat.StartFlee(ply, b, args.from, num(args.seconds, 6, 1, 30), a)
	if not ok then return false, why, true end
	return true, "running", false
end

function A.use(ply, b, a)
	b.useUntil = CurTime() + 0.25
	local e = ply:GetEyeTrace().Entity
	return true, IsValid(e) and ("used " .. (e:IsPlayer() and e:Nick() or GMAI.PropKind(e))) or "pressed use on nothing", true
end

function A.noclip(ply, b, a, args)
	local on = args.on == true
	if on and not GMAI.cv.noclip:GetBool() then return false, "noclip disabled for bots", true end
	if hook.Run("PlayerNoClip", ply, on) == false and on then return false, "server does not allow noclip", true end
	ply:SetMoveType(on and MOVETYPE_NOCLIP or MOVETYPE_WALK)
	return true, on and "flying" or "walking", true
end

-- ---------------------------------------------------------------- dispatcher
-- These would leave a half-finished build behind. "stop" and fighting still interrupt it.
local WAITS_FOR_BUILD = { walk_to = true, follow = true, build = true, build_design = true }

function GMAI.Dispatch(a)
	if type(a) ~= "table" or not isstring(a.tool) or not isstring(a.bot) then return end
	local ply = GMAI.bots[a.bot]
	if not IsValid(ply) or not ply.gmai then return end
	local fn = A[a.tool]
	if not fn then
		GMAI.Result(ply, a, false, "unknown tool " .. a.tool, true)
		return
	end
	if type(a.args) ~= "table" then a.args = {} end
	if not ply:Alive() and a.tool ~= "say" and a.tool ~= "typing" and a.tool ~= "thinking" then
		GMAI.Result(ply, a, false, "you are dead", true)
		return
	end
	if WAITS_FOR_BUILD[a.tool] and ply.gmai.build then
		GMAI.Result(ply, a, false, "you are still building, let it finish (or call stop first)", true)
		return
	end
	local okCall, ok, msg, final = pcall(fn, ply, ply.gmai, a, a.args)
	if not okCall then
		GMAI.Log("action %s for %s failed: %s", a.tool, ply:Nick(), tostring(ok))
		GMAI.Result(ply, a, false, "internal error", true)
		return
	end
	if ok ~= nil then GMAI.Result(ply, a, ok, msg, final) end
end
