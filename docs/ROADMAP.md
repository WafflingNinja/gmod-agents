# Roadmap

## Now (after first in-game test)
- Work through the "still to check" list in LUA_UNCERTAINTIES.md with LIVE_TESTING.md.
- Tune aim smoothing, walk speeds and typing speed by watching the bots next to a human.

## Next
- **Physgun handling for real**: bots grab and carry props with the physgun (needs `PhysgunPickup` + driving the held object), instead of spawning props in place.
- **Toolgun visuals**: fire the toolgun with the matching tool mode while welding/roping so the beam effect shows.
- **Vehicles and seats**: `enter_vehicle`, drive to a target.
- **Free-form building**: `place_prop(kind, relative_to="#3", side="top"/"left"...)` for snapping props to each other.
- **Proximity awareness of chat**: only nearby bots react to quiet messages; bots walk over to whoever talks to them.
- **Scoreboard realism**: client-side scoreboard override to show a plausible ping for AI bots (owner's choice).
- **Better insult detection**: optional cheap LLM classifier for messages the keyword classifier is unsure about.
- **Typos and corrections**: occasional human typos ("*fixed") at a configurable rate.

## Later
- Persistent anger with decay across restarts.
- Per-bot daily cost caps in money (price table per model).
- Streaming responses to cut first-token latency.
- Dedicated-server packaging (systemd unit for the daemon).
- More gamemodes (TTT / Murder): needs role-aware prompts and rule knowledge.
