-- gmod-agents: LLM-driven player bots. Entry point.
if SERVER then
	AddCSLuaFile("gmai/cl_gesture.lua")
	AddCSLuaFile("gmai/cl_status.lua")
	include("gmai/sv_core.lua")
	include("gmai/sv_nav.lua")
	include("gmai/sv_build.lua")
	include("gmai/sv_combat.lua")
	include("gmai/sv_control.lua")
	include("gmai/sv_actions.lua")
	include("gmai/sv_state.lua")
	include("gmai/sv_bridge.lua")
	include("gmai/sv_bots.lua")
	MsgC(Color(120, 220, 120), "[gmai] gmod-agents " .. GMAI.VERSION .. " loaded (server)\n")
else
	include("gmai/cl_gesture.lua")
	include("gmai/cl_status.lua")
end
