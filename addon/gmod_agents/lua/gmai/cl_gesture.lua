-- Client side: play gestures/taunts sent for AI bots (bots cannot run the engine "act" command).
net.Receive("gmai_gesture", function()
	local ply = net.ReadEntity()
	local act = net.ReadUInt(16)
	if not IsValid(ply) or not ply:IsPlayer() then return end
	ply:AnimRestartGesture(GESTURE_SLOT_CUSTOM, act, true)
end)
