"""MCP stdio server: lets a CLI agent (e.g. Claude Code) drive one bot.

Speaks newline-delimited JSON-RPC 2.0 on stdin/stdout and forwards tool calls
to the running daemon's control API. Give the bot `"provider": "external"`
in config so the daemon's own loop does not also think for it.
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

from . import VERSION
from .tools import mcp_tools

PROTOCOL_VERSION = "2024-11-05"
# the daemon is loopback/LAN: never route it through an http_proxy from the environment
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

GET_STATE_TOOL = {
    "name": "get_state",
    "description": "Read what your bot sees right now: position, nearby players, props, attitude and NEW chat/events since the last call. Call this often.",
    "inputSchema": {"type": "object", "properties": {}},
}


class MCPServer:
    def __init__(self, bot: str, url: str, token: str | None = None):
        self.bot, self.url, self.token = bot, url.rstrip("/"), token

    def _http(self, method: str, path: str, body: dict | None = None) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["X-GMAI-Token"] = self.token
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, headers=headers, method=method)
        try:
            with _OPENER.open(req, timeout=10) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            try:
                return json.loads(e.read())
            except json.JSONDecodeError:
                return {"ok": False, "error": f"HTTP {e.code}"}
        except (urllib.error.URLError, OSError) as e:
            return {"ok": False, "error": f"daemon unreachable at {self.url}: {e}"}

    def call_tool(self, name: str, args: dict) -> tuple[str, bool]:
        if name == "get_state":
            r = self._http("GET", f"/v1/control/{self.bot}/state")
            if not r.get("ok"):
                return r.get("error", "error"), True
            return r["summary"], False
        r = self._http("POST", f"/v1/control/{self.bot}/act", {"tool": name, "args": args})
        res = r.get("result") or {}
        if not r.get("ok"):
            return res.get("error") or r.get("error") or "failed", True
        msg = "queued" + (f" (chat appears in {res['delay']}s)" if "delay" in res else "")
        if not r.get("in_game"):
            msg += " - note: bot is not spawned in game yet"
        return msg, False

    def handle(self, msg: dict) -> dict | None:
        mid, method = msg.get("id"), msg.get("method")
        if mid is None:
            return None  # notification
        if method == "initialize":
            pv = (msg.get("params") or {}).get("protocolVersion") or PROTOCOL_VERSION
            result = {"protocolVersion": pv, "capabilities": {"tools": {}},
                      "serverInfo": {"name": "gmod-agents", "version": VERSION},
                      "instructions": f"You control the GMod bot '{self.bot}'. Call get_state, then act with tools. Act like a normal casual player."}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": [GET_STATE_TOOL, *mcp_tools()]}
        elif method == "tools/call":
            p = msg.get("params") or {}
            text, is_err = self.call_tool(p.get("name", ""), p.get("arguments") or {})
            result = {"content": [{"type": "text", "text": text}], "isError": is_err}
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def serve(self, inp=sys.stdin, out=sys.stdout) -> None:
        for line in inp:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
            else:
                resp = self.handle(msg) if isinstance(msg, dict) else None
            if resp is not None:
                out.write(json.dumps(resp) + "\n")
                out.flush()
