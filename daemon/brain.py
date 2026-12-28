"""One decision loop per bot: events in -> LLM call -> actions out."""

from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
from collections import deque

from . import tools as T
from .config import BotConfig, Config
from .memory import Memory
from .pacing import RateLimiter, TokenBudget, split_chat, typing_delay
from .persona import MoodBook, guard_output
from .providers import ProviderError, make_provider
from .summary import build_user_message

log = logging.getLogger("gmai.brain")

MAX_CALLS_PER_TURN = 5
SAY_GAP = 12.0  # min seconds between bot chat lines unless a human spoke since
QUIET_TOOLS = {"say", "look_at", "gesture", "jump", "crouch", "equip", "freeze"}  # finishing these does not wake the model
CONVERSATION_WINDOW = 25.0  # s: a human talking this soon after we spoke is talking to us
URGENT_EVENTS = {"hurt", "spawned"}
NEG_INF = float("-inf")
STATE_TTL = 10.0  # s without a state report: GMod is gone or loading, do not spend LLM calls
PRIMARY_RETRY = 300.0  # s on a failover provider before the first one gets another chance
MAX_PENDING_EVENTS = 60
CHAT_TOOLS = {"say", "typing", "thinking"}  # still allowed while dead


class Bot:
    def __init__(self, cfg: BotConfig, dcfg: Config, global_limiter: RateLimiter,
                 next_id, clock=time.monotonic, seed: int | None = None):
        self.cfg = cfg
        self.dcfg = dcfg
        self.clock = clock
        self.next_id = next_id
        self.rng = random.Random(seed)
        self.provider = make_provider(cfg.provider, seed)
        backups = [p for p in cfg.failovers if p.type != "external"]  # external has no brain to fall back to
        self.provider_chain = [self.provider] + [make_provider(p, seed) for p in backups]
        self.provider_names = [cfg.provider.name] + [p.name for p in backups]
        self.provider_index = 0
        self.failed_over_at = NEG_INF
        self.paused = False
        self.epoch = 0  # changes when the bot leaves or is paused: replies to older prompts are void
        self.mood = MoodBook(cfg.temper, cfg.provoke_cooldown)
        self.memory = Memory(dcfg.data_dir / f"{cfg.id}.json")
        self.limiter = RateLimiter(cfg.max_calls_per_minute)
        self.global_limiter = global_limiter
        self.budget = TokenBudget(cfg.max_tokens_per_hour)
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self._stop = threading.Event()
        self.thread: threading.Thread | None = None

        self.state: dict | None = None
        self.last_state_at = NEG_INF
        self.in_game = False
        self.world: dict = {"map": "?", "online": [], "humans": set()}
        self.new_events: list[dict] = []
        self.results: list[dict] = []
        self.recent_results: deque = deque(maxlen=200)  # as many as the addon can resend
        self.chat_log: deque = deque(maxlen=8)
        self.recent_actions: deque = deque(maxlen=5)
        self.outbox: list[tuple[float, dict]] = []
        self.last_human_chat: dict[str, float] = {}
        self.partners: dict[str, float] = {}
        self.urgent_at: float | None = None
        self.last_think = NEG_INF
        self.last_say_at = NEG_INF
        self.wait_until = NEG_INF
        self.backoff_until = NEG_INF
        self.last_save = clock()
        self.stats = {"calls": 0, "errors": 0, "tokens": 0, "blocked_says": 0, "rate_limited": 0}
        self.last_error: str | None = None
        self.consecutive_errors = 0

    # ---------- identity ----------
    @property
    def name(self) -> str:
        return self.cfg.name

    def mentions_me(self, text: str) -> bool:
        t = text.lower()
        names = {self.cfg.name.lower(), *self.cfg.aliases}
        first = re.split(r"[_\-\s.]", self.cfg.name.lower())[0]
        if len(first) >= 3:
            names.add(first)
        return any(re.search(rf"(?<![a-z0-9]){re.escape(n)}(?![a-z0-9])", t) for n in names if n)

    def is_directed(self, player: str, text: str, now: float) -> bool:
        if self.mentions_me(text):
            return True
        if now - self.partners.get(player.lower(), NEG_INF) < CONVERSATION_WINDOW:
            return True
        humans = self.world.get("humans", set())
        ai_in_game = len(self.world.get("online", [])) - len(humans)
        return len(humans) == 1 and ai_in_game <= 1  # 1-on-1: everything is for me

    # ---------- inputs from Lua ----------
    def update_state(self, st: dict, world: dict, now: float) -> None:
        with self.lock:
            self.state = st
            self.last_state_at = now
            self.world = world
            if not st.get("alive", True):  # a corpse cannot act; Lua would only answer "you are dead"
                self.outbox = [(t, a) for t, a in self.outbox if a["tool"] in CHAT_TOOLS]
            if not self.in_game:
                self.in_game = True
                self.urgent_at = now
            for h in world.get("humans", ()):
                if self.memory.seen(h):
                    self.memory.event(f"met {h} for the first time")

    def leave_game(self) -> None:
        with self.lock:
            self.in_game = False
            self.epoch += 1
            self.state = None
            self.outbox.clear()
            self.new_events, self.results = [], []

    def on_event(self, ev: dict, now: float) -> None:
        t = ev.get("type")
        with self.lock:
            if not self.in_game and self.provider is not None:
                return  # nobody is there to hear it, and a backlog would be sent to the LLM on join
            if t == "chat":
                self._on_chat(ev, now)
                del self.new_events[:-MAX_PENDING_EVENTS]
                return
            if t == "death":
                victim, attacker = ev.get("victim"), ev.get("attacker")
                if victim == self.name:
                    if attacker and attacker != self.name and attacker in self.world.get("humans", ()):
                        self.mood.on_killed_by(attacker, now)
                        self.memory.bump(attacker, "killed_me")
                    self.urgent_at = now
                elif attacker == self.name and victim:
                    self.memory.bump(victim, "i_killed")
            elif t == "join":
                self.memory.event(f"{ev.get('name')} joined")
                self._urgent_soon(now, 1.0, 3.0)
            elif t == "leave":
                self.memory.event(f"{ev.get('name')} left")
            elif t in URGENT_EVENTS:
                self.urgent_at = now
            self.new_events.append(ev)
            del self.new_events[:-MAX_PENDING_EVENTS]

    def _urgent_soon(self, now: float, lo: float, hi: float) -> None:
        at = now + self.rng.uniform(lo, hi)
        self.urgent_at = at if self.urgent_at is None else min(self.urgent_at, at)

    def _on_chat(self, ev: dict, now: float) -> None:
        sender, text = str(ev.get("from", "")), str(ev.get("text", ""))
        if sender == self.name:
            self.chat_log.append(f"{sender} (you): {text}")
            return
        if ev.get("from_bot"):
            # only bot chat aimed at me is shown to the model, otherwise bots echo/loop each other
            if self.mentions_me(text):
                self.new_events.append(ev)
                if self.rng.random() < self.cfg.reply_to_bots:
                    self._urgent_soon(now, 1.0, 3.0)
            return
        self.new_events.append(ev)
        self.last_human_chat[sender.lower()] = now
        directed = self.is_directed(sender, text, now)
        change = self.mood.observe_chat(sender, text, directed, self.mentions_me(text), now)
        if change == "insult":
            self.memory.bump(sender, "insults")
        elif change == "apology":
            self.memory.bump(sender, "apologies")
        if directed or self.rng.random() < self.cfg.chattiness:
            self._urgent_soon(now, 0.2, 0.9)

    def add_result(self, r: dict, now: float) -> None:
        with self.lock:
            # the addon resends results when a sync reply was lost
            if str(r.get("id", "")).startswith("a") and r in self.recent_results:
                return
            self.results.append(r)
            self.recent_results.append(r)
            if r.get("final") and (not r.get("ok", True) or r.get("tool") not in QUIET_TOOLS):
                self._urgent_soon(now, 0.3, 1.2)

    # ---------- decision ----------
    def should_think(self, now: float) -> bool:
        if self.paused or not self.in_game or self.provider is None:
            return False
        if now - self.last_state_at > STATE_TTL or not (self.state or {}).get("alive", True):
            return False
        if now < self.backoff_until or now - self.last_think < self.cfg.min_think_gap:
            return False
        if self.urgent_at is not None and now >= self.urgent_at:
            return True
        if now < self.wait_until:
            return False
        if now - self.last_think >= self.cfg.idle_interval:
            return True
        return bool(self.new_events or self.results) and now - self.last_think >= self.cfg.think_interval

    def system_prompt(self) -> str:
        return f"{self.dcfg.base_prompt}\n\n{self.cfg.personality_text}\n\nYour in-game name: {self.name}"

    def _use_provider(self, index: int) -> None:
        self.provider_index, self.provider = index, self.provider_chain[index]

    @property
    def active_provider(self) -> str:
        return self.provider_names[self.provider_index]

    def _try_next_provider(self, now: float) -> bool:
        """Move to the next provider in the failover chain if one remains.

        Returns True when a failover happened (caller should back off briefly and
        retry with the new provider). When the chain is exhausted it starts over
        at the first provider and returns False (caller backs off longer).
        """
        if self.provider_index + 1 < len(self.provider_chain):
            self._use_provider(self.provider_index + 1)
            self.failed_over_at = now
            return True
        if self.provider_index:
            self._use_provider(0)
        return False

    def user_message(self, events: list[dict], results: list[dict], now: float) -> str:
        present = [n for n in self.world.get("online", []) if n != self.name]
        return build_user_message(
            me=self.name, state=self.state, world=self.world, new_events=events,
            old_chat=list(self.chat_log)[-6:], results=results,
            mood_lines=self.mood.describe(now), memory_lines=self.memory.describe(present),
            my_recent=list(self.recent_actions),
        )

    def think(self) -> None:
        now = self.clock()
        if self.budget.exhausted(now):
            self.backoff_until = now + 30
            self.last_error = "hourly token budget exhausted"
            return
        if not self.limiter.try_acquire(now) or not self.global_limiter.try_acquire(now):
            self.stats["rate_limited"] += 1
            self.backoff_until = now + 2.0
            return
        self.last_think = now
        if self.provider_index and now - self.failed_over_at >= PRIMARY_RETRY:
            self._use_provider(0)
        with self.lock:
            epoch = self.epoch
            pending_events, pending_results = list(self.new_events), list(self.results)
            msgs = [{"role": "system", "content": self.system_prompt()},
                    {"role": "user", "content": self.user_message(pending_events, pending_results, now)}]
        log.debug("[%s] prompt:\n%s", self.cfg.id, msgs[1]["content"])
        self._queue("thinking", {"on": True}, now)
        try:
            comp = self.provider.complete(msgs, T.openai_tools(), self.cfg.max_tokens, self.cfg.temperature)
        except ProviderError as e:
            self.stats["errors"] += 1
            self.last_error = str(e)
            failed = self.active_provider
            if self._try_next_provider(self.clock()):
                log.warning("[%s] provider %s failed (%s); failing over to %s",
                            self.cfg.id, failed, e, self.active_provider)
                self.backoff_until = self.clock() + 1.0
                return
            self.consecutive_errors += 1
            self.backoff_until = self.clock() + min(30.0, 2.0 * (1 + self.consecutive_errors))
            log.warning("[%s] provider error: %s", self.cfg.id, e)
            return
        finally:
            self._queue("thinking", {"on": False}, self.clock())
        self.consecutive_errors = 0
        # Only consume what was in the prompt; anything newer stays for next turn.
        with self.lock:
            seen = {id(x) for x in (*pending_events, *pending_results)}  # by identity: the list may have been trimmed
            self.new_events = [x for x in self.new_events if id(x) not in seen]
            self.results = [x for x in self.results if id(x) not in seen]
            if self.urgent_at is not None and not self.new_events:
                self.urgent_at = None
            for ev in pending_events:
                if ev.get("type") == "chat":
                    self.chat_log.append(f"{ev.get('from')}: {ev.get('text')}")
        done = self.clock()
        self.stats["calls"] += 1
        self.stats["tokens"] += comp.tokens
        self.budget.add(comp.tokens, done)
        calls = comp.calls
        log.info("[%s] decided in %.1fs: %s", self.cfg.id, done - now,
                 ", ".join(f"{n}{json.dumps(a)}" for n, a in calls) or "(nothing)")
        if not calls and comp.text and self.cfg.provider.text_as_say:
            calls = [("say", {"text": comp.text.splitlines()[0]})]
        with self.lock:
            if epoch != self.epoch:
                log.info("[%s] dropped the reply: the bot left or was paused meanwhile", self.cfg.id)
                return
            self.submit(calls, done, elapsed=done - now)

    # ---------- outputs ----------
    def _queue(self, tool: str, args: dict, release: float) -> str:
        aid = f"a{self.next_id()}"
        with self.lock:  # think() queues 'thinking' outside the lock; pop_due rebuilds the outbox
            self.outbox.append((release, {"id": aid, "bot": self.cfg.id, "tool": tool, "args": args}))
        return aid

    def submit(self, calls: list, now: float, elapsed: float = 0.0) -> list[dict]:
        """Validate tool calls and turn them into queued actions. Returns per-call results."""
        out = []
        with self.lock:
            if self.paused:
                return [{"tool": name, "ok": False, "error": "bots are paused"} for name, _ in calls[:MAX_CALLS_PER_TURN]]
            for name, args in calls[:MAX_CALLS_PER_TURN]:
                if isinstance(args, dict) and "__invalid__" in args:
                    out.append({"tool": name, "ok": False, "error": "arguments were not valid JSON"})
                    continue
                ok, clean = T.validate(name, args)
                if not ok:
                    out.append({"tool": name, "ok": False, "error": clean})
                    self.results.append({"tool": name, "ok": False, "msg": clean})
                    continue
                out.append(self._apply(name, clean, now, elapsed))
        return out

    def _apply(self, name: str, args: dict, now: float, elapsed: float) -> dict:
        self.recent_actions.append(name + (f"({str(next(iter(args.values())))[:60]})" if args else ""))
        if name == "wait":
            self.wait_until = now + args.get("seconds", 5)
            return {"tool": name, "ok": True}
        if name == "remember":
            self.memory.note(args["note"], args.get("player"))
            return {"tool": name, "ok": True}
        if name == "set_attitude":
            self.mood.set_attitude(args["player"], args["attitude"], now)
            return {"tool": name, "ok": True}
        if name == "say":
            return self._say(args, now, elapsed)
        return {"tool": name, "ok": True, "action_ids": [self._queue(name, args, now)]}

    def _say(self, args: dict, now: float, elapsed: float) -> dict:
        text = args["text"]
        allowed, why = guard_output(text, self.mood, now, self.dcfg.blocklist)
        if not allowed:
            self.stats["blocked_says"] += 1
            self.results.append({"tool": "say", "ok": False, "msg": f"message blocked ({why}); stay friendly"})
            log.info("[%s] blocked say (%s): %s", self.cfg.id, why, text)
            return {"tool": "say", "ok": False, "error": f"blocked: {why}"}
        if now - self.last_say_at < SAY_GAP and max(self.last_human_chat.values(), default=-1e9) <= self.last_say_at:
            self.results.append({"tool": "say", "ok": False, "msg": "you just spoke, stay quiet unless you have something new"})
            return {"tool": "say", "ok": False, "error": "talking too much"}
        self.last_say_at = now
        lines = split_chat(text)
        at, ids = now, []
        for i, line in enumerate(lines):
            at += typing_delay(line, self.cfg.typing_cps, self.rng, elapsed if i == 0 else 0.0)
            ids.append(self._queue("say", {"text": line, "team": bool(args.get("team"))}, at))
        if lines:
            self._queue("typing", {"seconds": round(at - now, 2)}, now)
        for p, t in self.last_human_chat.items():
            if now - t < CONVERSATION_WINDOW:
                self.partners[p] = at
        return {"tool": "say", "ok": True, "action_ids": ids, "delay": round(at - now, 2)}

    def pop_due(self, now: float) -> list[dict]:
        with self.lock:
            due = [a for t, a in self.outbox if t <= now]
            self.outbox = [(t, a) for t, a in self.outbox if t > now]
            due.sort(key=lambda a: 0 if a["tool"] == "typing" else 1)
            return due

    # ---------- loop ----------
    def run(self) -> None:
        while not self._stop.is_set():
            try:
                if self.should_think(self.clock()):
                    self.think()
                if self.clock() - self.last_save > 30:
                    self.last_save = self.clock()
                    with self.lock:  # event handlers mutate memory under this lock
                        self.memory.save()
            except Exception:  # keep the bot alive no matter what
                self.stats["errors"] += 1
                log.exception("[%s] think crashed", self.cfg.id)
                self.backoff_until = self.clock() + 5
            self.wake.wait(0.05)
            self.wake.clear()

    def set_paused(self, paused: bool) -> None:
        with self.lock:
            self.paused = paused
            self.epoch += 1
            self.outbox.clear()
            self.backoff_until = NEG_INF

    def start(self) -> None:
        self.thread = threading.Thread(target=self.run, name=f"bot-{self.cfg.id}", daemon=True)
        self.thread.start()

    def request_stop(self) -> None:
        self._stop.set()
        self.wake.set()

    def stop(self, timeout: float = 5) -> None:
        """Save memory and stop; does not wait for an LLM request that is still running."""
        self.request_stop()
        if self.thread:
            self.thread.join(timeout=timeout)
        try:
            with self.lock:
                self.memory.save()
        except Exception:  # the other bots still have to be saved
            log.exception("[%s] cannot save memory", self.cfg.id)
        for p in self.provider_chain:
            if p:
                p.close()
