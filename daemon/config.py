"""Config loading (JSON, stdlib only).

API keys are never stored in config: a provider names an environment variable
(`api_key_env`) and the key is read from the environment at call time.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path


class ConfigError(ValueError):
    pass


PROVIDER_TYPES = {"openai", "opencode", "claude", "mock", "external"}
BOT_ID_RE = re.compile(r"^[a-z0-9_]{1,24}$")

BOT_DEFAULTS = {
    "aliases": [],
    "player_model": "male07",
    "player_color": [0.2, 0.6, 1.0],
    "typing_cps": 7.0,
    "temper": 1.0,
    "provoke_cooldown": 180.0,
    "chattiness": 0.6,
    "aim_skill": 0.5,
    "think_interval": 2.5,
    "idle_interval": 9.0,
    "min_think_gap": 1.0,
    "max_calls_per_minute": 20,
    "max_tokens": 220,
    "max_tokens_per_hour": 80000,
    "temperature": 0.8,
    "reply_to_bots": 0.25,
}


@dataclass
class ProviderConfig:
    name: str
    type: str
    base_url: str = ""
    model: str = ""
    api_key_env: str | None = None
    timeout: float = 20.0
    extra_headers: dict = field(default_factory=dict)
    text_as_say: bool = True
    effort: str = ""

    def api_key(self) -> str | None:
        if not self.api_key_env:
            return None
        return os.environ.get(self.api_key_env) or None


@dataclass
class BotConfig:
    id: str
    name: str
    personality_text: str
    provider: ProviderConfig
    aliases: list
    player_model: str
    player_color: list
    typing_cps: float
    temper: float
    provoke_cooldown: float
    chattiness: float
    aim_skill: float
    think_interval: float
    idle_interval: float
    min_think_gap: float
    max_calls_per_minute: int
    max_tokens: int
    max_tokens_per_hour: int
    temperature: float
    reply_to_bots: float

    def roster_entry(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "model": self.player_model,
            "color": self.player_color,
            "aim_skill": self.aim_skill,
        }


@dataclass
class Config:
    host: str
    port: int
    token: str | None
    data_dir: Path
    global_calls_per_minute: int
    blocklist: list
    base_prompt: str
    providers: dict
    bots: list
    path: Path | None = None

    def bot(self, bot_id: str) -> BotConfig | None:
        return next((b for b in self.bots if b.id == bot_id), None)


def _read_text(base: Path, rel: str, what: str) -> str:
    p = (base / rel).resolve()
    try:
        return p.read_text(encoding="utf-8")
    except OSError as e:
        raise ConfigError(f"{what}: cannot read {p}: {e}") from e


def _num(d: dict, key: str, lo: float, hi: float, where: str):
    v = d[key]
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ConfigError(f"{where}.{key} must be a number")
    if not lo <= v <= hi:
        raise ConfigError(f"{where}.{key}={v} out of range [{lo}, {hi}]")
    return v


def _provider(name: str, raw: dict) -> ProviderConfig:
    where = f"providers.{name}"
    if not isinstance(raw, dict):
        raise ConfigError(f"{where} must be an object")
    ptype = raw.get("type")
    if ptype not in PROVIDER_TYPES:
        raise ConfigError(f"{where}.type must be one of {sorted(PROVIDER_TYPES)}")
    if "api_key" in raw:
        raise ConfigError(f"{where}: do not put api_key in config, use api_key_env (an env var NAME)")
    pc = ProviderConfig(
        name=name,
        type=ptype,
        base_url=str(raw.get("base_url", "")).rstrip("/"),
        model=str(raw.get("model", "")),
        api_key_env=raw.get("api_key_env") or None,
        timeout=float(raw.get("timeout", 20.0)),
        extra_headers=dict(raw.get("extra_headers", {})),
        text_as_say=bool(raw.get("text_as_say", True)),
        effort=str(raw.get("effort", "")),
    )
    if ptype in ("opencode", "claude") and not pc.model:
        raise ConfigError(f"{where}.model is required")
    if ptype == "openai":
        if not pc.base_url.startswith(("http://", "https://")):
            raise ConfigError(f"{where}.base_url must start with http:// or https://")
        if not pc.model:
            raise ConfigError(f"{where}.model is required")
    if pc.api_key_env is not None and not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", pc.api_key_env):
        raise ConfigError(f"{where}.api_key_env must be an environment variable NAME, not a key")
    return pc


def load_config(path: str | os.PathLike, force_provider: str | None = None) -> Config:
    path = Path(path).resolve()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise ConfigError(f"cannot read config {path}: {e}") from e
    except json.JSONDecodeError as e:
        raise ConfigError(f"config {path} is not valid JSON: {e}") from e
    return parse_config(raw, path.parent, force_provider=force_provider, path=path)


def parse_config(raw: dict, base: Path, force_provider: str | None = None, path: Path | None = None) -> Config:
    if not isinstance(raw, dict):
        raise ConfigError("config root must be an object")
    server = raw.get("server", {})
    limits = raw.get("limits", {})

    token = None
    token_env = server.get("token_env")
    if token_env:
        token = os.environ.get(token_env) or None

    providers = {n: _provider(n, p) for n, p in raw.get("providers", {}).items()}
    providers.setdefault("mock", ProviderConfig(name="mock", type="mock"))
    providers.setdefault("external", ProviderConfig(name="external", type="external"))
    if force_provider is not None and force_provider not in providers:
        raise ConfigError(f"--force-provider {force_provider!r} is not a defined provider")

    base_prompt = ""
    if raw.get("base_prompt"):
        base_prompt = _read_text(base, raw["base_prompt"], "base_prompt")

    blocklist = []
    if raw.get("blocklist"):
        text = _read_text(base, raw["blocklist"], "blocklist")
        for line in text.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                try:
                    blocklist.append(re.compile(line, re.IGNORECASE))
                except re.error as e:
                    raise ConfigError(f"blocklist pattern {line!r} invalid: {e}") from e

    defaults = dict(BOT_DEFAULTS)
    defaults.update(raw.get("defaults", {}))

    bots_raw = raw.get("bots")
    if not isinstance(bots_raw, list) or not bots_raw:
        raise ConfigError("config needs a non-empty 'bots' list")
    bots, seen_ids, seen_names = [], set(), set()
    for i, b in enumerate(bots_raw):
        where = f"bots[{i}]"
        if not isinstance(b, dict):
            raise ConfigError(f"{where} must be an object")
        d = dict(defaults)
        d.update(b)
        bid = d.get("id")
        if not isinstance(bid, str) or not BOT_ID_RE.match(bid):
            raise ConfigError(f"{where}.id must match {BOT_ID_RE.pattern}")
        if bid in seen_ids:
            raise ConfigError(f"duplicate bot id {bid!r}")
        name = d.get("name")
        if not isinstance(name, str) or not 1 <= len(name) <= 31:
            raise ConfigError(f"{where}.name must be a 1-31 char string")
        if name.lower() in seen_names:
            raise ConfigError(f"duplicate bot name {name!r}")
        seen_ids.add(bid)
        seen_names.add(name.lower())
        pname = force_provider or d.get("provider", "mock")
        if pname not in providers:
            raise ConfigError(f"{where}.provider {pname!r} not defined in providers")
        if not d.get("personality"):
            raise ConfigError(f"{where}.personality (file path) is required")
        personality = _read_text(base, d["personality"], f"{where}.personality")
        color = d["player_color"]
        if not (isinstance(color, list) and len(color) == 3 and all(isinstance(c, (int, float)) and 0 <= c <= 1 for c in color)):
            raise ConfigError(f"{where}.player_color must be [r,g,b] with 0..1 floats")
        bots.append(BotConfig(
            id=bid, name=name, personality_text=personality, provider=providers[pname],
            aliases=[str(a).lower() for a in d["aliases"]],
            player_model=str(d["player_model"]), player_color=color,
            typing_cps=_num(d, "typing_cps", 1, 40, where),
            temper=_num(d, "temper", 0.1, 5, where),
            provoke_cooldown=_num(d, "provoke_cooldown", 5, 3600, where),
            chattiness=_num(d, "chattiness", 0, 1, where),
            aim_skill=_num(d, "aim_skill", 0, 1, where),
            think_interval=_num(d, "think_interval", 0.01, 60, where),
            idle_interval=_num(d, "idle_interval", 0.01, 600, where),
            min_think_gap=_num(d, "min_think_gap", 0, 60, where),
            max_calls_per_minute=int(_num(d, "max_calls_per_minute", 1, 600, where)),
            max_tokens=int(_num(d, "max_tokens", 16, 4096, where)),
            max_tokens_per_hour=int(_num(d, "max_tokens_per_hour", 100, 10**8, where)),
            temperature=_num(d, "temperature", 0, 2, where),
            reply_to_bots=_num(d, "reply_to_bots", 0, 1, where),
        ))

    return Config(
        host=str(server.get("host", "127.0.0.1")),
        port=int(server.get("port", 27099)),
        token=token,
        data_dir=(base / raw.get("data_dir", "../data")).resolve(),
        global_calls_per_minute=int(limits.get("global_calls_per_minute", 90)),
        blocklist=blocklist,
        base_prompt=base_prompt,
        providers=providers,
        bots=bots,
        path=path,
    )
