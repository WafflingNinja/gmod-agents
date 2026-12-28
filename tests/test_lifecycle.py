"""When bots may think, act and come back: failover, disconnects, death, pause, map change, shutdown."""

import json
import threading
import time

import pytest

from daemon.brain import MAX_PENDING_EVENTS
from daemon.providers import ClaudeCLIProvider, Completion, OpenCodeProvider, ProviderError, make_provider
from daemon.config import ProviderConfig
from daemon.server import Daemon

from conftest import bot_state

TWO_PROVIDERS = {"mock": {"type": "mock"}, "backup": {"type": "mock"}, "external": {"type": "external"}}


class Fails:
    def complete(self, *a):
        raise ProviderError("boom")

    def close(self):
        pass


class Works:
    def __init__(self, calls=()):
        self.n, self.calls = 0, list(calls)

    def complete(self, *a):
        self.n += 1
        return Completion(calls=list(self.calls), tokens=1)

    def close(self):
        pass


def make_daemon(make_cfg, clock, failover=("backup",), bots=("alex",)):
    cfg = make_cfg(providers=TWO_PROVIDERS, bots=[
        {"id": b, "name": b, "personality": "p.md", "provider": "mock", "failover": list(failover)} for b in bots])
    return Daemon(cfg, clock=clock, seed=1)


def sync(d, bots=("alex",), alive=True, **kw):
    return d.sync({"map": "m", "players": [{"name": "Human", "bot": False}],
                   "bots": {b: bot_state(b, alive=alive) for b in bots}, **kw})


def use(bot, *providers):
    bot.provider_chain, bot.provider, bot.provider_index = list(providers), providers[0], 0


# ---------- failover ----------
def test_failover_works_with_real_provider_classes(make_cfg, clock):
    d = make_daemon(make_cfg, clock)
    sync(d)
    bot = d.bots["alex"]
    use(bot, Fails(), make_provider(ProviderConfig(name="backup", type="mock"), 1))
    bot.think()  # raised AttributeError: Provider classes have no .name
    assert bot.provider_index == 1


def test_primary_provider_is_retried_after_a_while(make_cfg, clock):
    d = make_daemon(make_cfg, clock)
    bot = d.bots["alex"]
    primary, backup = Works(), Works()
    use(bot, Fails(), backup)
    sync(d)
    bot.think()
    bot.provider_chain[0] = primary
    clock.advance(10)
    bot.think()
    assert (primary.n, backup.n) == (0, 1)
    clock.advance(600)
    bot.think()
    assert primary.n == 1


def test_exhausted_chain_starts_over_with_growing_backoff(make_cfg, clock):
    d = make_daemon(make_cfg, clock)
    bot = d.bots["alex"]
    use(bot, Fails(), Fails())
    waits = []
    for _ in range(3):
        bot.think()
        bot.think()
        assert bot.provider_index == 0
        waits.append(bot.backoff_until - clock())
        clock.advance(60)
    assert waits == sorted(waits) and waits[0] < waits[-1]


def test_external_is_never_a_failover_brain(make_cfg, clock):
    bot = make_daemon(make_cfg, clock, failover=("external",)).bots["alex"]
    assert None not in bot.provider_chain


# ---------- no pointless LLM calls ----------
def test_no_thinking_after_gmod_disappears(make_cfg, clock):
    d = make_daemon(make_cfg, clock)
    bot = d.bots["alex"]
    sync(d)
    assert bot.should_think(clock())
    clock.advance(60)
    assert not bot.should_think(clock())
    sync(d)
    assert bot.should_think(clock())


def test_no_thinking_while_dead_and_queued_moves_are_dropped(make_cfg, clock):
    d = make_daemon(make_cfg, clock)
    bot = d.bots["alex"]
    sync(d)
    bot.submit([("jump", {}), ("say", {"text": "hi"})], clock())
    clock.advance(30)
    tools = [a["tool"] for a in sync(d, alive=False)["actions"]]
    assert "jump" not in tools and "say" in tools
    assert not bot.should_think(clock())
    sync(d)
    assert bot.should_think(clock())


# ---------- pause ----------
def test_error_in_flight_during_pause_does_not_resume_thinking(make_cfg, clock):
    d = make_daemon(make_cfg, clock, failover=())
    bot = d.bots["alex"]
    sync(d)

    class PausesThenFails(Fails):
        def complete(self, *a):
            d.set_paused(True)
            raise ProviderError("late")

    use(bot, PausesThenFails())
    bot.think()
    clock.advance(120)
    sync(d)
    assert not bot.should_think(clock())
    d.set_paused(False)
    assert bot.should_think(clock())


def test_actions_decided_during_pause_never_run(make_cfg, clock):
    d = make_daemon(make_cfg, clock)
    bot = d.bots["alex"]
    sync(d)

    class PausesThenActs(Works):
        def complete(self, *a):
            d.set_paused(True)
            return Completion(calls=[("jump", {})])

    use(bot, PausesThenActs())
    bot.think()
    assert d.control_act("alex", {"tool": "jump"})["ok"] is False
    d.set_paused(False)
    assert [a for a in sync(d)["actions"] if a["tool"] == "jump"] == []


# ---------- absent bots ----------
def test_absent_bot_does_not_collect_chat(make_cfg, clock):
    d = make_daemon(make_cfg, clock, bots=("alex", "mira"))
    chat = [{"type": "chat", "from": "Human", "text": f"hi {i}"} for i in range(100)]
    sync(d, events=chat)
    assert d.bots["mira"].new_events == []
    assert 0 < len(d.bots["alex"].new_events) <= MAX_PENDING_EVENTS
    assert d.bots["alex"].new_events[-1]["text"] == "hi 99"


# ---------- map change ----------
def hello(d, fresh=True):
    return d.hello({"map": "m2", "max_players": 8, "fresh": fresh})


def commands(d):
    return d.sync({"map": "m2"})["commands"]


def test_bots_come_back_after_a_map_change(make_cfg, clock):
    d = make_daemon(make_cfg, clock, bots=("alex", "mira"))
    sync(d)
    clock.advance(90)
    hello(d)
    assert commands(d) == [{"command": "add", "args": ["alex"]}]


def test_bots_do_not_come_back_when_removed_or_after_a_long_break(make_cfg, clock):
    d = make_daemon(make_cfg, clock)
    sync(d)
    sync(d, bots=())  # gmai_remove
    hello(d)
    assert commands(d) == []
    sync(d)
    clock.advance(3600)
    hello(d)
    assert commands(d) == []


def test_reconnect_without_addon_reload_adds_nothing(make_cfg, clock):
    d = make_daemon(make_cfg, clock)
    sync(d)
    hello(d, fresh=False)
    assert commands(d) == []


def test_health_reports_kill_switch_and_slots(make_cfg, clock):
    d = make_daemon(make_cfg, clock)
    hello(d)
    sync(d, enabled=False)
    st = d.status()
    assert st["game_enabled"] is False and st["max_players"] == 8
    sync(d)  # an older addon does not send the field
    assert d.status()["game_enabled"] is True


def test_resent_result_is_counted_once(make_cfg, clock):
    d = make_daemon(make_cfg, clock)
    r = {"bot": "alex", "id": "a1", "tool": "walk_to", "ok": True, "msg": "arrived", "final": True}
    sync(d, results=[r])
    sync(d, results=[r])
    assert len(d.bots["alex"].results) == 1


def test_reply_to_an_old_map_is_dropped(make_cfg, clock):
    d = make_daemon(make_cfg, clock)
    bot = d.bots["alex"]
    sync(d)

    class MapChangesMeanwhile(Works):
        def complete(self, *a):
            hello(d)
            sync(d)
            return Completion(calls=[("jump", {})])

    use(bot, MapChangesMeanwhile())
    bot.think()
    assert [a for a in sync(d)["actions"] if a["tool"] == "jump"] == []


def test_short_pause_during_a_request_drops_its_reply(make_cfg, clock):
    d = make_daemon(make_cfg, clock)
    bot = d.bots["alex"]
    sync(d)

    class PausedMeanwhile(Works):
        def complete(self, *a):
            d.set_paused(True)
            d.set_paused(False)
            return Completion(calls=[("jump", {})])

    use(bot, PausedMeanwhile())
    bot.think()
    assert [a for a in sync(d)["actions"] if a["tool"] == "jump"] == []


def test_a_large_resent_backlog_is_counted_once(make_cfg, clock):
    d = make_daemon(make_cfg, clock)
    rs = [{"bot": "alex", "id": f"a{i}", "tool": "jump", "ok": True, "msg": "", "final": True} for i in range(150)]
    sync(d, results=rs)
    sync(d, results=rs)
    assert len(d.bots["alex"].results) == 150


# ---------- shutdown ----------
def test_stop_saves_every_memory_quickly_even_mid_request(make_cfg):
    d = make_daemon(make_cfg, time.monotonic, bots=("alex", "mira", "dez"))
    release, entered = threading.Event(), threading.Semaphore(0)

    class Hangs(Works):
        def complete(self, *a):
            entered.release()
            release.wait(20)
            return Completion()

    for b in d.bots.values():
        use(b, Hangs())
    sync(d, bots=("alex", "mira", "dez"))
    d.start()
    try:
        for _ in d.bots:
            assert entered.acquire(timeout=5)
        t0 = time.monotonic()
        d.stop()
        assert time.monotonic() - t0 < 5
        for b in d.bots:
            assert "human" in json.loads((d.cfg.data_dir / f"{b}.json").read_text())["players"]
    finally:
        release.set()


# ---------- readable CLI errors ----------
@pytest.mark.parametrize("cls,out,want", [
    (ClaudeCLIProvider, json.dumps({"usage": {"x": "y" * 400}, "is_error": True, "result": "You've hit your limit"}), "hit your limit"),
    (OpenCodeProvider, "\x1b[91mError\x1b[0m: request failed\n" + "\n" * 5 + "Free usage limit reached", "Free usage limit reached"),
])
def test_cli_failure_says_why(cls, out, want, tmp_path, monkeypatch):
    script = tmp_path / "fakecli"
    (tmp_path / "out.txt").write_text(out, encoding="utf-8")
    script.write_text(f"#!/bin/sh\ncat '{tmp_path}/out.txt'\nexit 1\n", encoding="utf-8")
    script.chmod(0o755)
    p = cls(ProviderConfig(name="cli", type="claude", model="m"))
    monkeypatch.setattr(p, "command", lambda: [str(script)])
    with pytest.raises(ProviderError) as e:
        p.complete([{"role": "user", "content": "x"}], [], 10, 0)
    p.close()
    assert want in str(e.value) and "\x1b" not in str(e.value) and "\n" not in str(e.value)
