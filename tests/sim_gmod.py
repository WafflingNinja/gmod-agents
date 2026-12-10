"""Simulated GMod addon: speaks the same HTTP protocol as addon/gmod_agents.

Used by the integration tests, and runnable by hand to smoke-test a running
daemon without the game:

    python tests/sim_gmod.py --url http://127.0.0.1:27099 --say "alex follow me"
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request

FINAL_TOOLS = {"walk_to", "spawn_prop", "build", "weld", "rope", "freeze", "remove_prop", "equip", "jump", "use"}


class SimGMod:
    def __init__(self, url: str, human: str = "Human", token: str | None = None):
        self.url, self.human, self.token = url.rstrip("/"), human, token
        self.roster: dict = {}
        self.spawned: dict = {}  # bot id -> state
        self.events: list = []
        self.results: list = []
        self.log: list = []  # (time, action)
        self.paused = False

    def _post(self, path: str, body) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["X-GMAI-Token"] = self.token
        req = urllib.request.Request(self.url + path, json.dumps(body).encode(), headers, method="POST")
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())

    def hello(self) -> dict:
        r = self._post("/v1/hello", {"map": "gm_construct", "server": "sim", "addon_version": "sim", "max_players": 8})
        self.roster = {b["id"]: b for b in r["roster"]}
        return r

    def add_bot(self, bot_id: str) -> None:
        name = self.roster[bot_id]["name"]
        self.spawned[bot_id] = {"name": name, "alive": True, "hp": 100, "armor": 0, "pos": [0, 0, 0], "yaw": 0,
                                "weapon": "physgun", "weapons": ["physgun", "toolgun"], "task": {"type": "idle"},
                                "nearby": [{"name": self.human, "kind": "player", "dist": 200, "dir": "ahead",
                                            "hp": 100, "visible": True, "bot": False}],
                                "props": [], "prop_count": 0, "prop_max": 30}
        self.events.append({"type": "spawned", "bot": bot_id})

    def chat(self, text: str, sender: str | None = None) -> None:
        self.events.append({"type": "chat", "from": sender or self.human, "text": text, "team": False, "from_bot": False})

    def players(self) -> list:
        return [{"name": self.human, "bot": False, "alive": True}] + [
            {"name": s["name"], "bot": True, "alive": True} for s in self.spawned.values()]

    def sync(self) -> list:
        body = {"map": "gm_construct", "time": time.time(), "players": self.players(),
                "bots": self.spawned, "events": self.events, "results": self.results}
        self.events, self.results = [], []
        r = self._post("/v1/sync", body)
        self.paused = r.get("paused", False)
        for a in r.get("actions", []):
            self.log.append((time.monotonic(), a))
            self._execute(a)
        return r.get("actions", [])

    def _execute(self, a: dict) -> None:
        st = self.spawned.get(a["bot"])
        if st is None:
            return
        tool, args = a["tool"], a["args"]
        if tool == "say":  # Lua: ply:Say() -> PlayerSay hook -> chat event
            self.events.append({"type": "chat", "from": st["name"], "text": args["text"], "from_bot": True})
            return
        if tool == "typing":
            return
        if tool in ("follow", "walk_to", "attack", "look_at", "flee"):
            st["task"] = {"type": tool, "target": args.get("player") or args.get("target") or args.get("from"), "status": "running"}
        elif tool == "stop":
            st["task"] = {"type": "idle"}
        self.results.append({"bot": a["bot"], "id": a["id"], "tool": tool, "ok": True,
                             "final": tool in FINAL_TOOLS, "msg": "done" if tool in FINAL_TOOLS else "started"})

    def run_for(self, seconds: float, poll: float = 0.1) -> list:
        got, end = [], time.monotonic() + seconds
        while time.monotonic() < end:
            got += self.sync()
            time.sleep(poll)
        return got

    def wait_for(self, pred, timeout: float = 10.0, poll: float = 0.1) -> list:
        got, end = [], time.monotonic() + timeout
        while time.monotonic() < end:
            got += self.sync()
            if pred(got):
                return got
            time.sleep(poll)
        return got


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:27099")
    ap.add_argument("--say", default="hey alex follow me")
    ap.add_argument("--seconds", type=float, default=10)
    args = ap.parse_args()
    sim = SimGMod(args.url)
    print("roster:", list(sim.hello()["roster"]))
    for bid in sim.roster:
        sim.add_bot(bid)
    sim.run_for(1.5)
    sim.chat(args.say)
    for a in sim.run_for(args.seconds):
        print(a["bot"], a["tool"], json.dumps(a["args"]))


if __name__ == "__main__":
    main()
