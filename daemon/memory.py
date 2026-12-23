"""Per-bot long-term memory of players and events, persisted as JSON."""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

from .summary import clean_text

log = logging.getLogger("gmai.memory")

MAX_NOTES_PER_PLAYER = 8
MAX_EVENTS = 40
MAX_PLAYERS = 200


class Memory:
    def __init__(self, path: Path | None):
        self.path = path
        self.data = {"players": {}, "events": []}
        self.dirty = False
        if path and path.exists():
            self._load(path)

    def _load(self, path: Path) -> None:
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                raise ValueError("top level is not an object")
            players, events = loaded.get("players", {}), loaded.get("events", [])
            if not isinstance(players, dict) or not isinstance(events, list):
                raise ValueError("players/events have the wrong type")
            self.data["players"] = {str(k): v for k, v in players.items() if isinstance(v, dict)}
            self.data["events"] = [str(e) for e in events][-MAX_EVENTS:]
        except (OSError, ValueError, TypeError, UnicodeDecodeError, AttributeError) as e:
            log.warning("memory file %s unreadable (%s), starting fresh", path, e)
            try:
                os.replace(path, path.with_name(path.name + ".corrupt"))
            except OSError:
                pass

    def _player(self, name: str) -> dict:
        players = self.data["players"]
        key = name.lower()
        if key not in players:
            if len(players) >= MAX_PLAYERS:
                oldest = min(players, key=lambda k: players[k].get("last_seen", 0))
                del players[oldest]
            players[key] = {"name": name, "first_seen": time.time(), "last_seen": 0, "sessions": 0,
                            "notes": [], "insults": 0, "apologies": 0, "killed_me": 0, "i_killed": 0}
        return players[key]

    def seen(self, name: str) -> bool:
        """Mark a player present. Returns True if they are new to this bot."""
        is_new = name.lower() not in self.data["players"]
        p = self._player(name)
        if time.time() - p.get("last_seen", 0) > 1800:
            p["sessions"] = p.get("sessions", 0) + 1
            self.dirty = True
        p["last_seen"] = time.time()  # not persisted on its own, saved with the next real change
        return is_new

    def bump(self, name: str, counter: str) -> None:
        p = self._player(name)
        p[counter] = p.get(counter, 0) + 1
        self.dirty = True

    def note(self, text: str, player: str | None = None) -> None:
        text = clean_text(text, 160)
        if player:
            notes = self._player(player).setdefault("notes", [])
            notes.append(text)
            del notes[:-MAX_NOTES_PER_PLAYER]
        else:
            self.event(text)
        self.dirty = True

    def event(self, text: str) -> None:
        ev = self.data["events"]
        ev.append(f"{time.strftime('%m-%d %H:%M')} {clean_text(text, 140)}")
        del ev[:-MAX_EVENTS]
        self.dirty = True

    def describe(self, present: list[str], max_events: int = 4) -> list[str]:
        lines = []
        for name in present:
            p = self.data["players"].get(name.lower())
            if not p:
                continue
            bits = [f"met {p.get('sessions', 0)}x"]
            for k, label in (("insults", "insulted you"), ("apologies", "apologised"),
                             ("killed_me", "killed you"), ("i_killed", "you killed them")):
                if p.get(k):
                    bits.append(f"{label} {p[k]}x")
            notes = "; ".join(clean_text(n) for n in (p.get("notes") or [])[-3:])
            lines.append(f"{clean_text(p.get('name', name))}: {', '.join(bits)}" + (f". notes: {notes}" if notes else ""))
        lines += [f"event: {e}" for e in self.data["events"][-max_events:]]
        return lines

    def save(self) -> None:
        if not self.path or not self.dirty:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
            self.dirty = False
        except Exception as e:  # e.g. RuntimeError if another thread mutated data mid-dump
            log.error("cannot save memory %s: %s", self.path, e)
