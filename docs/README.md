# Docs

| File | What |
|---|---|
| [../README.md](../README.md) | what it is, quick start |
| [../OVERVIEW.md](../OVERVIEW.md) | one-page summary |
| [SETUP.md](SETUP.md) | install, launch options, providers, convars, commands, MCP |
| [ARCHITECTURE.md](ARCHITECTURE.md) | how the pieces fit, data flow, internals |
| [PROTOCOL.md](PROTOCOL.md) | every HTTP endpoint and JSON shape |
| [TOOLS.md](TOOLS.md) | every tool the model can call |
| [PERSONALITY.md](PERSONALITY.md) | personalities, knobs, provoked-toxicity rules |
| [TROUBLESHOOTING.md](TROUBLESHOOTING.md) | symptoms -> fixes, which logs to read |
| [DESIGN_DECISIONS.md](DESIGN_DECISIONS.md) | why things are the way they are |
| [LUA_UNCERTAINTIES.md](LUA_UNCERTAINTIES.md) | what is verified in game and what still needs checking |
| [LIVE_TESTING.md](LIVE_TESTING.md) | step-by-step live test runbook |
| [ROADMAP.md](ROADMAP.md) | what's next |

## Layout

```
setup_gui.py                                     setup GUI (install addon, pick provider, start/stop daemon)
addon/gmod_agents/lua/autorun/gmai_autorun.lua   entry point
addon/gmod_agents/lua/gmai/                      sv_core sv_nav sv_build sv_combat sv_control
                                                 sv_actions sv_state sv_bridge sv_bots
                                                 cl_gesture cl_status
daemon/                                          python3 -m daemon {run,check,ctl,mcp}
config/gmai.json, config/personalities/, config/blocklist.txt
tests/                                           pytest suite, sim_gmod.py, lua/ stub tests
data/                                            runtime: bot memory, logs (git-ignored)
```
