import re

import pytest

from daemon.persona import MoodBook, classify, guard_output


@pytest.mark.parametrize("text, mentions, kind", [
    ("you're trash", False, "insult"),
    ("ur so bad lol", False, "insult"),
    ("fuck you alex", True, "insult"),
    ("stfu", False, "insult"),
    ("alex is a clown", True, "insult"),
    ("are you a bot?", False, "neutral"),
    ("you're not bad", False, "neutral"),
    ("this map is shit", False, "neutral"),
    ("nice build", False, "neutral"),
    ("sorry man", False, "apology"),
    ("my bad alex", True, "apology"),
])
def test_classify(text, mentions, kind):
    assert classify(text, mentions)[0] == kind


def test_strong_insults_weigh_more():
    assert classify("fuck off", False)[1] > classify("you're dumb", False)[1]


def test_provoked_flow_insult_decay_and_apology():
    m = MoodBook(temper=1.0, cooldown=100)
    t = 0.0
    assert m.level("Bob", t) == 0
    assert m.observe_chat("Bob", "you're trash", directed=True, mentions_me=False, now=t) == "insult"
    assert m.level("Bob", t) == 1
    assert m.any_provoked(t)
    assert m.observe_chat("Bob", "stfu", True, False, t) == "insult"
    assert m.level("Bob", t) == 3
    # other players unaffected
    assert m.level("Ann", t) == 0
    # decays: 3 points * 100 s
    assert m.level("Bob", t + 200) == 1
    assert m.level("Bob", t + 400) == 0
    # apology clears immediately
    m.observe_chat("Bob", "you suck", True, False, 500)
    assert m.level("Bob", 500) == 1
    assert m.observe_chat("Bob", "sorry dude", False, False, 510) == "apology"
    assert m.level("Bob", 510) == 0
    assert any("apologised" in line for line in m.describe(520))


def test_undirected_insult_ignored():
    m = MoodBook()
    assert m.observe_chat("Bob", "you're trash", directed=False, mentions_me=False, now=0) is None
    assert m.level("Bob", 0) == 0


def test_temper_scales_anger():
    hot, cool = MoodBook(temper=2.0), MoodBook(temper=0.25)
    for m in (hot, cool):
        m.observe_chat("Bob", "you're dumb", True, False, 0)
    assert hot.level("Bob", 0) == 2
    assert cool.level("Bob", 0) == 0


def test_kills_add_anger():
    m = MoodBook()
    m.on_killed_by("Bob", 0)
    assert m.level("Bob", 0) == 0
    m.on_killed_by("Bob", 1)
    assert m.level("Bob", 1) == 1


def test_set_attitude_tool():
    m = MoodBook()
    m.set_attitude("Bob", "provoked", 0)
    assert m.level("Bob", 0) == 1
    m.set_attitude("Bob", "calm", 1)
    assert m.level("Bob", 1) == 0


def test_describe_mentions_rules_and_target():
    m = MoodBook(cooldown=60)
    m.observe_chat("Bob", "fuck you", True, False, 0)
    line = " ".join(m.describe(10))
    assert "bob" in line and "PROVOKED" in line and "only bob" in line and "apologise" in line


def test_guard_blocks_toxicity_while_calm_only():
    m = MoodBook()
    assert guard_output("hey whats up", m, 0, []) == (True, "")
    assert guard_output("you're trash lol", m, 0, [])[0] is False
    m.observe_chat("Bob", "you're trash", True, False, 0)
    assert guard_output("no YOU'RE trash bob", m, 1, [])[0] is True


def test_guard_blocklist_always_applies():
    m = MoodBook()
    m.set_attitude("Bob", "provoked", 0)
    allowed, why = guard_output("go kill yourself", m, 0, [re.compile(r"kill\s+your\s*self", re.I)])
    assert not allowed and why == "blocklist"
