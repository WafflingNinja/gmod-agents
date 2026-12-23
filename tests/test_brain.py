"""Bot decision logic with a fake clock (no threads)."""

from daemon.brain import Bot
from daemon.pacing import RateLimiter
from daemon.providers import Completion, ProviderError

from conftest import bot_state


class _FakeProvider:
    """Stand-in provider that either raises ProviderError or returns a jump call."""

    def __init__(self, fail: bool = False):
        self.fail = fail
        self.calls = 0
        self.name = "fake-failing" if fail else "fake-working"

    def complete(self, messages, tools, max_tokens, temperature) -> Completion:
        self.calls += 1
        if self.fail:
            raise ProviderError("simulated outage")
        return Completion(calls=[("jump", {"times": 2})], text="", tokens=5)


def make_bot(cfg, clock, seed=7):
    counter = iter(range(1, 10**6))
    return Bot(cfg.bots[0], cfg, RateLimiter(1000), lambda: next(counter), clock=clock, seed=seed)


def join(bot, clock, humans=("Human",)):
    bot.update_state(bot_state(), {"map": "gm_construct", "online": ["alex", *humans], "humans": set(humans)}, clock())


def chat(bot, clock, text, sender="Human"):
    bot.on_event({"type": "chat", "from": sender, "text": text, "from_bot": False}, clock())


def drain(bot, clock, seconds=30.0, step=0.1):
    out = []
    t_end = clock() + seconds
    while clock() < t_end:
        clock.advance(step)
        for a in bot.pop_due(clock()):
            out.append((round(clock.t, 2), a))
    return out


def test_chat_reply_has_typing_delay(make_cfg, clock):
    bot = make_bot(make_cfg(defaults={"typing_cps": 5, "min_think_gap": 0, "idle_interval": 60}), clock)
    join(bot, clock)
    bot.think()  # first look after joining
    drain(bot, clock, 5)
    chat(bot, clock, "hey alex follow me")
    clock.advance(1.0)
    assert bot.should_think(clock())
    t0 = clock()
    bot.think()
    acts = drain(bot, clock, 20)
    tools = [a["tool"] for _, a in acts]
    assert tools[0] in ("typing", "follow")
    assert "follow" in tools and "say" in tools and "typing" in tools
    say_t = next(t for t, a in acts if a["tool"] == "say")
    follow_t = next(t for t, a in acts if a["tool"] == "follow")
    assert follow_t <= t0 + 0.11  # movement is immediate
    assert say_t - t0 >= len("ok coming") / 5 * 0.85  # chat waits for typing


def test_insult_then_roast_then_apology(make_cfg, clock):
    bot = make_bot(make_cfg(), clock)
    join(bot, clock)
    chat(bot, clock, "alex you're trash")
    assert bot.mood.level("Human", clock()) >= 1
    assert bot.memory.data["players"]["human"]["insults"] == 1
    clock.advance(1)
    bot.think()
    says = [a["args"]["text"] for _, a in drain(bot, clock) if a["tool"] == "say"]
    assert says and "human" in says[0].lower()  # roast aimed at the insulter
    chat(bot, clock, "sorry alex")
    assert bot.mood.level("Human", clock()) == 0
    clock.advance(1)
    bot.think()
    says = [a["args"]["text"] for _, a in drain(bot, clock) if a["tool"] == "say"]
    assert says == ["ok fine, we're cool"]


def test_provocation_wears_off(make_cfg, clock):
    bot = make_bot(make_cfg(defaults={"provoke_cooldown": 10, "typing_cps": 40, "chattiness": 0}), clock)
    join(bot, clock)
    chat(bot, clock, "alex you're dumb")
    assert bot.mood.level("Human", clock()) == 1
    clock.advance(11)
    assert bot.mood.level("Human", clock()) == 0
    assert "friendly to everyone" in bot.user_message([], [], clock())


def test_toxic_say_blocked_when_calm(make_cfg, clock):
    bot = make_bot(make_cfg(), clock)
    join(bot, clock)
    res = bot.submit([("say", {"text": "you're trash"})], clock())
    assert res[0]["ok"] is False and "blocked" in res[0]["error"]
    assert bot.stats["blocked_says"] == 1
    assert not drain(bot, clock, 5)
    assert any("blocked" in r["msg"] for r in bot.results)  # model is told


def test_undirected_insult_does_not_provoke_with_many_players(make_cfg, clock):
    cfg = make_cfg(bots=[{"id": "alex", "name": "alex", "personality": "p.md"},
                         {"id": "mira", "name": "mira", "personality": "p.md"}])
    bot = make_bot(cfg, clock)
    join(bot, clock, humans=("Human", "Other"))
    chat(bot, clock, "you're trash", sender="Other")
    assert bot.mood.level("Other", clock()) == 0


def test_conversation_window_counts_as_directed(make_cfg, clock):
    cfg = make_cfg(bots=[{"id": "alex", "name": "alex", "personality": "p.md"},
                         {"id": "mira", "name": "mira", "personality": "p.md"}])
    bot = make_bot(cfg, clock)
    join(bot, clock, humans=("Human", "Other"))
    chat(bot, clock, "hi there")
    bot.submit([("say", {"text": "hey"})], clock())
    clock.advance(5)
    assert bot.is_directed("Human", "what are you doing", clock())
    clock.advance(60)
    assert not bot.is_directed("Human", "what are you doing", clock())
    assert bot.is_directed("Human", "AL! look", clock()) is False  # alias not configured
    assert bot.mentions_me("yo ALEX come")


def test_daemon_only_tools(make_cfg, clock):
    bot = make_bot(make_cfg(), clock)
    join(bot, clock)
    bot.think()
    drain(bot, clock, 2)
    res = bot.submit([("remember", {"note": "likes towers", "player": "Human"}),
                      ("set_attitude", {"player": "Human", "attitude": "provoked"}),
                      ("wait", {"seconds": 10}),
                      ("bogus", {})], clock())
    assert [r["ok"] for r in res] == [True, True, True, False]
    assert bot.memory.data["players"]["human"]["notes"] == ["likes towers"]
    assert bot.mood.level("Human", clock()) == 1
    assert not drain(bot, clock, 2)  # nothing sent to Lua
    assert not bot.should_think(clock())  # waiting


def test_rate_limit_per_bot(make_cfg, clock):
    bot = make_bot(make_cfg(defaults={"max_calls_per_minute": 2, "min_think_gap": 0}), clock)
    join(bot, clock)
    for _ in range(3):
        bot.think()
        clock.advance(0.1)
    assert bot.stats["calls"] == 2 and bot.stats["rate_limited"] == 1


def test_token_budget_stops_calls(make_cfg, clock):
    bot = make_bot(make_cfg(defaults={"max_tokens_per_hour": 100, "min_think_gap": 0}), clock)
    join(bot, clock)
    bot.think()
    calls = bot.stats["calls"]
    bot.budget.add(1000, clock())
    clock.advance(1)
    bot.think()
    assert bot.stats["calls"] == calls and "budget" in bot.last_error


def test_long_say_is_split_into_lines(make_cfg, clock):
    bot = make_bot(make_cfg(), clock)
    join(bot, clock)
    long = "this is a pretty long message. " * 8
    res = bot.submit([("say", {"text": long})], clock())
    assert res[0]["ok"] and len(res[0]["action_ids"]) > 1
    says = [a for _, a in drain(bot, clock, 60) if a["tool"] == "say"]
    assert len(says) == len(res[0]["action_ids"])


def test_not_in_game_never_thinks(make_cfg, clock):
    bot = make_bot(make_cfg(), clock)
    assert not bot.should_think(clock())
    join(bot, clock)
    assert bot.should_think(clock())
    bot.leave_game()
    assert not bot.should_think(clock())


def test_bot_chat_does_not_force_replies(make_cfg, clock):
    bot = make_bot(make_cfg(defaults={"reply_to_bots": 0.0, "chattiness": 0}), clock)
    join(bot, clock)
    bot.think()
    bot.on_event({"type": "chat", "from": "mira", "text": "alex lol", "from_bot": True}, clock())
    assert bot.urgent_at is None


def test_provider_failover_moves_to_next_provider(make_cfg, clock):
    cfg = make_cfg(
        defaults={"min_think_gap": 0, "idle_interval": 60},
        providers={
            "mock": {"type": "mock"},
            "groq": {"type": "openai", "base_url": "http://127.0.0.1:1/v1", "model": "m", "api_key_env": "GROQ_API_KEY"},
            "gemini": {"type": "openai", "base_url": "http://127.0.0.1:1/v1", "model": "m", "api_key_env": "GEMINI_API_KEY"},
        },
        bots=[{"id": "alex", "name": "alex", "personality": "p.md", "provider": "groq", "failover": ["gemini"]}],
    )
    failing, working = _FakeProvider(fail=True), _FakeProvider()
    bot = make_bot(cfg, clock)
    join(bot, clock)
    bot.provider_chain = [failing, working]
    bot.provider_index = 0
    bot.provider = failing

    bot.think()
    assert bot.provider is working
    assert bot.consecutive_errors == 0
    assert bot.last_error == "simulated outage"
    assert working.calls == 0  # switched, not yet invoked

    clock.advance(1.5)
    bot.backoff_until = clock() - 1
    bot.urgent_at = clock()
    bot.think()
    assert working.calls == 1
    assert bot.provider is working


def test_provider_chain_exhaustion_backs_off(make_cfg, clock):
    cfg = make_cfg(
        defaults={"min_think_gap": 0, "idle_interval": 60},
        providers={"mock": {"type": "mock"}, "groq": {"type": "openai", "base_url": "http://127.0.0.1:1/v1", "model": "m"}},
        bots=[{"id": "alex", "name": "alex", "personality": "p.md", "provider": "groq"}],
    )
    failing = _FakeProvider(fail=True)
    bot = make_bot(cfg, clock)
    join(bot, clock)
    bot.provider_chain = [failing]
    bot.provider_index = 0
    bot.provider = failing

    bot.think()
    assert bot.provider is failing
    assert bot.consecutive_errors == 1
    assert bot.last_error == "simulated outage"
    assert bot.backoff_until > clock()
