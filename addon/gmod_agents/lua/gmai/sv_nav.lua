-- Navmesh A* pathing, path following and stuck recovery.
GMAI.Nav = GMAI.Nav or {}
local Nav = GMAI.Nav

local MAX_EXPANSIONS = 5000   -- ponytail: hard cap keeps one search < a few ms; raise for huge maps
local MAX_STEP_UP = 58        -- player jump height (normal jump power)
local MAX_DROP = 400          -- don't walk off higher ledges
local WAYPOINT_RADIUS = 28
local NM_CROUCH = NAV_MESH_CROUCH or 1
local NM_JUMP = NAV_MESH_JUMP or 2
local NM_AVOID = NAV_MESH_AVOID or 128

-- tiny binary heap of {f, area}
local function push(h, f, a)
	h[#h + 1] = { f, a }
	local i = #h
	while i > 1 do
		local p = math.floor(i / 2)
		if h[p][1] <= h[i][1] then break end
		h[p], h[i] = h[i], h[p]
		i = p
	end
end

local function pop(h)
	local top = h[1]
	local last = table.remove(h)
	if #h > 0 then
		h[1] = last
		local i = 1
		while true do
			local l, r, s = i * 2, i * 2 + 1, i
			if h[l] and h[l][1] < h[s][1] then s = l end
			if h[r] and h[r][1] < h[s][1] then s = r end
			if s == i then break end
			h[s], h[i] = h[i], h[s]
			i = s
		end
	end
	return top and top[2]
end

function Nav.Available()
	return navmesh.IsLoaded() and navmesh.GetNavAreaCount() > 0
end

-- Returns list of {pos=Vector, jump=bool, crouch=bool} or nil, reason.
function Nav.FindPath(startPos, goalPos)
	if not Nav.Available() then return nil, "no navmesh" end
	local start = navmesh.GetNearestNavArea(startPos, false, 300, false, true)
	local goal = navmesh.GetNearestNavArea(goalPos, false, 600, false, true)
	if not IsValid(start) or not IsValid(goal) then return nil, "target is off the navmesh" end
	if start == goal then return { { pos = goalPos } } end

	local goalCenter = goal:GetCenter()
	local open, came, g, closed = {}, {}, {}, {}
	local sid = start:GetID()
	g[sid] = 0
	push(open, start:GetCenter():Distance(goalCenter), start)
	local expansions, found = 0, false

	while #open > 0 do
		local cur = pop(open)
		local cid = cur:GetID()
		if cur == goal then found = true break end
		if not closed[cid] then
			closed[cid] = true
			expansions = expansions + 1
			if expansions > MAX_EXPANSIONS then return nil, "path too long" end
			for _, nb in ipairs(cur:GetAdjacentAreas()) do
				local nid = nb:GetID()
				if not closed[nid] then
					local dz = cur:ComputeAdjacentConnectionHeightChange(nb)
					if dz <= MAX_STEP_UP and dz >= -MAX_DROP then
						local cost = cur:GetCenter():Distance(nb:GetCenter())
						if nb:IsUnderwater() then cost = cost * 3 end
						if nb:HasAttributes(NM_CROUCH) then cost = cost * 1.5 end
						if nb:HasAttributes(NM_AVOID) then cost = cost * 4 end
						if dz > 20 then cost = cost + 40 end
						local ng = g[cid] + cost
						if not g[nid] or ng < g[nid] then
							g[nid] = ng
							came[nid] = cur
							push(open, ng + nb:GetCenter():Distance(goalCenter), nb)
						end
					end
				end
			end
		end
	end
	if not found then return nil, "no path" end

	local chain = { goal }
	local id = goal:GetID()
	while came[id] do
		local prev = came[id]
		table.insert(chain, 1, prev)
		id = prev:GetID()
	end

	local path, prevPos = {}, startPos
	for i = 2, #chain do
		local a = chain[i]
		local entry = a:GetClosestPointOnArea(prevPos) or a:GetCenter()
		local p = LerpVector(0.35, entry, a:GetCenter())
		local dz = chain[i - 1]:ComputeAdjacentConnectionHeightChange(a)
		path[#path + 1] = {
			pos = p,
			jump = dz > 18 or a:HasAttributes(NM_JUMP),
			crouch = a:HasAttributes(NM_CROUCH),
		}
		prevPos = p
	end
	path[#path + 1] = { pos = goalPos }
	return path
end

-- Start moving toward a position. opts: run, tolerance, dynamic (goal moves, repath often)
function Nav.MoveTo(b, goal, opts)
	opts = opts or {}
	b.move = {
		goal = goal, run = opts.run, tolerance = opts.tolerance or 48, dynamic = opts.dynamic,
		path = nil, idx = 1, repathAt = 0, stuck = 0, lastCheck = CurTime(), lastPos = nil,
		strafeUntil = 0, strafeDir = 1, failed = nil,
	}
end

function Nav.UpdateGoal(b, goal)
	if not b.move then return end
	if b.move.goal:DistToSqr(goal) > 80 * 80 then
		b.move.goal = goal
		b.move.repathAt = math.min(b.move.repathAt, CurTime() + 0.3)
	end
	b.move.goal = goal
end

function Nav.Stop(b)
	b.move = nil
end

local function hullClear(ply, from, to)
	local tr = util.TraceHull({
		start = from + Vector(0, 0, 20), endpos = to + Vector(0, 0, 20),
		mins = Vector(-14, -14, 0), maxs = Vector(14, 14, 44),
		filter = ply, mask = MASK_PLAYERSOLID,
	})
	return not tr.Hit
end

local function repath(ply, b, m)
	local path, why = Nav.FindPath(ply:GetPos(), m.goal)
	if not path then
		-- no navmesh / no path: walk straight and rely on stuck recovery
		path = { { pos = m.goal } }
		m.noPath = why
	else
		m.noPath = nil
	end
	m.path, m.idx = path, 1
	m.repathAt = CurTime() + (m.dynamic and 1.0 or 10)
	if GMAI.cv.debug:GetInt() >= 2 then
		local last = ply:GetPos()
		for _, wp in ipairs(path) do
			debugoverlay.Line(last, wp.pos, 3, Color(0, 255, 0), true)
			last = wp.pos
		end
	end
end

-- Called every tick while b.move is set.
-- Returns: dir (2D unit Vector or nil), flags {jump, crouch, run}, status ("moving"|"arrived"|"stuck")
function Nav.Steer(ply, b)
	local m = b.move
	if not m then return nil, {}, "idle" end
	local pos = ply:GetPos()
	local now = CurTime()
	local toGoal = m.goal - pos
	if toGoal:Length2D() <= m.tolerance and math.abs(toGoal.z) < 72 then
		return nil, {}, "arrived"
	end
	if not m.path or now >= m.repathAt then repath(ply, b, m) end

	-- advance waypoints
	while m.idx < #m.path and (m.path[m.idx].pos - pos):Length2D() < WAYPOINT_RADIUS do
		m.idx = m.idx + 1
	end
	-- cheap string pulling: skip a waypoint if the next one is directly reachable
	local nxt = m.path[m.idx + 1]
	if nxt and not m.path[m.idx].jump and math.abs(nxt.pos.z - pos.z) < 40 and hullClear(ply, pos, nxt.pos) then
		m.idx = m.idx + 1
	end
	local wp = m.path[m.idx]
	local flags = { run = m.run, crouch = wp.crouch }

	-- stuck detection every 0.5 s
	if now - m.lastCheck >= 0.5 then
		if m.lastPos and m.lastPos:DistToSqr(pos) < 10 * 10 and ply:GetVelocity():Length2D() < 40 then
			m.stuck = m.stuck + 1
		else
			m.stuck = math.max(0, m.stuck - 1)
		end
		m.lastPos, m.lastCheck = pos, now
		if m.stuck == 2 then flags.jump = true end
		if m.stuck == 3 then flags.jump = true flags.crouch = true end
		if m.stuck == 4 or m.stuck == 6 then
			m.strafeUntil = now + 0.7
			m.strafeDir = math.random() < 0.5 and -1 or 1
		end
		if m.stuck == 5 then m.repathAt = 0 end
		if m.stuck >= 8 then return nil, {}, "stuck" end
	end

	local dir = wp.pos - pos
	dir.z = 0
	if dir:LengthSqr() < 1 then return nil, flags, "moving" end
	dir:Normalize()
	if now < m.strafeUntil then
		local right = dir:Angle():Right()
		dir = (right * m.strafeDir - dir * 0.3)
		dir:Normalize()
	end

	-- hop over low obstacles directly ahead
	local knee = util.TraceHull({ start = pos + Vector(0, 0, 18), endpos = pos + Vector(0, 0, 18) + dir * 36,
		mins = Vector(-12, -12, 0), maxs = Vector(12, 12, 8), filter = ply, mask = MASK_PLAYERSOLID })
	if knee.Hit and knee.HitNormal.z < 0.7 then
		local head = util.TraceHull({ start = pos + Vector(0, 0, 60), endpos = pos + Vector(0, 0, 60) + dir * 36,
			mins = Vector(-12, -12, 0), maxs = Vector(12, 12, 8), filter = ply, mask = MASK_PLAYERSOLID })
		if not head.Hit then flags.jump = true end
	end
	if wp.jump and (wp.pos - pos):Length2D() < 90 and wp.pos.z - pos.z > 18 then flags.jump = true end
	return dir, flags, "moving", wp.pos
end
