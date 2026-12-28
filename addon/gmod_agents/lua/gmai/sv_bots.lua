-- Bot lifecycle (add/remove/respawn) and console commands.
local cv = GMAI.cv

local function newBrain(entry)
	return {
		id = entry.id, aim_skill = tonumber(entry.aim_skill) or 0.5, entry = entry,
		task = { type = "idle" }, props = {}, nextPid = 1, seed = math.random() * 100,
	}
end

local function applyLook(ply)
	local b = ply.gmai
	if not b then return end
	local e = b.entry
	local mdl = player_manager.TranslatePlayerModel(e.model or "male07")
	if util.IsValidModel(mdl) then ply:SetModel(mdl) end
	if type(e.color) == "table" and #e.color == 3 then
		ply:SetPlayerColor(Vector(tonumber(e.color[1]) or 0.5, tonumber(e.color[2]) or 0.5, tonumber(e.color[3]) or 0.5))
	end
	ply:SetupHands()
end

function GMAI.AddBot(id, caller)
	local entry = GMAI.roster[id]
	if not entry then return false, "unknown bot id '" .. tostring(id) .. "' (daemon roster: " .. table.concat(table.GetKeys(GMAI.roster), ", ") .. ")" end
	if IsValid(GMAI.bots[id]) then return false, id .. " is already in the game" end
	if game.SinglePlayer() then return false, "bots need a multiplayer game (start with maxplayers > 1)" end
	if player.GetCount() >= game.MaxPlayers() then return false, "server is full (maxplayers " .. game.MaxPlayers() .. ")" end
	local ply = player.CreateNextBot(entry.name)
	if not IsValid(ply) then return false, "player.CreateNextBot failed" end
	ply.gmai = newBrain(entry)
	GMAI.bots[id] = ply
	timer.Simple(0.1, function()
		if IsValid(ply) then applyLook(ply) end
	end)
	GMAI.Log("added bot %s (%s)", id, entry.name)
	return true
end

function GMAI.RemoveBot(id)
	local ply = GMAI.bots[id]
	if not IsValid(ply) then
		GMAI.bots[id] = nil
		return false, "no such bot in game"
	end
	if ply.gmai then GMAI.Build.Remove(ply, "all") end
	ply.gmai = nil
	GMAI.bots[id] = nil
	ply:Kick("bot removed")
	return true
end

function GMAI.AutoAdd()
	local list = cv.autoadd:GetString()
	if list == "" then return end
	for id in string.gmatch(list, "[^,%s]+") do
		if GMAI.roster[id] and not IsValid(GMAI.bots[id]) then
			local ok, why = GMAI.AddBot(id)
			if not ok then GMAI.Log("autoadd %s: %s", id, why) end
		end
	end
end

hook.Add("PlayerSpawn", "gmai_spawn", function(ply)
	if not ply.gmai then return end
	local b = ply.gmai
	local keep = b.task and b.task.type == "follow" and IsValid(b.task.ent) -- PlayerDeath leaves "follow" running
	if not keep then b.task = { type = "idle" } end
	b.move, b.build, b.aim, b.lookOverride = nil, nil, nil, nil
	b.jumpQueue, b.crouchUntil, b.typingUntil = 0, 0, 0
	timer.Simple(0, function()
		if IsValid(ply) and ply.gmai then
			applyLook(ply)
			GMAI.Event({ type = "spawned", bot = ply.gmai.id })
		end
	end)
end)

hook.Add("PlayerDisconnected", "gmai_bot_gone", function(ply)
	for id, p in pairs(GMAI.bots) do
		if p == ply then GMAI.bots[id] = nil end
	end
end)

-- ---------------------------------------------------------------- commands
local function reply(ply, fmt, ...)
	local msg = string.format(fmt, ...)
	if IsValid(ply) then ply:PrintMessage(HUD_PRINTCONSOLE, "[gmai] " .. msg) end
	GMAI.Log("%s", msg)
end

GMAI.Commands = {}

local function adminCmd(name, help, fn)
	GMAI.Commands[string.sub(name, 6)] = fn -- "gmai_add" -> "add", also runnable from the daemon
	concommand.Add(name, function(ply, _, args, argStr)
		if not GMAI.IsAdmin(ply) then reply(ply, "%s: superadmin only", name) return end
		fn(ply, args, argStr)
	end, nil, help)
end

-- Admin command queued in the daemon (POST /v1/control/command). Runs with server-console rights.
function GMAI.RunCommand(name, args)
	local fn = GMAI.Commands[name]
	if not fn then GMAI.Log("daemon sent unknown command %s", tostring(name)) return end
	local clean = {}
	for _, a in ipairs(type(args) == "table" and args or {}) do
		if isstring(a) then clean[#clean + 1] = a end
	end
	GMAI.Log("daemon command: gmai_%s %s", name, table.concat(clean, " "))
	local ok, err = pcall(fn, nil, clean, table.concat(clean, " "))
	if not ok then GMAI.Log("command %s failed: %s", name, tostring(err)) end
end

adminCmd("gmai_add", "gmai_add [bot_id|all] - add an AI bot from the daemon roster", function(ply, args)
	if table.Count(GMAI.roster) == 0 then
		reply(ply, "no roster yet - daemon not connected (%s). Check gmai_status.", GMAI.Bridge.lastError)
		return
	end
	local want = args[1]
	local ids = {}
	if want == "all" then
		ids = table.GetKeys(GMAI.roster)
		table.sort(ids)
	elseif want then
		ids = { want }
	else
		for _, id in ipairs(table.GetKeys(GMAI.roster)) do
			if not IsValid(GMAI.bots[id]) then ids = { id } break end
		end
	end
	for _, id in ipairs(ids) do
		local ok, why = GMAI.AddBot(id)
		reply(ply, ok and ("added " .. id) or ("can't add " .. id .. ": " .. why))
	end
end)

adminCmd("gmai_remove", "gmai_remove <bot_id|all> - kick an AI bot and delete its props", function(ply, args)
	local want = args[1]
	if not want then reply(ply, "usage: gmai_remove <bot_id|all>") return end
	local ids = want == "all" and table.GetKeys(GMAI.bots) or { want }
	for _, id in ipairs(ids) do
		local ok, why = GMAI.RemoveBot(id)
		reply(ply, ok and ("removed " .. id) or (id .. ": " .. why))
	end
end)

adminCmd("gmai_list", "list AI bots and what they are doing", function(ply)
	for id, entry in pairs(GMAI.roster) do
		local p = GMAI.bots[id]
		if IsValid(p) and p.gmai then
			local t = p.gmai.task or {}
			reply(ply, "%-10s %-14s IN GAME  hp %d  task %s %s  props %d", id, entry.name, p:Health(), tostring(t.type),
				tostring(t.target or ""), GMAI.CountProps(p))
		else
			reply(ply, "%-10s %-14s not in game", id, entry.name)
		end
	end
end)

adminCmd("gmai_status", "show daemon connection status", function(ply)
	local B = GMAI.Bridge
	reply(ply, "enabled=%s url=%s connected=%s paused=%s failures=%d last_error=%s navmesh=%s",
		tostring(GMAI.Enabled()), cv.url:GetString(), tostring(B.connected), tostring(B.paused), B.failures,
		B.lastError ~= "" and B.lastError or "-", tostring(GMAI.Nav.Available()))
end)

adminCmd("gmai_reconnect", "force a new hello to the daemon (reload roster)", function(ply)
	GMAI.Bridge.helloDone, GMAI.Bridge.nextTry = false, 0
	reply(ply, "reconnecting")
end)

-- Run a tool locally without the daemon, e.g.  gmai_do alex walk_to {"target":"random"}
adminCmd("gmai_do", "gmai_do <bot_id> <tool> [json args] - run an action directly (testing, no LLM)", function(ply, args, argStr)
	local id, tool = args[1], args[2]
	if not id or not tool then reply(ply, "usage: gmai_do <bot_id> <tool> [json args]") return end
	-- args as JSON ({"target":"random"}) or key=value pairs (target=random run=true)
	local json = string.match(argStr or "", "(%b{})")
	local tbl = json and util.JSONToTable(json) or {}
	if not json then
		for i = 3, #args do
			local k, v = string.match(args[i], "^([%w_]+)=(.*)$")
			if k then
				if v == "true" then v = true elseif v == "false" then v = false elseif tonumber(v) then v = tonumber(v) end
				tbl[k] = v
			end
		end
	end
	GMAI.Dispatch({ id = "manual", bot = id, tool = tool, args = tbl })
	reply(ply, "dispatched %s %s %s", id, tool, util.TableToJSON(tbl))
end)

adminCmd("gmai_stopall", "stop every AI bot's current task", function(ply)
	for _, p in pairs(GMAI.bots) do
		if IsValid(p) and p.gmai then GMAI.SetTask(p, { type = "idle" }) end
	end
	reply(ply, "all bots stopped")
end)

adminCmd("gmai_cleanup", "gmai_cleanup [bot_id] - remove props spawned by AI bots", function(ply, args)
	for id, p in pairs(GMAI.bots) do
		if IsValid(p) and p.gmai and (not args[1] or args[1] == id) then
			local _, msg = GMAI.Build.Remove(p, "all")
			reply(ply, "%s: %s", id, msg)
		end
	end
end)

-- Kill switch: freezes everything now; the gmai_enabled change callback (sv_bridge) pauses the daemon.
adminCmd("gmai_killswitch", "EMERGENCY: disable all AI bots (same as gmai_enabled 0)", function(ply)
	RunConsoleCommand("gmai_enabled", "0")
	reply(ply, "KILL SWITCH: bots frozen. 'gmai_enabled 1' resumes.")
end)

adminCmd("gmai_enable", "re-enable AI bots after a kill switch (same as gmai_enabled 1)", function(ply)
	RunConsoleCommand("gmai_enabled", "1")
	reply(ply, "AI bots enabled")
end)

adminCmd("gmai_map", "gmai_map <name> - change the map (bots come back by themselves)", function(ply, args)
	local name = args[1] or ""
	if not string.find(name, "^[%w_%-%.]+$") then reply(ply, "usage: gmai_map <name>") return end
	if not file.Exists("maps/" .. name .. ".bsp", "GAME") then reply(ply, "map %s is not installed", name) return end
	reply(ply, "changing map to %s", name)
	game.ConsoleCommand("changelevel " .. name .. "\n")
end)

-- Testing aid: inject a chat line as if player <name> typed it (bots react; shown to everyone as a test line).
adminCmd("gmai_fakechat", "gmai_fakechat <name> <text...> - pretend a player said something (testing)", function(ply, args)
	local name = args[1]
	local text = table.concat(args, " ", 2)
	if not name or text == "" then reply(ply, "usage: gmai_fakechat <name> <text>") return end
	GMAI.Event({ type = "chat", from = name, text = string.sub(text, 1, 200), team = false, from_bot = false })
	for _, p in ipairs(player.GetHumans()) do p:ChatPrint("(test) " .. name .. ": " .. text) end
	reply(ply, "fake chat from %s: %s", name, text)
end)

-- Every 0.25 s: respawn dead bots (a PlayerDeath hook can be swallowed by other addons) and publish
-- a short status for the overhead label (cl_status.lua): what the bot is doing, thinking/typing, last result.
local function statusText(ply, b)
	local now = CurTime()
	local t = b.task or { type = "idle" }
	local line1 = "idle"
	if t.type ~= "idle" then
		line1 = (string.gsub(t.type, "_", " "))
		if t.target then line1 = line1 .. " " .. tostring(t.target) end
		if t.type == "build" and b.build then line1 = line1 .. string.format(" %d/%d", b.build.i - 1, #b.build.steps) end
	end
	local line2 = ""
	if b.thinkingUntil and b.thinkingUntil > now then line2 = "thinking..."
	elseif b.typingUntil and b.typingUntil > now then line2 = "typing..."
	elseif b.lastRes and now - b.lastRes.t < 8 then line2 = (b.lastRes.ok and "[ok] " or "[fail] ") .. b.lastRes.msg end
	return line1 .. "\n" .. line2
end

timer.Create("gmai_status", 0.25, 0, function()
	for _, ply in pairs(GMAI.bots) do
		local b = IsValid(ply) and ply.gmai
		if b then
			if ply:Alive() then
				b.deadSince = nil
				ply:SetNWString("gmai_status", statusText(ply, b))
			else
				b.deadSince = b.deadSince or CurTime()
				ply:SetNWString("gmai_status", "dead\nrespawning...")
				if CurTime() - b.deadSince > 3 then b.deadSince = nil ply:Spawn() end
			end
		end
	end
end)
