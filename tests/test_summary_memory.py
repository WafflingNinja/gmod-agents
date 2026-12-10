from daemon.memory import MAX_NOTES_PER_PLAYER, Memory
from daemon.summary import build_user_message, describe_event, describe_self

from conftest import bot_state


def test_summary_is_compact_and_complete():
    st = bot_state(task={"type": "follow", "target": "Human", "status": "running"},
                   props=[{"id": "#1", "kind": "crate", "dist": 80, "frozen": True}], prop_count=1,
                   looking_at={"what": "crate", "prop": "#1", "dist": 80})
    msg = build_user_message(
        me="alex", state=st, world={"map": "gm_construct", "online": ["alex", "Human"]},
        new_events=[{"type": "chat", "from": "Human", "text": "hey alex"},
                    {"type": "death", "victim": "alex", "attacker": "Human", "weapon": "crowbar"}],
        old_chat=["Human: yo"], results=[{"tool": "walk_to", "ok": False, "msg": "stuck"}],
        mood_lines=["human: PROVOKED"], memory_lines=["Human: met 2x"], my_recent=["follow(Human)"],
    )
    for needle in ("gm_construct", "hp 100", "holding physgun", "follow Human [running]", "Human 150u ahead",
                   "looking at you", "#1 crate 80u frozen", "Aiming at: crate #1", "PROVOKED", "met 2x",
                   "Human: yo", "walk_to -> FAILED: stuck", "NEW since last look:\nHuman: hey alex",
                   "* Human killed YOU with crowbar"):
        assert needle in msg, needle
    assert len(msg) < 1500  # token-cheap


def test_dead_and_missing_state():
    assert "DEAD" in describe_self({"alive": False})
    msg = build_user_message("a", None, {}, [], [], [], [], [], [])
    assert "not spawned" in msg and "(nothing)" in msg and "friendly to everyone" in msg


def test_event_formats():
    assert describe_event({"type": "join", "name": "Bob"}, "a") == "* Bob joined the server"
    assert describe_event({"type": "chat", "from": "Bob", "text": "x", "team": True}, "a") == "(team) Bob: x"
    assert describe_event({"type": "weird"}, "a") is None


def test_memory_roundtrip_and_bounds(tmp_path):
    p = tmp_path / "m" / "alex.json"
    m = Memory(p)
    assert m.seen("Bob") is True
    assert m.seen("Bob") is False
    m.bump("Bob", "insults")
    for i in range(20):
        m.note(f"note {i}", "Bob")
    m.note("global thing")
    m.save()
    m2 = Memory(p)
    lines = m2.describe(["Bob"])
    assert "insulted you 1x" in lines[0] and "note 19" in lines[0]
    assert len(m2.data["players"]["bob"]["notes"]) == MAX_NOTES_PER_PLAYER
    assert any("global thing" in line for line in lines)


def test_memory_survives_corrupt_file(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text("{nope", encoding="utf-8")
    assert Memory(p).data["players"] == {}
