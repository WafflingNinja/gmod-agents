# Personalities and the provoked-toxicity rules

## Files

- `config/personalities/_base.md` is prepended to every bot's system prompt: how to play like a normal person, chat style, when to fight, and the attitude rules.
- One file per personality (`chill_builder.md`, `joker.md`, `competitive.md`, `quiet_helper.md`). Each repeats the toxicity rule so it survives if someone swaps the base prompt.
- A bot picks its file with `"personality": "personalities/<file>.md"` in `config/gmai.json`.

System prompt = `_base.md` + personality file + `Your in-game name: <name>`. The user message each turn is the compact state report (see `daemon/summary.py`), which includes an `Attitude:` line.

To add a personality: copy a file, change the description and style, keep the "Attitude rule" paragraph, point a bot at it.

## Per-bot knobs (config/gmai.json)

| Key | Default | Effect |
|---|---|---|
| `typing_cps` | 7 | typing speed in characters/second (human: 4-10) |
| `chattiness` | 0.6 | chance to think right away when a human says something that is not aimed at this bot |
| `reply_to_bots` | 0.25 | chance to react quickly when another AI bot names this bot (prevents bot-bot chat loops) |
| `temper` | 1.0 | multiplier on anger points (2 = thin-skinned, 0.5 = chill) |
| `provoke_cooldown` | 180 | seconds for one anger point to fade |
| `aim_skill` | 0.5 | 0..1, combat aim error / turn speed / headshot chance |
| `think_interval` / `idle_interval` / `min_think_gap` | 2.5 / 9 / 1.0 | decision pacing (s) |
| `max_calls_per_minute`, `max_tokens`, `max_tokens_per_hour`, `temperature` | 20, 220, 80000, 0.8 | cost guard and sampling |

## Provoked state machine (daemon/persona.py)

Tracked per bot, per player, in the daemon. The model is told the state; it does not own it.

```
            insult aimed at bot (+1, strong insult +2, x temper)
            killed by player (+0.3)       model: set_attitude provoked (anger >= 1)
  friendly ──────────────────────────────> annoyed (anger > 0.3)
     ^                                         │ more insults
     │ anger decays 1 point per                v
     │ provoke_cooldown seconds            provoked (anger >= 1.5)
     │                                         │ more insults
     │ apology ("sorry", "my bad", ...)        v
     └──────── (anger -> 0 immediately) ── furious (anger >= 2.5, capped at 4)
```

- **Insult detection** (`classify`): strong forms (`fuck you`, `fuck off`, `stfu`, `shut up`, `kys`, ...) count 2; second-person insults (`you're trash`, `ur so bad`, `u suck`) count 1; a bare insult word counts 1 only if the message names the bot (`alex is a clown`). Negations (`you're not bad`) and casual swearing at the game (`this map is shit`) do not count. `are you a bot?` is not an insult.
- **Directed?** An insult only counts if it is aimed at this bot: the message names the bot (name, alias, or first part of the name), or the player is in a conversation with it (the bot spoke to them within the last 25 s), or it is a 1-human, 1-bot server.
- **Apology** (`sorry`, `sry`, `my bad`, `my b`, `apologise`, `didn't mean`, `no offense`, `jk`...) from a player the bot is angry at clears the anger and leaves an "apologised Ns ago, you're cool again (maybe a bit wary)" note for 2 minutes.
- **Model override:** `set_attitude(player, "provoked")` raises anger to at least 1 (for rudeness the keyword heuristic missed), `set_attitude(player, "calm")` forgives.
- **Memory:** insults, apologies and kills are counted per player in `data/<bot>.json`, so a bot remembers who was rude last time (it does not stay angry across restarts; the anger itself is in-memory only).

What the model sees, e.g.:
```
Attitude: bob: PROVOKED (2/3) because they said "fuck you alex" 12s ago. You may swear at and roast bob (only bob). Calms in ~330s or if they apologise.
```
With nobody provoking it: `Attitude: friendly to everyone.`

## Hard limits on bot output (daemon side, not just prompt)

1. **Calm means clean.** If the bot is not angry at anyone and tries to say something the insult classifier flags, the line is dropped, counted as `blocked_says`, and the model is told `message blocked (toxic while calm); stay friendly`.
2. **Blocklist always applies.** Every outgoing line is checked against `config/blocklist.txt` (regexes, case-insensitive), even while provoked. Add any slur or phrase you never want typed. The shipped list only contains self-harm phrases ("kys" etc.); it deliberately does not ship slurs.
3. **Prompt rule (in every personality file):** profanity and roasting about gameplay, builds, aim and choices only. Never slurs, never insults about race, ethnicity, religion, gender, sexuality, disability or other protected traits, no threats of real-world harm, nothing sexual, no telling people to hurt themselves. Only toward the player who provoked it.

## Honesty

`_base.md` tells bots not to announce they are AI, but to admit it if someone sincerely asks. Nextbots also have the SteamID `BOT` and (most likely) a 0 ping in the scoreboard, so a curious player can tell anyway. See DESIGN_DECISIONS.md.
