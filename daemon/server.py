"""Daemon core + localhost HTTP API used by the GMod addon (see docs/PROTOCOL.md)."""

from __future__ import annotations

import hmac
import itertools
import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import VERSION
from .brain import Bot
from .config import Config, ConfigError
from .pacing import RateLimiter

log = logging.getLogger("gmai.server")

MAX_BODY = 1_000_000
LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")
CLOSE_ON = (400, 401, 403, 404, 413, 415)  # request body may be unread: drop the connection
POLL_INTERVAL = 0.3
MAX_EVENTS_PER_SYNC = 200
REJOIN_WINDOW = 300.0  # s: bots return after a map change that took at most this long
STOP_TIMEOUT = 3.0
ADMIN_COMMANDS = {"add", "remove", "list", "status", "do", "stopall", "cleanup", "fakechat", "killswitch", "enable", "map"}


class ProtocolError(ValueError):
    pass


class BodyTooLarge(ProtocolError):
    pass


class Daemon:
    def __init__(self, cfg: Config, clock=time.monotonic, seed: int | None = None):
        self.cfg = cfg
        self.clock = clock
        self.paused = False
        self.game_enabled = True  # the addon's gmai_enabled convar (kill switch)
        self.world = {"map": "?", "online": [], "humans": set()}
        self.last_sync: float | None = None
        self.hello_info: dict = {}
        self.commands: list[dict] = []
        self._cmd_lock = threading.Lock()
        self._ids = itertools.count(1)
        self._id_lock = threading.Lock()
        gl = RateLimiter(cfg.global_calls_per_minute)
        self.bots = {
            b.id: Bot(b, cfg, gl, self._next_id, clock=clock, seed=None if seed is None else seed + i)
            for i, b in enumerate(cfg.bots)
        }

    def _next_id(self) -> int:
        with self._id_lock:
            return next(self._ids)

    # ---------- protocol handlers ----------
    def hello(self, body: dict) -> dict:
        self.hello_info = {k: body.get(k) for k in ("map", "server", "addon_version", "max_players")}
        log.info("hello from GMod: %s", self.hello_info)
        if body.get("fresh") is True:  # the addon was just loaded (new map): its bots are gone
            self._rejoin(self.clock())
        return {
            "ok": True,
            "daemon_version": VERSION,
            "poll_interval": POLL_INTERVAL,
            "roster": [b.cfg.roster_entry() for b in self.bots.values()],
        }

    def _rejoin(self, now: float) -> None:
        recent = self.last_sync is not None and now - self.last_sync <= REJOIN_WINDOW
        for bid, bot in self.bots.items():
            if not bot.in_game:
                continue
            bot.leave_game()
            if recent:
                log.info("bringing %s back after the map change", bid)
                with self._cmd_lock:
                    self.commands.append({"command": "add", "args": [bid]})

    def sync(self, body: dict) -> dict:
        now = self.clock()
        bots = body.get("bots") or {}
        events = body.get("events") or []
        results = body.get("results") or []
        players = body.get("players") or []
        if not isinstance(bots, dict) or not isinstance(events, list) or not isinstance(results, list) or not isinstance(players, list):
            raise ProtocolError("bots must be an object; events, results, players must be arrays")
        self.last_sync = now
        self.game_enabled = body.get("enabled") is not False
        online, humans = [], set()
        for p in players:
            if isinstance(p, dict) and isinstance(p.get("name"), str):
                online.append(p["name"])
                if not p.get("bot"):
                    humans.add(p["name"])
        self.world = {"map": str(body.get("map", self.world["map"])), "online": online, "humans": humans}

        for bid, bot in self.bots.items():
            st = bots.get(bid)
            if isinstance(st, dict):
                bot.update_state(st, self.world, now)
            elif bot.in_game:
                bot.leave_game()

        for ev in events[:MAX_EVENTS_PER_SYNC]:
            if not isinstance(ev, dict) or not isinstance(ev.get("type"), str):
                continue
            log.info("event %s", json.dumps(ev)[:300])
            target = ev.get("bot")
            for bid, bot in self.bots.items():
                if target is None or target == bid:
                    bot.on_event(dict(ev), now)

        for r in results:
            if isinstance(r, dict) and r.get("bot") in self.bots:
                if not r.get("ok") or r.get("final"):
                    log.info("result %s", json.dumps(r)[:300])
                self.bots[r["bot"]].add_result(r, now)

        actions = []
        if not self.paused:
            for bid, bot in self.bots.items():
                if bot.in_game:
                    actions.extend(bot.pop_due(now))
                    bot.wake.set()
        for a in actions:
            log.info("-> %s %s %s", a["bot"], a["tool"], json.dumps(a["args"])[:200])
        with self._cmd_lock:
            commands, self.commands = self.commands, []
        for c in commands:
            log.info("-> command %s", json.dumps(c))
        return {"ok": True, "paused": self.paused, "actions": actions, "commands": commands}

    def control_act(self, bot_id: str, body: dict) -> dict:
        bot = self.bots.get(bot_id)
        if bot is None:
            raise ProtocolError(f"unknown bot {bot_id!r}")
        tool, args = body.get("tool"), body.get("args") or {}
        if not isinstance(tool, str):
            raise ProtocolError("'tool' (string) is required")
        res = bot.submit([(tool, args)], self.clock())[0]
        return {"ok": res.get("ok", False), "result": res, "in_game": bot.in_game}

    def control_state(self, bot_id: str) -> dict:
        bot = self.bots.get(bot_id)
        if bot is None:
            raise ProtocolError(f"unknown bot {bot_id!r}")
        now = self.clock()
        if bot.provider is None:  # external brain: reading state consumes events
            with bot.lock:
                events, results = bot.new_events, bot.results
                bot.new_events, bot.results = [], []
                summary = bot.user_message(events, results, now)
                for ev in events:
                    if ev.get("type") == "chat":
                        bot.chat_log.append(f"{ev.get('from')}: {ev.get('text')}")
        else:
            with bot.lock:
                summary = bot.user_message(bot.new_events, bot.results, now)
        return {"ok": True, "bot": bot_id, "in_game": bot.in_game, "summary": summary,
                "system_prompt": bot.system_prompt(), "state": bot.state}

    def queue_command(self, body: dict) -> dict:
        """Admin command for the addon to run on its next sync (lets a tester drive GMod via curl)."""
        cmd, args = body.get("command"), body.get("args") or []
        if cmd not in ADMIN_COMMANDS:
            raise ProtocolError(f"command must be one of {sorted(ADMIN_COMMANDS)}")
        if not isinstance(args, list) or len(args) > 20 or not all(isinstance(a, str) and len(a) <= 300 for a in args):
            raise ProtocolError("args must be a list of at most 20 short strings")
        with self._cmd_lock:
            if len(self.commands) >= 50:
                raise ProtocolError("command queue full (is GMod connected?)")
            self.commands.append({"command": cmd, "args": args})
            return {"ok": True, "queued": len(self.commands)}

    def set_paused(self, paused: bool) -> dict:
        self.paused = bool(paused)
        for bot in self.bots.values():
            bot.set_paused(self.paused)
        log.warning("daemon %s", "PAUSED" if self.paused else "resumed")
        return {"ok": True, "paused": self.paused}

    def status(self) -> dict:
        now = self.clock()
        return {
            "ok": True, "version": VERSION, "paused": self.paused,
            "gmod_connected": self.last_sync is not None and now - self.last_sync < 5,
            "game_enabled": self.game_enabled, "max_players": self.hello_info.get("max_players"),
            "world": {"map": self.world["map"], "online": self.world["online"]},
            "bots": {bid: {"name": b.name, "in_game": b.in_game, "provider": b.cfg.provider.name,
                           "active_provider": b.active_provider,
                           "stats": dict(b.stats), "last_error": b.last_error,
                           "tokens_last_hour": b.budget.used(now)} for bid, b in self.bots.items()},
        }

    def start(self) -> None:
        for b in self.bots.values():
            b.start()

    def stop(self) -> None:
        deadline = time.monotonic() + STOP_TIMEOUT
        for b in self.bots.values():
            b.request_stop()
        for b in self.bots.values():
            b.stop(timeout=max(0.0, deadline - time.monotonic()))


def make_handler(daemon: Daemon):
    class Handler(BaseHTTPRequestHandler):
        server_version = "gmai/" + VERSION
        protocol_version = "HTTP/1.1"
        timeout = 10  # idle/slow clients must not pin a thread forever

        def log_message(self, fmt, *args):  # route through logging, quiet by default
            log.debug("%s %s", self.address_string(), fmt % args)

        def _send(self, code: int, obj: dict) -> None:
            data = json.dumps(obj).encode()
            if code in CLOSE_ON:
                self.close_connection = True
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            if self.close_connection:
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)

        def _authed(self) -> bool:
            tok = daemon.cfg.token
            if not tok:
                return True
            got = self.headers.get("X-GMAI-Token", "")
            return hmac.compare_digest(got.encode(), tok.encode())

        def _body(self) -> dict:
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError as e:
                raise ProtocolError("bad Content-Length") from e
            if n < 0:
                raise ProtocolError("bad Content-Length")
            if n > MAX_BODY:
                raise BodyTooLarge("body too large")
            raw = self.rfile.read(n) if n else b"{}"
            try:
                val = json.loads(raw.decode("utf-8", "replace") or "{}")
            except json.JSONDecodeError as e:
                raise ProtocolError(f"invalid JSON: {e}") from e
            if isinstance(val, list) and not val:
                val = {}  # GMod's util.TableToJSON encodes an empty table as []
            if not isinstance(val, dict):
                raise ProtocolError("body must be a JSON object")
            return val

        def _host_ok(self) -> bool:
            addr, port = self.server.server_address[:2]
            if addr not in LOOPBACK_HOSTS:
                return True  # reachable from elsewhere by any name; the token is the gate
            return self.headers.get("Host", "") in (f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}")

        def _route(self, method: str) -> None:
            # browsers send Origin on cross-site requests; GMod's HTTP() and the CLI clients never do
            if "Origin" in self.headers:
                self._send(403, {"ok": False, "error": "Origin header not allowed"})
                return
            if not self._host_ok():  # DNS-rebinding guard
                self._send(403, {"ok": False, "error": "bad Host header"})
                return
            if not self._authed():
                self._send(401, {"ok": False, "error": "bad or missing X-GMAI-Token"})
                return
            ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if method == "POST" and ctype != "application/json":
                self._send(415, {"ok": False, "error": "Content-Type must be application/json"})
                return
            path = self.path.split("?", 1)[0].rstrip("/")
            parts = path.split("/")
            try:
                if method == "GET" and path == "/v1/health":
                    self._send(200, daemon.status())
                elif method == "POST" and path == "/v1/hello":
                    self._send(200, daemon.hello(self._body()))
                elif method == "POST" and path == "/v1/sync":
                    self._send(200, daemon.sync(self._body()))
                elif method == "POST" and path == "/v1/control/command":
                    self._send(200, daemon.queue_command(self._body()))
                elif method == "POST" and path == "/v1/control/pause":
                    self._send(200, daemon.set_paused(self._body().get("paused", True)))
                elif len(parts) == 5 and parts[1:3] == ["v1", "control"]:
                    if method == "POST" and parts[4] == "act":
                        self._send(200, daemon.control_act(parts[3], self._body()))
                    elif method == "GET" and parts[4] == "state":
                        self._send(200, daemon.control_state(parts[3]))
                    else:
                        self._send(404, {"ok": False, "error": "not found"})
                else:
                    self._send(404, {"ok": False, "error": "not found"})
            except BodyTooLarge as e:
                self._send(413, {"ok": False, "error": str(e)})
            except ProtocolError as e:
                self._send(400, {"ok": False, "error": str(e)})
            except Exception as e:  # never kill the server thread
                log.exception("handler error")
                self._send(500, {"ok": False, "error": type(e).__name__})

        def do_GET(self):
            self._route("GET")

        def do_POST(self):
            self._route("POST")

    return Handler


def serve(daemon: Daemon, host: str, port: int) -> ThreadingHTTPServer:
    if host not in LOOPBACK_HOSTS and not daemon.cfg.token:
        raise ConfigError(
            f"refusing to listen on {host or 'all interfaces'} without a token: set server.token_env in the "
            "config to an environment variable holding a non-empty secret (see docs/SETUP.md, Security)")
    httpd = ThreadingHTTPServer((host, port), make_handler(daemon))
    httpd.daemon_threads = True
    return httpd
