import pytest

from daemon.config import ConfigError, load_config, parse_config
from conftest import ROOT


def test_example_config_loads_with_four_bots():
    cfg = load_config(ROOT / "config" / "gmai.json")
    assert [b.id for b in cfg.bots] == ["alex", "mira", "dez", "toby"]
    assert cfg.bot("dez").provider.api_key_env == "DEEPSEEK_API_KEY"
    assert cfg.bot("toby").provider.api_key_env is None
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
    p = cfg.bot("dez").provider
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
