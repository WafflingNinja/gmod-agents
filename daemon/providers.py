"""LLM providers: OpenAI-compatible chat completions, the `opencode` and
`claude` CLIs, a scripted mock, and `external` (no brain; driven over MCP /
control API)."""

from __future__ import annotations

import atexit
import json
import os
import shutil
import subprocess
import tempfile
import logging
import random
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from .config import ProviderConfig

log = logging.getLogger("gmai.provider")


class ProviderError(RuntimeError):
    pass


@dataclass
class Completion:
    calls: list = field(default_factory=list)  # [(name, args_dict)]
    text: str = ""
    tokens: int = 0


def _loads_args(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        val = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return {"__invalid__": str(raw)[:200]}
    return val if isinstance(val, dict) else {"__invalid__": str(raw)[:200]}


def parse_openai_response(data: dict) -> Completion:
    """Extract tool calls / text / usage from a chat.completions response."""
    try:
        return _parse_openai_response(data)
    except ProviderError:
        raise
    except Exception as e:  # a 200 body can have any shape
        raise ProviderError(f"malformed response: {str(data)[:200]}") from e


def _parse_openai_response(data: dict) -> Completion:
    msg = data["choices"][0]["message"]
    usage = data.get("usage") or {}
    tokens = int(usage.get("total_tokens") or (usage.get("prompt_tokens", 0) + usage.get("completion_tokens", 0)) or 0)
    calls = []
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        if fn.get("name"):
            calls.append((fn["name"], _loads_args(fn.get("arguments"))))
    text = (msg.get("content") or "").strip()
    if not calls and text:
        calls = _calls_from_text(text)
        if calls:
            text = ""
    return Completion(calls=calls, text=text, tokens=tokens)


def _calls_from_text(text: str) -> list:
    """Some small/local models write the tool call as JSON in the content."""
    m = re.search(r"(\[.*\]|\{.*\})", text, re.DOTALL)
    if not m:
        return []
    try:
        val = json.loads(m.group(1))
    except json.JSONDecodeError:
        return []
    items = val if isinstance(val, list) else [val]
    calls = []
    for it in items:
        if not isinstance(it, dict):
            continue
        name = it.get("name") or it.get("tool") or (it.get("function") or {}).get("name")
        args = it.get("arguments", it.get("args", it.get("parameters", (it.get("function") or {}).get("arguments", {}))))
        if isinstance(name, str):
            calls.append((name, _loads_args(args)))
    return calls


class Provider:
    def complete(self, messages: list[dict], tools: list[dict], max_tokens: int, temperature: float) -> Completion:
        raise NotImplementedError

    def close(self) -> None:
        pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect could forward the Authorization header to another host: surface it as an HTTPError instead."""

    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


class OpenAIProvider(Provider):
    def __init__(self, cfg: ProviderConfig):
        self.cfg = cfg

    def complete(self, messages, tools, max_tokens, temperature) -> Completion:
        # Groq (Cloudflare) answers 403 "error code: 1010" to the default Python-urllib agent
        headers = {"Content-Type": "application/json", "User-Agent": "python-llm-client/1.0", **self.cfg.extra_headers}
        key = self.cfg.api_key()
        if self.cfg.api_key_env and not key:
            raise ProviderError(f"env var {self.cfg.api_key_env} is not set")
        if key:
            headers["Authorization"] = f"Bearer {key}"
        body = {
            "model": self.cfg.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        req = urllib.request.Request(
            self.cfg.base_url + "/chat/completions",
            data=json.dumps(body).encode(), headers=headers, method="POST",
        )
        try:
            with _OPENER.open(req, timeout=self.cfg.timeout) as r:
                data = json.loads(r.read().decode("utf-8", "replace"))
            return parse_openai_response(data)
        except ProviderError:
            raise
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise ProviderError(f"HTTP {e.code} from {self.cfg.name}: {detail}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ProviderError(f"{self.cfg.name} unreachable: {e}") from e
        except json.JSONDecodeError as e:
            raise ProviderError(f"{self.cfg.name} returned non-JSON") from e
        except Exception as e:  # http.client.HTTPException (IncompleteRead...) and anything else
            raise ProviderError(f"{self.cfg.name} request failed: {e!r}") from e


def _cli_prompt(messages, tools) -> str:
    """CLI providers have no native tool calling: describe the tools in the prompt, ask for a JSON list."""
    spec = "\n".join(
        f"- {t['function']['name']}: {t['function'].get('description', '')} params={json.dumps(t['function'].get('parameters', {}).get('properties', {}))}"
        for t in tools)
    convo = "\n\n".join(f"[{m['role']}]\n{m.get('content') or ''}" for m in messages)
    return (f"{convo}\n\nAvailable tools:\n{spec}\n\nAnswer ONLY with a JSON array of tool calls, e.g. "
            '[{"name":"say","arguments":{"text":"hi"}}]. No prose, no code fences. Do not use any of your own tools.')


_ANSI = re.compile(r"\x1b\[[0-9;]*m")


class CLIProvider(Provider):
    """Shells out to a CLI in an empty temp dir so it cannot touch files."""

    def __init__(self, cfg: ProviderConfig):
        self.cfg = cfg
        self._cwd: str | None = None

    @property
    def cwd(self) -> str:
        if self._cwd is None:
            self._cwd = tempfile.mkdtemp(prefix="gmai-cli-")
            atexit.register(self.close)
        return self._cwd

    def close(self) -> None:
        if self._cwd:
            shutil.rmtree(self._cwd, ignore_errors=True)
            self._cwd = None

    login_prefixes: tuple = ()

    def env(self) -> dict:
        """Player chat reaches these CLIs: give them their own login variables but no unrelated keys/tokens."""
        return {k: v for k, v in os.environ.items()
                if k.startswith(self.login_prefixes) or not any(w in k.upper() for w in ("KEY", "TOKEN", "SECRET", "PASSWORD"))}

    def command(self) -> list:
        """The command line. The prompt goes to stdin: it holds player chat, which must never be parsed by a shell."""
        raise NotImplementedError

    def error_text(self, stdout: str, stderr: str) -> str:
        return " ".join(_ANSI.sub("", stderr.strip() or stdout).split())[:300]

    def parse(self, stdout: str) -> tuple:
        """-> (reply text, tokens)"""
        raise NotImplementedError

    def complete(self, messages, tools, max_tokens, temperature) -> Completion:
        prompt = _cli_prompt(messages, tools)
        cmd = self.command()
        exe = shutil.which(cmd[0])
        if not exe:
            raise ProviderError(f"{self.cfg.name}: '{cmd[0]}' not found on PATH")
        try:
            r = subprocess.run([exe, *cmd[1:]], cwd=self.cwd, capture_output=True, encoding="utf-8", errors="replace",
                               timeout=self.cfg.timeout, input=prompt, env=self.env())
        except subprocess.TimeoutExpired as e:
            raise ProviderError(f"{self.cfg.name} timed out after {self.cfg.timeout}s") from e
        except OSError as e:
            raise ProviderError(f"{self.cfg.name}: cannot run CLI: {e}") from e
        if r.returncode != 0:
            raise ProviderError(f"{self.cfg.name}: exit {r.returncode}: {self.error_text(r.stdout, r.stderr)}")
        text, tokens = self.parse(r.stdout)
        calls = _calls_from_text(text)
        return Completion(calls=calls, text="" if calls else text, tokens=tokens or (len(prompt) + len(text)) // 4)


class OpenCodeProvider(CLIProvider):
    login_prefixes = ("OPENCODE_",)

    def env(self):
        # opencode is an agent: deny its own tools (shell, files, web), it only has to answer with text.
        # This needs --standalone: the shared background service would keep its own environment.
        return {**super().env(), "OPENCODE_CONFIG_CONTENT": json.dumps({"permission": {"*": "deny"}})}

    def command(self):
        return ["opencode", "run", "--standalone", "-m", self.cfg.model, "--archived"]

    def parse(self, stdout):
        text = _ANSI.sub("", stdout)
        return "\n".join(l for l in text.splitlines() if not l.startswith("> ")).strip(), 0


class ClaudeCLIProvider(CLIProvider):
    """Claude Code in print mode, no tools, no user settings/hooks, no saved session."""

    login_prefixes = ("ANTHROPIC_", "CLAUDE_")

    def command(self):
        cmd = ["claude", "-p", "--model", self.cfg.model, "--tools", "", "--no-session-persistence",
               "--setting-sources", "", "--strict-mcp-config", "--output-format", "json"]
        if self.cfg.effort:
            cmd += ["--effort", self.cfg.effort]
        return cmd

    def error_text(self, stdout, stderr):
        try:
            result = json.loads(stdout).get("result")
        except (ValueError, AttributeError):
            result = None
        return super().error_text(str(result or stdout), stderr if not result else "")

    def parse(self, stdout):
        try:
            data = json.loads(stdout)
        except json.JSONDecodeError as e:
            raise ProviderError(f"{self.cfg.name} returned non-JSON") from e
        if not isinstance(data, dict):
            raise ProviderError(f"{self.cfg.name} returned unexpected JSON")
        if data.get("is_error"):
            raise ProviderError(f"{self.cfg.name}: CLI error: {str(data.get('result'))[:200]}")
        u = data.get("usage") or {}
        tokens = sum(int(u.get(k) or 0) for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens"))
        return str(data.get("result") or ""), tokens


class MockProvider(Provider):
    """Scripted fake model. Reads the NEW chat lines and reacts with keyword rules.

    Returns an OpenAI-shaped response so the real parse path is exercised.
    """

    GREET = ["hey", "yo", "sup", "heyy", "hi"]
    ROASTS = [
        "shut up {p}, you build like a toddler with a physgun",
        "damn {p} ur aim is so bad its honestly impressive",
        "cry about it {p}, absolute potato",
    ]

    def __init__(self, seed: int | None = None):
        self.rng = random.Random(seed)

    @staticmethod
    def _parse(user: str):
        me = re.search(r"^Your in-game name: (.+)$", user, re.M)
        new = user.split("NEW since last look:\n", 1)[-1].split("\nDecide what to do now.", 1)[0]
        chats = []
        for line in new.splitlines():
            m = re.match(r"^(?:\(team\) )?([^*:][^:]{0,40}): (.+)$", line)
            if m:
                chats.append((m.group(1).strip(), m.group(2).strip()))
        online = re.search(r"Online: (.*?)\.$", user, re.M)
        online = [n.strip().lower() for n in online.group(1).split(",")] if online else []
        provoked = re.findall(r"(\S+): (?:ANNOYED|PROVOKED|FURIOUS)", user)
        hurt = re.search(r"\* (\S+) hurt you", new)
        return (me.group(1).strip() if me else ""), chats, [p.lower() for p in provoked], hurt.group(1) if hurt else None, online

    def decide(self, system: str, user: str) -> list:
        me, chats, provoked, hurt, online = self._parse(system + "\n" + user)
        calls = []
        for who, text in chats:
            if who.lower() == me.lower():
                continue
            t = text.lower()
            others = [n for n in online if n not in (me.lower(), who.lower())]
            if me.lower() not in t and any(re.search(rf"\b{re.escape(n)}\b", t) for n in others):
                continue  # talking to someone else
            if who.lower() in provoked and not re.search(r"\b(sorry|my bad)\b", t):
                calls.append(("say", {"text": self.rng.choice(self.ROASTS).format(p=who)}))
            elif re.search(r"\b(sorry|my bad)\b", t):
                calls.append(("say", {"text": "ok fine, we're cool"}))
            elif "follow" in t:
                calls += [("follow", {"player": who}), ("say", {"text": "ok coming"})]
            elif "come here" in t or "come to me" in t:
                calls += [("walk_to", {"target": who, "run": True}), ("say", {"text": "omw"})]
            elif "stop" in t:
                calls += [("stop", {}), ("say", {"text": "ok"})]
            elif "jump" in t:
                calls += [("jump", {"times": 2}), ("say", {"text": "boing"})]
            elif "look at me" in t:
                calls.append(("look_at", {"target": who, "seconds": 4}))
            elif "weld" in t:
                calls += [("weld", {"a": "#1", "b": "#2"}), ("say", {"text": "welded"})]
            elif m := re.search(r"\b(wall|tower|ramp|platform|fort|stairs|bridge)\b", t):
                calls += [("build", {"structure": m.group(1)}), ("say", {"text": f"building a {m.group(1)}"})]
            elif "spawn" in t or "prop" in t:
                calls.append(("spawn_prop", {"kind": "crate"}))
            elif m := re.search(r"\b(?:attack|kill|fight)\s+(\w+)", t):
                target = who if m.group(1) in ("me", "us") else m.group(1)
                calls += [("equip", {"weapon": "crowbar"}), ("attack", {"target": target, "seconds": 10})]
            elif "run" in t and "away" in t:
                calls.append(("flee", {"from": who, "seconds": 5}))
            elif re.search(r"\b(hi|hey|hello|yo|sup)\b", t):
                calls.append(("say", {"text": f"{self.rng.choice(self.GREET)} {who}"}))
            elif "?" in t:
                calls.append(("say", {"text": self.rng.choice(["idk lol", "maybe", "yeah", "no clue tbh"])}))
        if not calls and hurt:
            calls.append(("attack", {"target": hurt, "seconds": 8}))
        if not calls:
            calls.append(("walk_to", {"target": "random"}) if self.rng.random() < 0.3 else ("wait", {"seconds": 3}))
        return calls

    def complete(self, messages, tools, max_tokens, temperature) -> Completion:
        system = next((m["content"] for m in messages if m["role"] == "system"), "")
        user = messages[-1]["content"]
        calls = self.decide(system, user)
        data = {
            "choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
                {"id": f"call_{i}", "type": "function", "function": {"name": n, "arguments": json.dumps(a)}}
                for i, (n, a) in enumerate(calls)
            ]}}],
            "usage": {"prompt_tokens": len(system + user) // 4, "completion_tokens": 20},
        }
        return parse_openai_response(data)


def make_provider(cfg: ProviderConfig, seed: int | None = None) -> Provider | None:
    if cfg.type == "openai":
        return OpenAIProvider(cfg)
    if cfg.type == "opencode":
        return OpenCodeProvider(cfg)
    if cfg.type == "claude":
        return ClaudeCLIProvider(cfg)
    if cfg.type == "mock":
        return MockProvider(seed)
    return None  # external: no brain
