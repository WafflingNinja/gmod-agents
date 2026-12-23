-- Client side: overhead label above AI bots showing what they are doing (status text set by sv_bots.lua).
-- Perf: outlined text costs ~25 draw calls per line per frame (and PostPlayerDraw can run several times per frame);
-- use a 2-call drop shadow instead and cache the parsed status string.
local MAX_DIST = 2500 ^ 2
local WHITE, GREY, GREEN, RED = Color(255, 255, 255), Color(190, 190, 190), Color(120, 255, 140), Color(255, 120, 120)
local SHADOW = Color(0, 0, 0, 220)

local parsed = {} -- text -> { line1, line2, colour }
local function parse(text)
	local p = parsed[text]
	if p then return p end
	local line1, line2 = string.match(text, "^([^\n]*)\n?(.*)$")
	local c = GREY
	if string.sub(line2, 1, 4) == "[ok]" then c = GREEN elseif string.sub(line2, 1, 6) == "[fail]" then c = RED end
	p = { line1, line2, c }
	if table.Count(parsed) > 64 then parsed = {} end
	parsed[text] = p
	return p
end

local function shadowText(str, font, y, col, valign)
	draw.SimpleText(str, font, 1, y + 1, SHADOW, TEXT_ALIGN_CENTER, valign)
	draw.SimpleText(str, font, 0, y, col, TEXT_ALIGN_CENTER, valign)
end

hook.Add("PostPlayerDraw", "gmai_status", function(ply)
	local text = ply:GetNWString("gmai_status", "")
	if text == "" or not ply:Alive() then return end
	local lp = LocalPlayer()
	if not IsValid(lp) or lp:GetPos():DistToSqr(ply:GetPos()) > MAX_DIST then return end
	local p = parse(text)
	local pos = ply:GetPos() + Vector(0, 0, ply:OBBMaxs().z + 8)
	local ang = Angle(0, lp:EyeAngles().y - 90, 90)
	cam.Start3D2D(pos, ang, 0.2)
		shadowText(p[1], "DermaLarge", 0, WHITE, TEXT_ALIGN_BOTTOM)
		if p[2] ~= "" then shadowText(p[2], "DermaDefaultBold", 4, p[3], TEXT_ALIGN_TOP) end
	cam.End3D2D()
end)
