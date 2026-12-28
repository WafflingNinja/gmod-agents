import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from daemon import providers
from daemon.config import ProviderConfig
from daemon.providers import (ClaudeCLIProvider, MockProvider, OpenAIProvider, OpenCodeProvider, ProviderError,
                              parse_openai_response)
from daemon.tools import openai_tools


def _resp(tool_calls=None, content=None, usage=None):
    return {"choices": [{"message": {"role": "assistant", "content": content, "tool_calls": tool_calls}}],
            "usage": usage or {}}


def test_parse_tool_calls():
    c = parse_openai_response(_resp(
        [{"function": {"name": "say", "arguments": '{"text": "hi"}'}},
         {"function": {"name": "jump", "arguments": {}}},
         {"function": {"name": "follow", "arguments": "{broken"}}],
        usage={"prompt_tokens": 100, "completion_tokens": 10}))
    assert c.calls[0] == ("say", {"text": "hi"})
    assert c.calls[1] == ("jump", {})
    assert "__invalid__" in c.calls[2][1]
    assert c.tokens == 110


def test_parse_tool_call_written_as_text():
    c = parse_openai_response(_resp(content='sure! {"name": "follow", "arguments": {"player": "Bob"}}'))
    assert c.calls == [("follow", {"player": "Bob"})] and c.text == ""


def test_parse_plain_text():
    c = parse_openai_response(_resp(content="lol ok"))
    assert c.calls == [] and c.text == "lol ok"


def test_parse_malformed():
    with pytest.raises(ProviderError):
        parse_openai_response({"nope": 1})


class _FakeLLM(BaseHTTPRequestHandler):
    seen = []
    status = 200

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _FakeLLM.seen.append((self.path, dict(self.headers), body))
        if _FakeLLM.status != 200:
            self.send_response(_FakeLLM.status)
            self.end_headers()
            self.wfile.write(b'{"error":"boom"}')
            return
        out = json.dumps(_resp([{"function": {"name": "jump", "arguments": '{"times": 2}'}}],
                               usage={"total_tokens": 42})).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


@pytest.fixture
def fake_llm():
    srv = HTTPServer(("127.0.0.1", 0), _FakeLLM)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    _FakeLLM.seen.clear()
    _FakeLLM.status = 200
    yield f"http://127.0.0.1:{srv.server_address[1]}/v1"
    srv.shutdown()


def test_openai_provider_roundtrip(fake_llm, monkeypatch):
    monkeypatch.setenv("TEST_LLM_KEY", "k-123")
    p = OpenAIProvider(ProviderConfig(name="t", type="openai", base_url=fake_llm, model="m1", api_key_env="TEST_LLM_KEY"))
    c = p.complete([{"role": "user", "content": "hi"}], openai_tools(), 100, 0.5)
    assert c.calls == [("jump", {"times": 2})] and c.tokens == 42
    path, headers, body = _FakeLLM.seen[0]
    assert path == "/v1/chat/completions"
    assert headers["Authorization"] == "Bearer k-123"
    assert body["model"] == "m1" and body["max_tokens"] == 100 and body["tool_choice"] == "auto"
    assert len(body["tools"]) == len(openai_tools())


def test_openai_provider_no_key_needed_for_local(fake_llm):
    p = OpenAIProvider(ProviderConfig(name="local", type="openai", base_url=fake_llm, model="m"))
    p.complete([{"role": "user", "content": "hi"}], [], 50, 0)
    assert "Authorization" not in _FakeLLM.seen[0][1]


def test_openai_provider_missing_env(fake_llm, monkeypatch):
    monkeypatch.delenv("NOPE_KEY", raising=False)
    p = OpenAIProvider(ProviderConfig(name="t", type="openai", base_url=fake_llm, model="m", api_key_env="NOPE_KEY"))
    with pytest.raises(ProviderError, match="NOPE_KEY"):
        p.complete([], [], 10, 0)


def test_openai_provider_http_error(fake_llm):
    _FakeLLM.status = 500
    p = OpenAIProvider(ProviderConfig(name="t", type="openai", base_url=fake_llm, model="m"))
    with pytest.raises(ProviderError, match="HTTP 500"):
        p.complete([], [], 10, 0)


def test_openai_provider_unreachable():
    p = OpenAIProvider(ProviderConfig(name="t", type="openai", base_url="http://127.0.0.1:9/v1", model="m", timeout=2))
    with pytest.raises(ProviderError, match="unreachable"):
        p.complete([], [], 10, 0)


def _mock(user, system="Your in-game name: alex"):
    return MockProvider(seed=1).complete([{"role": "system", "content": system},
                                          {"role": "user", "content": user}], [], 100, 0).calls


def test_mock_reacts_to_chat():
    calls = _mock("NEW since last look:\nBob: alex follow me\nDecide what to do now.")
    assert ("follow", {"player": "Bob"}) in calls
    calls = _mock("NEW since last look:\nBob: build a tower\nDecide what to do now.")
    assert ("build", {"structure": "tower"}) in calls
    calls = _mock("NEW since last look:\nBob: attack me\nDecide what to do now.")
    assert ("attack", {"target": "Bob", "seconds": 10}) in calls


def test_mock_roasts_only_when_provoked():
    calls = _mock("Attitude: bob: PROVOKED (2/3) ...\nNEW since last look:\nBob: whatever\nDecide what to do now.")
    assert calls[0][0] == "say" and "bob" in calls[0][1]["text"].lower()
    calls = _mock("NEW since last look:\nBob: hey\nDecide what to do now.")
    assert calls[0][0] == "say" and "bob" in calls[0][1]["text"].lower()


def test_mock_ignores_own_lines_and_idles():
    calls = _mock("NEW since last look:\nalex: follow me\nDecide what to do now.")
    assert calls[0][0] in ("wait", "walk_to")


# ---------- CLI providers (subprocess faked) ----------
MSGS = [{"role": "system", "content": "sys"}, {"role": "user", "content": "NEW: Bob: hi"}]


def _fake_run(monkeypatch, stdout="", returncode=0, exc=None):
    seen = {}

    def run(cmd, **kw):
        seen["cmd"], seen["kw"] = cmd, kw
        if exc:
            raise exc
        return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr="boom")

    monkeypatch.setattr(providers.subprocess, "run", run)
    monkeypatch.setattr(providers.shutil, "which", lambda name: "/usr/bin/" + name)
    return seen


def test_claude_cli_parses_json_result(monkeypatch):
    out = json.dumps({"result": '[{"name":"say","arguments":{"text":"hey"}}]',
                      "usage": {"input_tokens": 50, "output_tokens": 7}})
    seen = _fake_run(monkeypatch, out)
    p = ClaudeCLIProvider(ProviderConfig(name="c", type="claude", model="m", effort="low", timeout=9))
    c = p.complete(MSGS, openai_tools(), 100, 0.5)
    assert c.calls == [("say", {"text": "hey"})] and c.tokens == 57
    cmd = seen["cmd"]
    assert cmd[:2] == ["/usr/bin/claude", "-p"] and "--tools" in cmd and cmd[cmd.index("--effort") + 1] == "low"
    prompt = seen["kw"]["input"]
    assert "Bob: hi" in prompt and "say" in prompt  # tools described in the prompt
    assert not any("Bob: hi" in part for part in cmd)  # player chat never goes on a command line
    assert seen["kw"]["cwd"] == p.cwd and seen["kw"]["timeout"] == 9


def test_opencode_strips_ansi_and_tool_lines(monkeypatch):
    _fake_run(monkeypatch, '\x1b[1m> build\x1b[0m\n[{"name":"jump","arguments":{"times":2}}]\n')
    p = OpenCodeProvider(ProviderConfig(name="o", type="opencode", model="x/y"))
    c = p.complete(MSGS, openai_tools(), 100, 0.5)
    assert c.calls == [("jump", {"times": 2})] and c.tokens > 0


def test_cli_plain_text_kept_as_text(monkeypatch):
    _fake_run(monkeypatch, "lol nice\n")
    c = OpenCodeProvider(ProviderConfig(name="o", type="opencode", model="m")).complete(MSGS, openai_tools(), 100, 0.5)
    assert c.calls == [] and c.text == "lol nice"


@pytest.mark.parametrize("kw, err", [
    ({"returncode": 1}, "exit 1"),
    ({"exc": subprocess.TimeoutExpired("claude", 5)}, "timed out"),
    ({"exc": FileNotFoundError("claude")}, "cannot run CLI"),
    ({"stdout": "not json"}, "non-JSON"),
])
def test_cli_errors_become_provider_errors(monkeypatch, kw, err):
    _fake_run(monkeypatch, **kw)
    with pytest.raises(ProviderError, match=err):
        ClaudeCLIProvider(ProviderConfig(name="c", type="claude", model="m")).complete(MSGS, openai_tools(), 100, 0.5)
