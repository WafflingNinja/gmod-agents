"""Per-bot, per-player "provoked" state machine and chat classification.

A bot starts friendly toward everyone. Rude/insulting chat aimed at the bot
adds anger points toward that one player. Anger decays over time
(provoke_cooldown seconds per point) and an apology clears it. The level is
told to the model every turn, and the daemon blocks insulting output while
the bot is calm toward everyone (see guard_output).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# ponytail: keyword heuristic, misses sarcasm/creative insults; the model can
# also call set_attitude, and an LLM classifier is the upgrade path.
_YOU = r"(?:you|u|ur|youre|you're|your|ya|yo)"
_INSULT_WORDS = (
    r"idiot|stupid|dumb|dumbass|moron|noob|newb|trash|garbage|loser|clown|bad|sucks?|"
    r"useless|worthless|pathetic|ugly|annoying|cringe|bozo|dogshit|shit|ass|asshole|bitch|"
    r"dick|dickhead|prick|wanker|twat|braindead"
)
_BARE_WORDS = (
    r"idiot|stupid|dumb|dumbass|moron|noob|trash|garbage|loser|clown|sucks|useless|worthless|"
    r"pathetic|ugly|annoying|cringe|bozo|asshole|bitch|dickhead|prick|wanker|twat|braindead"
)
_STRONG = re.compile(
    r"\b(?:f+u+c*k+\s*(?:you|u|off|yourself|urself)|stfu|kys|shut\s*(?:the\s*fuck\s*)?up|"
    r"piece\s+of\s+shit|go\s+die|nobody\s+likes\s+you|eat\s+shit)\b",
    re.IGNORECASE,
)
_SECOND_PERSON_INSULT = re.compile(
    rf"\b{_YOU}\b(?:\s+\w+){{0,3}}?\s+(?:are\s+|is\s+|r\s+|so\s+|such\s+an?\s+|an?\s+|a\s+|literally\s+)*(?:{_INSULT_WORDS})\b",
    re.IGNORECASE,
)
_BARE_INSULT = re.compile(rf"\b(?:{_BARE_WORDS})\b", re.IGNORECASE)
_NEGATED = re.compile(rf"\b(?:not|aint|ain't|isnt|isn't|never|no)\s+(?:\w+\s+)?(?:{_INSULT_WORDS})\b", re.IGNORECASE)
_APOLOGY = re.compile(
    r"\b(?:sorry|sry|srry|soz|my\s+bad|my\s+b|apologi[sz]e|didn'?t\s+mean|didnt\s+mean|forgive\s+me|no\s+offen[cs]e|i\s+was\s+joking|jk)\b",
    re.IGNORECASE,
)

LEVEL_NAMES = {0: "friendly", 1: "annoyed", 2: "provoked", 3: "furious"}


def classify(text: str, mentions_me: bool) -> tuple[str, float]:
    """Return ("insult", severity) / ("apology", 0) / ("neutral", 0)."""
    t = text.strip()
    if _APOLOGY.search(t):
        return "apology", 0.0
    if _STRONG.search(t):
        return "insult", 2.0
    if _NEGATED.search(t):
        return "neutral", 0.0
    if _SECOND_PERSON_INSULT.search(t):
        return "insult", 1.0
    if mentions_me and _BARE_INSULT.search(t):
        return "insult", 1.0
    return "neutral", 0.0


def is_insulting(text: str) -> bool:
    return classify(text, mentions_me=False)[0] == "insult"


@dataclass
class _Grudge:
    anger: float = 0.0
    updated: float = 0.0
    last_reason: str = ""
    reason_at: float = 0.0
    apologised_at: float | None = None


class MoodBook:
    MAX_ANGER = 4.0

    def __init__(self, temper: float = 1.0, cooldown: float = 180.0):
        self.temper = temper
        self.cooldown = cooldown  # seconds for one anger point to fade
        self._g: dict[str, _Grudge] = {}

    def _get(self, player: str, now: float) -> _Grudge:
        g = self._g.setdefault(player.lower(), _Grudge(updated=now))
        if g.anger > 0:
            g.anger = max(0.0, g.anger - (now - g.updated) / self.cooldown)
        g.updated = now
        return g

    def _add(self, player: str, points: float, reason: str, now: float) -> None:
        g = self._get(player, now)
        g.anger = min(self.MAX_ANGER, g.anger + points * self.temper)
        g.last_reason, g.reason_at = reason, now
        g.apologised_at = None

    def observe_chat(self, player: str, text: str, directed: bool, mentions_me: bool, now: float) -> str | None:
        """Update state from a chat line. Returns 'insult'/'apology' if state changed."""
        kind, sev = classify(text, mentions_me)
        if kind == "insult" and directed:
            self._add(player, sev, f'said "{text[:60]}"', now)
            return "insult"
        if kind == "apology" and player.lower() in self._g:
            g = self._get(player, now)
            if g.anger > 0:
                g.anger, g.apologised_at = 0.0, now
                return "apology"
        return None

    def on_killed_by(self, player: str, now: float) -> None:
        self._add(player, 0.3, "killed you", now)

    def set_attitude(self, player: str, attitude: str, now: float) -> None:
        if attitude == "calm":
            g = self._get(player, now)
            g.anger = 0.0
        else:
            g = self._get(player, now)
            g.anger = max(g.anger, 1.0)
            g.last_reason, g.reason_at = "you decided they were rude", now

    def level(self, player: str, now: float) -> int:
        a = self._get(player, now).anger if player.lower() in self._g else 0.0
        if a >= 2.5:
            return 3
        if a >= 1.5:
            return 2
        if a > 0.3:
            return 1
        return 0

    def any_provoked(self, now: float) -> bool:
        return any(self.level(p, now) > 0 for p in list(self._g))

    def describe(self, now: float) -> list[str]:
        lines = []
        for p in sorted(self._g):
            lvl = self.level(p, now)
            g = self._g[p]
            if lvl > 0:
                left = int(g.anger * self.cooldown)
                lines.append(
                    f"{p}: {LEVEL_NAMES[lvl].upper()} ({lvl}/3) because they {g.last_reason} "
                    f"{int(now - g.reason_at)}s ago. You may swear at and roast {p} (only {p}). "
                    f"Calms in ~{left}s or if they apologise."
                )
            elif g.apologised_at is not None and now - g.apologised_at < 120:
                lines.append(f"{p}: apologised {int(now - g.apologised_at)}s ago, you're cool again (maybe a bit wary).")
        return lines


def guard_output(text: str, mood: MoodBook, now: float, blocklist: list) -> tuple[bool, str]:
    """Decide if a chat line may be sent. Returns (allowed, reason)."""
    for pat in blocklist:
        if pat.search(text):
            return False, "blocklist"
    if is_insulting(text) and not mood.any_provoked(now):
        return False, "toxic while calm"
    return True, ""
