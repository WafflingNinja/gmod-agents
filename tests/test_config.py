import json

import pytest

from daemon.config import ConfigError, load_config, parse_config
from conftest import ROOT


def test_example_config_loads_with_four_bots():
    cfg = load_config(ROOT / "config" / "gmai.json")
    assert [b.id for b in cfg.bots] == ["alex", "mira", "dez", "toby"]
    assert cfg.providers["deepseek"].api_key_env == "DEEPSEEK_API_KEY"
    assert cfg.providers["local"].api_key_env is None
    assert "NEVER use slurs" in cfg.base_prompt
    for b in cfg.bots:
        assert "never slurs" in b.personality_text  # toxicity rule lives in every personality
    assert cfg.blocklist and cfg.port == 27099 and cfg.host == "127.0.0.1"


def test_force_provider_mock_overrides_every_bot():
    cfg = load_config(ROOT / "config" / "gmai.json", force_provider="mock")
    assert {b.provider.type for b in cfg.bots} == {"mock"}


def test_force_provider_unknown_rejected():
    with pytest.raises(ConfigError, match="force-provider"):
        load_config(ROOT / "config" / "gmai.json", force_provider="nope")


def test_api_key_read_from_env_only(monkeypatch):
    cfg = load_config(ROOT / "config" / "gmai.json")
    p = cfg.providers["deepseek"]
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert p.api_key() is None
    monkeypatch.setenv("DEEPSEEK_API_KEY", "secret-from-env")
    assert p.api_key() == "secret-from-env"


def test_plain_api_key_in_config_is_refused(make_cfg):
    with pytest.raises(ConfigError, match="api_key_env"):
        make_cfg(providers={"x": {"type": "openai", "base_url": "http://a/v1", "model": "m", "api_key": "sk-123"}})


def test_api_key_env_must_look_like_a_var_name(make_cfg):
    with pytest.raises(ConfigError, match="NAME"):
        make_cfg(providers={"x": {"type": "openai", "base_url": "http://a/v1", "model": "m", "api_key_env": "sk-abc-123"}})


@pytest.mark.parametrize("ptype", ["opencode", "claude"])
def test_cli_provider_needs_model(make_cfg, ptype):
    with pytest.raises(ConfigError, match="model is required"):
        make_cfg(providers={"x": {"type": ptype}})
    assert make_cfg(providers={"x": {"type": ptype, "model": "m"}}).providers["x"].type == ptype


def test_token_from_env(make_cfg, monkeypatch):
    monkeypatch.setenv("MY_TOK", "t0k")
    assert make_cfg(server={"token_env": "MY_TOK"}).token == "t0k"


@pytest.mark.parametrize("bot, err", [
    ({"id": "Bad Id", "name": "x", "personality": "p.md"}, "id must match"),
    ({"id": "a", "name": "", "personality": "p.md"}, "name"),
    ({"id": "a", "name": "a", "personality": "missing.md"}, "cannot read"),
    ({"id": "a", "name": "a", "personality": "p.md", "provider": "ghost"}, "not defined"),
    ({"id": "a", "name": "a", "personality": "p.md", "temper": 99}, "out of range"),
    ({"id": "a", "name": "a", "personality": "p.md", "player_color": [2, 0, 0]}, "player_color"),
    ({"id": "a", "name": "a"}, "personality"),
])
def test_bad_bot_entries(make_cfg, bot, err):
    with pytest.raises(ConfigError, match=err):
        make_cfg(bots=[bot])


def test_duplicate_ids_and_names(make_cfg):
    with pytest.raises(ConfigError, match="duplicate bot id"):
        make_cfg(bots=[{"id": "a", "name": "a", "personality": "p.md"}, {"id": "a", "name": "b", "personality": "p.md"}])
    with pytest.raises(ConfigError, match="duplicate bot name"):
        make_cfg(bots=[{"id": "a", "name": "Al", "personality": "p.md"}, {"id": "b", "name": "al", "personality": "p.md"}])


def test_defaults_applied_and_overridden(make_cfg):
    cfg = make_cfg(bots=[{"id": "a", "name": "a", "personality": "p.md", "typing_cps": 3}])
    b = cfg.bots[0]
    assert b.typing_cps == 3 and b.max_tokens == 220 and b.provider.type == "mock"
    assert b.roster_entry()["model"] == "male07"


def test_empty_bots_rejected(tmp_path):
    with pytest.raises(ConfigError, match="bots"):
        parse_config({"bots": []}, tmp_path)


def test_shipped_bots_run_without_keys(monkeypatch):
    for var in ("DEEPSEEK_API_KEY", "GATEWAY_API_KEY", "GROQ_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    cfg = load_config(ROOT / "config" / "gmai.json")
    types = {b.id: b.provider.type for b in cfg.bots}
    # the other three bots still ship on the offline mock brain so a fresh clone runs key-free
    assert types["mira"] == "mock" and types["dez"] == "mock" and types["toby"] == "mock"
    # alex ships on groq with a failover chain so a key outage falls through to the next provider
    assert types["alex"] == "openai"
    assert [p.name for p in cfg.bots[0].failovers] == ["gemini", "haiku_cli"]
    assert {"haiku", "deepseek", "local"} <= set(cfg.providers)  # real examples stay defined


@pytest.mark.parametrize("key", ["server", "limits", "providers", "defaults"])
@pytest.mark.parametrize("bad", [None, [], "x", 3])
def test_non_object_sections_raise_config_error(make_cfg, key, bad):
    with pytest.raises(ConfigError, match=key):
        make_cfg(**{key: bad})


@pytest.mark.parametrize("top", [
    {"server": {"port": "abc"}},
    {"server": {"port": 1.5}},
    {"server": {"port": True}},
    {"server": {"host": 5, "token_env": 5}},
    {"limits": {"global_calls_per_minute": "lots"}},
    {"base_prompt": 5},
    {"blocklist": ["x"]},
    {"data_dir": 5},
    {"providers": {"x": {"type": "mock", "timeout": "soon"}}},
    {"providers": {"x": {"type": "mock", "timeout": None}}},
    {"providers": {"x": {"type": "mock", "extra_headers": []}}},
    {"providers": {"x": {"type": "mock", "extra_headers": {"a": 1}}}},
    {"providers": {"x": {"type": "mock", "api_key_env": ["A"]}}},
])
def test_wrong_typed_values_raise_config_error(make_cfg, top):
    with pytest.raises(ConfigError):
        make_cfg(**top)


@pytest.mark.parametrize("extra", [
    {"personality": 5}, {"provider": ["mock"]}, {"temper": "hot"}, {"aliases": None},
])
def test_wrong_typed_bot_values_raise_config_error(make_cfg, extra):
    with pytest.raises(ConfigError):
        make_cfg(bots=[{"id": "a", "name": "a", "personality": "p.md", **extra}])


@pytest.mark.parametrize("aliases", ["al", ["al", ""], ["  "], [1], {"a": 1}])
def test_aliases_must_be_list_of_nonempty_strings(make_cfg, aliases):
    with pytest.raises(ConfigError, match="aliases"):
        make_cfg(bots=[{"id": "a", "name": "a", "personality": "p.md", "aliases": aliases}])


def test_aliases_lowercased(make_cfg):
    cfg = make_cfg(bots=[{"id": "a", "name": "a", "personality": "p.md", "aliases": ["Al"]}])
    assert cfg.bots[0].aliases == ["al"]


@pytest.mark.parametrize("timeout", [0, -5])
def test_timeout_must_be_positive(make_cfg, timeout):
    with pytest.raises(ConfigError, match="timeout"):
        make_cfg(providers={"x": {"type": "claude", "model": "m", "timeout": timeout}})


def test_utf8_bom_files_are_read(tmp_path):
    (tmp_path / "p.md").write_bytes(b"\xef\xbb\xbfPersonality: bom.")
    (tmp_path / "block.txt").write_bytes(b"\xef\xbb\xbfbadword\n")
    raw = {"blocklist": "block.txt", "bots": [{"id": "a", "name": "a", "personality": "p.md"}]}
    cfg_path = tmp_path / "gmai.json"
    cfg_path.write_bytes(b"\xef\xbb\xbf" + json.dumps(raw).encode("utf-8"))
    cfg = load_config(cfg_path)
    assert cfg.bots[0].personality_text == "Personality: bom."
    assert cfg.blocklist[0].pattern == "badword"


def test_non_utf8_file_is_config_error(tmp_path):
    (tmp_path / "p.md").write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(ConfigError, match="cannot read"):
        parse_config({"bots": [{"id": "a", "name": "a", "personality": "p.md"}]}, tmp_path)


@pytest.mark.parametrize("url", ["https://YOUR-GATEWAY.example/v1", "https://api.example.com/v1", "http://example/v1"])
def test_placeholder_provider_host_is_rejected(make_cfg, url):
    providers = {"gw": {"type": "openai", "base_url": url, "model": "m"}}
    with pytest.raises(ConfigError, match="placeholder"):
        make_cfg(providers=providers, bots=[{"id": "a", "name": "a", "personality": "p.md", "provider": "gw"}])


def test_unused_placeholder_provider_is_fine(make_cfg):
    providers = {"gw": {"type": "openai", "base_url": "https://YOUR-GATEWAY.example/v1", "model": "m"}}
    assert make_cfg(providers=providers).providers["gw"].type == "openai"


def test_real_host_is_not_a_placeholder(make_cfg):
    providers = {"gw": {"type": "openai", "base_url": "https://api.deepseek.com/v1", "model": "m"}}
    cfg = make_cfg(providers=providers, bots=[{"id": "a", "name": "a", "personality": "p.md", "provider": "gw"}])
    assert cfg.bots[0].provider.name == "gw"
