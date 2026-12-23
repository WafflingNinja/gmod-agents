import random

from daemon.pacing import CHAT_LINE_MAX, RateLimiter, TokenBudget, split_chat, typing_delay


def test_typing_delay_scales_with_length_and_speed():
    short = [typing_delay("hi", 7, random.Random(i)) for i in range(50)]
    long = [typing_delay("x" * 70, 7, random.Random(i)) for i in range(50)]
    fast = [typing_delay("x" * 70, 20, random.Random(i)) for i in range(50)]
    assert sum(long) / 50 > sum(short) / 50 + 5
    assert sum(fast) / 50 < sum(long) / 50


def test_typing_delay_bounds():
    for i in range(200):
        d = typing_delay("x" * 35, 7, random.Random(i))
        # react 0.4-1.3 + 5s*(0.85..1.25) + optional 0.8-2.5 distraction
        assert 0.4 + 35 / 7 * 0.85 - 1e-9 <= d <= 1.3 + 35 / 7 * 1.25 + 2.5 + 1e-9


def test_thinking_time_overlaps_reaction_time():
    a = typing_delay("hello", 7, random.Random(1), already_elapsed=0)
    b = typing_delay("hello", 7, random.Random(1), already_elapsed=10)
    assert b < a
    assert b >= 5 / 7 * 0.85  # typing itself is never skipped


def test_typing_delay_deterministic_with_seed():
    assert typing_delay("abc", 7, random.Random(3)) == typing_delay("abc", 7, random.Random(3))


def test_split_chat():
    assert split_chat("  hi   there \n") == ["hi there"]
    assert split_chat("") == []
    text = "first sentence is here. " * 12
    lines = split_chat(text)
    assert 1 < len(lines) <= 3
    assert all(len(line) <= CHAT_LINE_MAX for line in lines)
    words = split_chat("a" * 300)
    assert all(len(line) <= CHAT_LINE_MAX for line in words)


def test_rate_limiter_sliding_window():
    rl = RateLimiter(3, window=60)
    assert all(rl.try_acquire(t) for t in (0, 1, 2))
    assert not rl.try_acquire(30)
    assert rl.try_acquire(60.5)  # first call expired


def test_token_budget_thread_safe():
    import threading
    b = TokenBudget(10**9)
    errs = []

    def writer():
        for i in range(20000):
            b.add(1, i * 0.01)

    def reader():
        try:
            for _ in range(2000):
                b.used(0.0)
                b.exhausted(0.0)
        except RuntimeError as e:  # "deque mutated during iteration"
            errs.append(e)

    ts = [threading.Thread(target=writer), threading.Thread(target=reader)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs
    assert b.used(200.0) == 20000


def test_token_budget():
    b = TokenBudget(1000)
    b.add(600, 0)
    assert not b.exhausted(1)
    b.add(500, 10)
    assert b.exhausted(11)
    assert not b.exhausted(3601)  # first entry rolled off
    assert b.used(3700) == 0
