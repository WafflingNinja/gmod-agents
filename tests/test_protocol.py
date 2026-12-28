"""HTTP protocol tests against a real server (bot threads not started)."""

import json
import threading
import urllib.error
import urllib.request

import pytest

from daemon.server import Daemon, serve

from conftest import bot_state


class Client:
    def __init__(self, base, token=None):
        self.base, self.token = base, token

    def req(self, method, path, body=None, raw=None):
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["X-GMAI-Token"] = self.token
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        r = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(r, timeout=5) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())


@pytest.fixture
def running(make_cfg, monkeypatch):
    servers = []

    def _start(token=None, **cfg_kw):
        if token:
            monkeypatch.setenv("T_TOKEN", token)
            cfg_kw["server"] = {"token_env": "T_TOKEN"}
        d = Daemon(make_cfg(**cfg_kw), seed=1)
        httpd = serve(d, "127.0.0.1", 0)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        servers.append(httpd)
        return d, Client(f"http://127.0.0.1:{httpd.server_address[1]}", token)

    yield _start
    for s in servers:
        s.shutdown()


def test_health_and_hello(running):
    d, c = running()
    code, h = c.req("GET", "/v1/health")
    assert code == 200 and h["ok"] and h["gmod_connected"] is False and "alex" in h["bots"]
    code, r = c.req("POST", "/v1/hello", {"map": "gm_construct", "addon_version": "0.1.0"})
    assert code == 200 and r["roster"][0] == {"id": "alex", "name": "alex", "model": "male07",
                                               "color": [0.2, 0.6, 1.0], "aim_skill": 0.5}
    assert r["poll_interval"] > 0


def test_sync_accepts_lua_empty_tables(running):
    d, c = running()
    # util.TableToJSON({}) == "[]" in GMod
    code, r = c.req("POST", "/v1/sync", raw=b'{"bots":[],"events":[],"results":[],"players":[]}')
    assert code == 200 and r == {"ok": True, "paused": False, "actions": [], "commands": []}
    code, r = c.req("POST", "/v1/sync", raw=b"[]")
    assert code == 200


def test_sync_rejects_bad_shapes(running):
    d, c = running()
    assert c.req("POST", "/v1/sync", {"events": {"x": 1}})[0] == 400
    assert c.req("POST", "/v1/sync", raw=b"{nope")[0] == 400
    assert c.req("POST", "/v1/sync", raw=b'"str"')[0] == 400
    assert c.req("GET", "/v1/nothing")[0] == 404


def test_sync_state_events_and_actions(running):
    d, c = running()
    body = {"map": "gm_construct", "players": [{"name": "alex", "bot": True}, {"name": "Human", "bot": False}],
            "bots": {"alex": bot_state()}, "events": [{"type": "chat", "from": "Human", "text": "hi alex"}],
            "results": [{"bot": "alex", "id": "a1", "tool": "walk_to", "ok": True, "final": True, "msg": "arrived"}]}
    code, r = c.req("POST", "/v1/sync", body)
    assert code == 200
    bot = d.bots["alex"]
    assert bot.in_game and bot.world["humans"] == {"Human"}
    assert bot.new_events[0]["text"] == "hi alex" and bot.results[0]["msg"] == "arrived"
    # queue an action via control API, then the next sync delivers it
    code, r = c.req("POST", "/v1/control/alex/act", {"tool": "jump", "args": {"times": 2}})
    assert code == 200 and r["ok"] and r["in_game"]
    code, r = c.req("POST", "/v1/sync", {"bots": {"alex": bot_state()}})
    assert [(a["bot"], a["tool"], a["args"]) for a in r["actions"]] == [("alex", "jump", {"times": 2})]
    assert r["actions"][0]["id"].startswith("a")
    # bot missing from sync -> left the game
    c.req("POST", "/v1/sync", {"bots": {}})
    assert not bot.in_game


def test_control_errors(running):
    d, c = running()
    assert c.req("POST", "/v1/control/ghost/act", {"tool": "jump"})[0] == 400
    code, r = c.req("POST", "/v1/control/alex/act", {"tool": "equip", "args": {"weapon": "bfg"}})
    assert code == 200 and r["ok"] is False and "one of" in r["result"]["error"]
    code, r = c.req("GET", "/v1/control/alex/state")
    assert code == 200 and "not spawned" in r["summary"] and "Your in-game name: alex" in r["system_prompt"]


def test_pause_kill_switch(running):
    d, c = running()
    c.req("POST", "/v1/sync", {"bots": {"alex": bot_state()}})
    c.req("POST", "/v1/control/alex/act", {"tool": "jump"})
    code, r = c.req("POST", "/v1/control/pause", {"paused": True})
    assert r["paused"] is True
    code, r = c.req("POST", "/v1/sync", {"bots": {"alex": bot_state()}})
    assert r["paused"] is True and r["actions"] == []  # queued actions dropped
    assert not d.bots["alex"].should_think(d.clock() + 5)  # no LLM calls while paused
    c.req("POST", "/v1/control/pause", {"paused": False})
    c.req("POST", "/v1/sync", {"bots": {"alex": bot_state()}})
    assert d.bots["alex"].should_think(d.clock() + 5)
    c.req("POST", "/v1/control/alex/act", {"tool": "jump"})
    assert len(c.req("POST", "/v1/sync", {"bots": {"alex": bot_state()}})[1]["actions"]) == 1


def test_token_auth(running):
    d, c = running(token="s3cret")
    assert c.req("GET", "/v1/health")[0] == 200
    bad = Client(c.base, token="wrong")
    assert bad.req("GET", "/v1/health")[0] == 401
    assert Client(c.base).req("POST", "/v1/sync", {})[0] == 401


def test_admin_command_queue(running):
    d, c = running()
    code, r = c.req("POST", "/v1/control/command", {"command": "add", "args": ["alex"]})
    assert code == 200 and r == {"ok": True, "queued": 1}
    c.req("POST", "/v1/control/command", {"command": "do", "args": ["alex", "walk_to", "target=random"]})
    assert c.req("POST", "/v1/control/command", {"command": "lua_run", "args": ["x"]})[0] == 400
    assert c.req("POST", "/v1/control/command", {"command": "add", "args": [1]})[0] == 400
    code, r = c.req("POST", "/v1/sync", {})
    assert r["commands"] == [{"command": "add", "args": ["alex"]},
                             {"command": "do", "args": ["alex", "walk_to", "target=random"]}]
    assert c.req("POST", "/v1/sync", {})[1]["commands"] == []  # delivered once


def test_ctl_cli(running, capsys):
    from daemon.__main__ import main
    d, c = running()
    url = ["--url", c.base]
    assert main(["ctl", "health", *url]) == 0
    assert main(["ctl", "cmd", "add", "alex", *url]) == 0
    assert d.commands == [{"command": "add", "args": ["alex"]}]
    d.sync({"bots": {"alex": bot_state()}})
    assert main(["ctl", "act", "alex", "jump", "times=2", *url]) == 0
    assert d.sync({"bots": {"alex": bot_state()}})["actions"][0]["args"] == {"times": 2}
    assert main(["ctl", "act", "alex", "equip", "weapon=bfg", *url]) == 1
    capsys.readouterr()
    assert main(["ctl", "state", "alex", *url]) == 0
    assert "Your props" in capsys.readouterr().out
    assert main(["ctl", "pause", "on", *url]) == 0 and d.paused
    assert main(["ctl", "bogus", *url]) == 2


def test_run_refuses_nonloopback_without_token(make_cfg, monkeypatch, capsys):
    import daemon.__main__ as M
    monkeypatch.setattr(M, "load_config", lambda *a, **k: make_cfg())
    assert M.main(["run", "--host", "0.0.0.0", "--port", "0"]) == 2
    assert "token" in capsys.readouterr().err


def test_run_port_in_use_exits_2(make_cfg, monkeypatch, capsys):
    import socket
    import daemon.__main__ as M
    monkeypatch.setattr(M, "load_config", lambda *a, **k: make_cfg())
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        assert M.main(["run", "--port", str(s.getsockname()[1])]) == 2
    assert "cannot listen" in capsys.readouterr().err


def test_ctl_tolerates_non_json_error_body(monkeypatch, capsys):
    import http.server
    from daemon.__main__ import main

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(502)
            self.send_header("Content-Length", "6")
            self.end_headers()
            self.wfile.write(b"oops!!")

        def log_message(self, *a):
            pass

    httpd = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        assert main(["ctl", "health", "--url", f"http://127.0.0.1:{httpd.server_address[1]}"]) == 1
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert "502" in capsys.readouterr().out
