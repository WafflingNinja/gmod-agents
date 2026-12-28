-- HTTP bridge to the local daemon (short-poll). No binary modules.
local cv = GMAI.cv
local B = {}
GMAI.Bridge = B

B.connected = false
B.helloDone = false
B.fresh = true -- until the first successful hello: this addon load has no bots yet
B.inflight = false
B.inflightSince = 0
B.nextTry = 0
B.failures = 0
B.paused = false
B.lastError = ""

local function headers()
	local h = {}
	local tok = GMAI.Token()
	if tok ~= "" then h["X-GMAI-Token"] = tok end
	return h
end

local function request(method, path, tbl, onOk, onFail)
	local url = string.TrimRight(cv.url:GetString(), "/") .. path
	local req = {
		url = url, method = method, headers = headers(), timeout = 5,
		success = function(code, body)
			if code ~= 200 then onFail("HTTP " .. tostring(code) .. " " .. string.sub(body or "", 1, 120)) return end
			local data = util.JSONToTable(body or "")
			if type(data) ~= "table" then onFail("bad JSON from daemon") return end
			onOk(data)
		end,
		failed = function(reason) onFail(tostring(reason)) end,
	}
	if tbl then
		req.body = util.TableToJSON(tbl)
		req.type = "application/json"
	end
	local ok = HTTP(req)
	if ok == false then onFail("HTTP() refused the request") end
end
B.Request = request

local function onFailure(reason)
	B.inflight = false
	B.failures = B.failures + 1
	B.lastError = reason
	if B.connected or B.failures == 1 then
		GMAI.Log("daemon unreachable at %s (%s). Is it running? Local HTTP needs the -allowlocalhttp launch option.", cv.url:GetString(), reason)
	end
	B.connected = false
	B.helloDone = false
	B.nextTry = CurTime() + math.min(10, 1 + B.failures)
end

function B.Hello()
	GMAI.ReadFiles()
	B.inflight, B.inflightSince = true, CurTime()
	request("POST", "/v1/hello", {
		map = game.GetMap(), server = GetHostName(), addon_version = GMAI.VERSION, max_players = game.MaxPlayers(),
		fresh = B.fresh,
	}, function(data)
		B.inflight = false
		B.helloDone, B.connected, B.failures, B.fresh = true, true, 0, false
		GMAI.roster = {}
		for _, e in ipairs(data.roster or {}) do
			if type(e) == "table" and isstring(e.id) and isstring(e.name) then GMAI.roster[e.id] = e end
		end
		GMAI.Log("connected to daemon %s, roster: %s", tostring(data.daemon_version), table.concat(table.GetKeys(GMAI.roster), ", "))
		GMAI.AutoAdd()
	end, onFailure)
end

function B.Sync()
	local bots = {}
	for id, ply in pairs(GMAI.bots) do
		if GMAI.Enabled() and IsValid(ply) and ply.gmai then
			local ok, st = pcall(GMAI.BuildState, ply)
			if ok then bots[id] = st else GMAI.Log("state error for %s: %s", id, tostring(st)) end
		end
	end
	local events, results = GMAI.pendingEvents, GMAI.pendingResults
	GMAI.pendingEvents, GMAI.pendingResults = {}, {}
	B.inflight, B.inflightSince = true, CurTime()
	request("POST", "/v1/sync", {
		map = game.GetMap(), time = CurTime(), enabled = GMAI.Enabled(), players = GMAI.BuildPlayers(),
		bots = bots, events = events, results = results,
	}, function(data)
		B.inflight = false
		B.connected, B.failures = true, 0
		B.paused = data.paused == true
		for _, c in ipairs(data.commands or {}) do
			if type(c) == "table" and isstring(c.command) then GMAI.RunCommand(c.command, c.args) end
		end
		if B.paused or not GMAI.Enabled() then return end
		local n = 0
		for _, a in ipairs(data.actions or {}) do
			n = n + 1
			if n > 64 then break end -- ponytail: bounded per poll; daemon keeps the rest
			GMAI.Dispatch(a)
		end
	end, function(reason)
		-- keep chat/events and results for the next attempt (bounded)
		for i = #results, 1, -1 do
			if #GMAI.pendingResults < 100 then table.insert(GMAI.pendingResults, 1, results[i]) end
		end
		for i = #events, 1, -1 do
			if #GMAI.pendingEvents < 100 then table.insert(GMAI.pendingEvents, 1, events[i]) end
		end
		onFailure(reason)
	end)
end

local function poll()
	local now = CurTime()
	-- kill switch on: no bot state, no actions; still poll slowly so admin commands (enable) work
	if not GMAI.Enabled() then
		if now < (B.nextDisabledPoll or 0) then return end
		B.nextDisabledPoll = now + 2
	end
	if B.inflight then
		if now - B.inflightSince < 8 then return end
		B.inflight = false -- request lost, carry on
	end
	if now < B.nextTry then return end
	if not B.helloDone then B.Hello() else B.Sync() end
end

timer.Create("gmai_sync", cv.poll:GetFloat(), 0, function()
	local ok, err = pcall(poll)
	if not ok then GMAI.Log("bridge error: %s", tostring(err)) end
end)

cvars.AddChangeCallback("gmai_poll_interval", function(_, _, new)
	timer.Adjust("gmai_sync", math.Clamp(tonumber(new) or 0.3, 0.1, 5))
end, "gmai")

cvars.AddChangeCallback("gmai_daemon_url", function()
	B.helloDone, B.connected, B.nextTry = false, false, 0
end, "gmai")

-- Kill switch also pauses the daemon so nothing queues up while bots are frozen.
cvars.AddChangeCallback("gmai_enabled", function(_, _, new)
	local paused = tonumber(new) ~= 1
	request("POST", "/v1/control/pause", { paused = paused }, function() end, function() end)
	if paused then
		for _, p in pairs(GMAI.bots) do
			if IsValid(p) and p.gmai then GMAI.SetTask(p, { type = "idle" }) end
		end
		GMAI.Log("KILL SWITCH: AI bots disabled")
	else
		B.nextTry = 0
		GMAI.Log("AI bots enabled")
	end
end, "gmai")
