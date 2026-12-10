-- Client side: overhead label above AI bots showing what they are doing (status text set by sv_bots.lua).
local MAX_DIST = 2500 ^ 2
local WHITE, GREY, GREEN, RED = Color(255, 255, 255), Color(190, 190, 190), Color(120, 255, 140), Color(255, 120, 120)

hook.Add("PostPlayerDraw", "gmai_status", function(ply)
	local text = ply:GetNWString("gmai_status", "")
	if text == "" or not ply:Alive() then return end
	local lp = LocalPlayer()
	if not IsValid(lp) or lp:GetPos():DistToSqr(ply:GetPos()) > MAX_DIST then return end
	local line1, line2 = string.match(text, "^([^\n]*)\n?(.*)$")
	local pos = ply:GetPos() + Vector(0, 0, ply:OBBMaxs().z + 8)
	local ang = Angle(0, lp:EyeAngles().y - 90, 90)
	cam.Start3D2D(pos, ang, 0.2)
		draw.SimpleTextOutlined(line1, "DermaLarge", 0, 0, WHITE, TEXT_ALIGN_CENTER, TEXT_ALIGN_BOTTOM, 2, color_black)
		if line2 ~= "" then
			local c = GREY
			if string.sub(line2, 1, 4) == "[ok]" then c = GREEN elseif string.sub(line2, 1, 6) == "[fail]" then c = RED end
			draw.SimpleTextOutlined(line2, "DermaDefaultBold", 0, 4, c, TEXT_ALIGN_CENTER, TEXT_ALIGN_TOP, 2, color_black)
		end
	cam.End3D2D()
end)
