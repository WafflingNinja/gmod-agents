import io
import json
import subprocess
import sys
import threading
import time

from daemon.mcp_server import MCPServer
from daemon.server import Daemon, serve

from conftest import ROOT, bot_state


def _rpc(i, method, params=None):
    return {"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}


def test_mcp_stdio_subprocess_handshake():
    lines = [_rpc(1, "initialize", {"protocolVersion": "2025-03-26"}),
             {"jsonrpc": "2.0", "method": "notifications/initialized"},
             _rpc(2, "tools/list"), _rpc(3, "nope")]
    r = subprocess.run([sys.executable, "-m", "daemon", "mcp", "--bot", "alex", "--url", "http://127.0.0.1:9"],
                       cwd=ROOT, input="\n".join(json.dumps(x) for x in lines) + "\n",
                       capture_output=True, text=True, timeout=20)
    out = [json.loads(x) for x in r.stdout.splitlines()]
    assert [o["id"] for o in out] == [1, 2, 3]  # notification got no reply
    assert out[0]["result"]["protocolVersion"] == "2025-03-26"
    names = [t["name"] for t in out[1]["result"]["tools"]]
    assert names[0] == "get_state" and "follow" in names and "say" in names
    assert out[2]["error"]["code"] == -32601


def test_mcp_drives_external_bot(make_cfg):
    cfg = make_cfg(bots=[{"id": "alex", "name": "alex", "personality": "p.md", "provider": "external"}])
    d = Daemon(cfg)
    httpd = serve(d, "127.0.0.1", 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{httpd.server_address[1]}"
        d.sync({"players": [{"name": "Human"}], "bots": {"alex": bot_state()},
                "events": [{"type": "chat", "from": "Human", "text": "yo alex"}]})
        inp = io.StringIO("\n".join(json.dumps(x) for x in [
            _rpc(1, "tools/call", {"name": "get_state", "arguments": {}}),
            _rpc(2, "tools/call", {"name": "get_state", "arguments": {}}),
            _rpc(3, "tools/call", {"name": "follow", "arguments": {"player": "Human"}}),
            _rpc(4, "tools/call", {"name": "say", "arguments": {"text": "sup"}}),
            _rpc(5, "tools/call", {"name": "equip", "arguments": {"weapon": "bfg"}}),
        ]) + "\n")
        out = io.StringIO()
        MCPServer("alex", url).serve(inp, out)
        res = [json.loads(x)["result"] for x in out.getvalue().splitlines()]
        assert "Human: yo alex" in res[0]["content"][0]["text"]
        assert "(nothing)" in res[1]["content"][0]["text"]  # events consumed by first read
        assert res[2]["isError"] is False and res[3]["isError"] is False
        assert "chat appears in" in res[3]["content"][0]["text"]
        assert res[4]["isError"] is True
        assert d.bots["alex"].provider is None  # external brain never calls an LLM
        acts = []
        for _ in range(100):
            acts += d.sync({"bots": {"alex": bot_state()}})["actions"]
            if any(a["tool"] == "say" for a in acts):
                break
            time.sleep(0.05)
        assert sorted(a["tool"] for a in acts) == ["follow", "say", "typing"]
    finally:
        httpd.shutdown()


def test_mcp_reports_daemon_down():
    out = io.StringIO()
    MCPServer("alex", "http://127.0.0.1:9").serve(
        io.StringIO(json.dumps(_rpc(1, "tools/call", {"name": "jump", "arguments": {}})) + "\n"), out)
    res = json.loads(out.getvalue())["result"]
    assert res["isError"] and "unreachable" in res["content"][0]["text"]
