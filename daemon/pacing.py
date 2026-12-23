"""Human-like pacing (typing delay, chat splitting) and cost guards."""

from __future__ import annotations

import random
import re
import threading
from collections import deque

CHAT_LINE_MAX = 110  # GMod chat cuts around 126 bytes; stay under it


def typing_delay(text: str, cps: float, rng: random.Random, already_elapsed: float = 0.0) -> float:
    """Seconds to wait before a chat line appears.

    read/react time (overlaps with time already spent thinking) + typing time
    at `cps` chars/sec with jitter + a rare distraction pause.
    """
    react = rng.uniform(0.4, 1.3)
    typing = len(text) / cps * rng.uniform(0.85, 1.25)
    distraction = rng.uniform(0.8, 2.5) if rng.random() < 0.08 else 0.0
    return max(0.0, react - already_elapsed) + typing + distraction


def split_chat(text: str, limit: int = CHAT_LINE_MAX) -> list[str]:
    """Split long text into short chat lines like a human would (max 3 lines)."""
    text = " ".join(text.replace("\n", " ").split())
    if not text:
        return []
    if len(text) <= limit:
        return [text]
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text) if p.strip()]
    lines, cur = [], ""
    for p in parts:
        while len(p) > limit:
            cut = p.rfind(" ", 0, limit)
            cut = cut if cut > limit // 2 else limit
            if cur:
                lines.append(cur)
                cur = ""
            lines.append(p[:cut].strip())
            p = p[cut:].strip()
        if cur and len(cur) + 1 + len(p) > limit:
            lines.append(cur)
            cur = p
        else:
            cur = f"{cur} {p}".strip()
    if cur:
        lines.append(cur)
    return lines[:3]


class RateLimiter:
    """Sliding-window limiter: at most `limit` events per `window` seconds."""

    def __init__(self, limit: int, window: float = 60.0):
        self.limit, self.window = limit, window
        self._t: deque = deque()
        self._lock = threading.Lock()

    def try_acquire(self, now: float) -> bool:
        with self._lock:
            while self._t and now - self._t[0] >= self.window:
                self._t.popleft()
            if len(self._t) >= self.limit:
                return False
            self._t.append(now)
            return True


class TokenBudget:
    """Rolling one-hour token budget per bot (uses provider-reported usage)."""

    def __init__(self, per_hour: int):
        self.per_hour = per_hour
        self._t: deque = deque()  # (time, tokens)
        self._lock = threading.Lock()

    def _trim(self, now: float) -> int:
        with self._lock:
            while self._t and now - self._t[0][0] >= 3600:
                self._t.popleft()
            return sum(n for _, n in self._t)

    def add(self, tokens: int, now: float) -> None:
        with self._lock:
            self._t.append((now, max(0, int(tokens))))

    def exhausted(self, now: float) -> bool:
        return self._trim(now) >= self.per_hour

    def used(self, now: float) -> int:
        return self._trim(now)
