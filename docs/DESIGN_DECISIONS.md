# Design decisions

Decisions fixed by the owner (own server only, Lua addon + Python daemon over localhost HTTP, OpenAI-compatible providers + mock + MCP, chat via PlayerSay/Say, provoked-only toxicity) are not repeated here. These are the choices made while building.

| # | Decision | Why |
|---|---|---|
| 1 | **Short-poll, not long-poll.** GMod POSTs `/v1/sync` every 0.3 s, one request in flight. | GMod's `HTTP()` has no streaming and long-poll would hold the only in-flight slot; 0.3 s is well under human reaction time and costs nothing on loopback. |
| 2 | **One `/v1/sync` carries everything** (state, events, results up; actions down). | One round trip per poll, simple to simulate and test (`tests/sim_gmod.py`). |
| 3 | **JSON config** (`config/gmai.json`), not YAML. | Stdlib only, GMod also speaks JSON. Comments go in `_comment` keys. |
| 4 | **Zero runtime dependencies**, threads + `ThreadingHTTPServer` + `urllib`. | Nothing to install; blocking urllib calls are simplest in one thread per bot. pytest is the only dev dependency. |
| 5 | **Stateless prompts.** Each decision = system prompt + one compact user message (state, attitude, memory, earlier chat, NEW events, results). No chat history of the LLM conversation itself. | Light models stay cheap and do not drift; context is bounded (~1-1.5k chars per turn). |
| 6 | **Typing delay is applied in the daemon** (release time per chat line) and a `typing` hint goes to Lua immediately. | Testable in Python; Lua only has to stop and look at the person. Thinking time counts as reading time. |
| 7 | **Provoked state = numeric anger per player with linear decay**, levels at >0.3 / >=1.5 / >=2.5, apology resets. Keyword classifier + model override (`set_attitude`). | Deterministic and testable; the model gets the state as text instead of deciding on its own whether to be toxic. |
| 8 | **Daemon-side output guard**: insulting lines are dropped while the bot is calm; blocklist always. | "Only toxic after being provoked" is enforced, not just requested. The model is told the line was blocked. |
| 9 | **No slurs in the repo.** `blocklist.txt` ships with generic self-harm patterns; the owner adds words. | Keeps hateful terms out of the codebase; the prompt rule plus the calm-guard cover most cases. |
| 10 | **Bots admit being AI when sincerely asked.** | Other people may join the server; the bots should not deceive them about that. Stated in `_base.md`, editable by the owner. |
| 11 | **Props are spawned through sandbox's `GMODSpawnProp`** with a synthetic trace, entity captured with a temporary `PlayerSpawnedProp` hook. | Limits, prop protection, undo, cleanup, spawn effect and counts behave exactly like a human's spawn. |
| 12 | **Structures are templates** (wall, tower, ramp, platform, stairs, fort, bridge) built prop-by-prop in Lua at human pace. | An LLM is bad at 3D coordinates; templates give good-looking builds from one tool call. Single `spawn_prop` + `weld`/`rope`/`freeze` cover free-form building. |
| 13 | **Prop ids are small per-bot numbers (`#3`)**. | Easy for a model to reference; entity indexes are long and meaningless. |
| 14 | **Own A* over the navmesh** with an expansion cap, plus string pulling and stuck recovery. | `PathFollower` is for NextBot entities, not player bots. |
| 15 | **The addon respawns dead bots itself** (status timer in `sv_bots.lua`, ~3 s after death). | The base gamemode's `PlayerDeathThink` should do it, but other addons can swallow death hooks; an explicit timer is predictable. |
| 16 | **Bot ids vs names**: config `id` (stable, lowercase, used in commands/protocol) and `name` (what players see). | Names can change or clash; ids cannot. |
| 17 | **`external` provider** = no brain. | One switch to drive a bot from MCP/curl/`gmai_do`, and to test Lua mechanics without the mock brain interfering. |
| 18 | **`--force-provider`** CLI flag. | Ship a real multi-provider config and still test everything offline with `--force-provider mock`. |
| 19 | **Kill switch is a convar** (`gmai_enabled`) whose change callback also pauses the daemon; `gmai_killswitch` is a shortcut. | Works from the server console even if the daemon is down; nothing queues up while frozen. |
| 20 | **Admin-only commands** (superadmin or listen-server host). | Bots can spawn props and weapons. |
| 21 | **Mock provider is keyword-scripted** and returns an OpenAI-shaped response parsed by the real parser. | The whole pipeline (parse, validate, guard, pacing, protocol) runs in tests with no network. |
| 22 | **Gestures via own net message** to clients. | Base gamemode has no Lua path to play custom gestures for a bot. |
| 23 | **CLI providers (`opencode`, `claude`)** get the tool list in the prompt and answer with a JSON array of calls, parsed by the same fallback as small local models. Each call runs in an empty temp dir with the CLI's own tools disabled. | Lets people use a subscription CLI they already have instead of an API key. Slower (process start per decision). |
| 24 | **Chat discipline in the daemon**: a bot may not speak again within `SAY_GAP` (12 s) unless a human spoke since; finished one-shots in `QUIET_TOOLS` do not wake the model. | Keeps bots from reacting to their own finished actions and to each other in a loop that floods chat. |
